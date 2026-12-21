"""Replay pinned UCI transactions. Only aggregate metrics leave the process."""

import argparse
import hashlib
import io
import json
import math
import platform
import sqlite3
import sys
import time
import xml.etree.ElementTree as ET  # nosec B405
import zipfile
from collections import Counter
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

import httpx

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from recall.engine import Entry, Json, Order, Packet, Policy, Snapshot, digest, reconcile, resolve

URL = "https://archive.ics.uci.edu/static/public/352/online+retail.zip"
SHA = "f5385cbb54bbebf7196389109c6b0621faab0c304e3702548165e71c84aede8b"


def rows(raw: bytes) -> Iterator[tuple[str, str | None]]:
    if hashlib.sha256(raw).hexdigest() != SHA:
        raise ValueError("unexpected source digest")
    ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    with (
        zipfile.ZipFile(io.BytesIO(raw)) as outer,
        zipfile.ZipFile(io.BytesIO(outer.read("Online Retail.xlsx"))) as inner,
    ):
        table = ET.fromstring(inner.read("xl/sharedStrings.xml"))  # nosec B314
        strings = ["".join(s.itertext()) for s in table]
        with inner.open("xl/worksheets/sheet1.xml") as sheet:
            for _, node in ET.iterparse(sheet):  # nosec B314
                if node.tag != ns + "row":
                    continue
                fields = {}
                for cell in node:
                    col = cell.attrib["r"][0]
                    if col not in {"A", "G"}:
                        continue
                    val = cell.findtext(ns + "v")
                    if val:
                        fields[col] = strings[int(val)] if cell.get("t") == "s" else val
                node.clear()
                if fields.get("A") != "InvoiceNo":
                    yield fields["A"], fields.get("G")


def scores(c: Counter[str]) -> Json:
    a, b, c1, d = c["tp"], c["fp"], c["fn"], c["tn"]

    def ratio(x: int, y: int) -> float:
        return round(x / y, 8) if y else 0.0

    return {
        "tp": a,
        "fp": b,
        "fn": c1,
        "tn": d,
        "unresolved": c["unresolved"],
        "precision": ratio(a, a + b),
        "recall": ratio(a, a + c1),
        "f1": ratio(2 * a, 2 * a + b + c1),
        "fpr": ratio(b, b + d),
    }


def distribution(samples: list[int]) -> Json:
    seq = sorted(samples)
    return {
        "n": len(seq),
        **{
            f"p{p}_ms": round(seq[math.ceil(p * len(seq) / 100) - 1] / 1e6, 5) for p in (50, 95, 99)
        },
    }


def replay(db: sqlite3.Connection) -> Json:
    # Hold out the first line per invoice. No other line supplies its own parent.
    db.executescript("""
        CREATE INDEX origin ON src(invoice);
        CREATE TABLE headers AS SELECT invoice,min(rowid) AS first_row FROM src GROUP BY invoice;
        CREATE UNIQUE INDEX roots ON headers(invoice);
    """)
    parents = dict(
        db.execute("SELECT s.invoice,s.owner FROM headers h JOIN src s ON s.rowid=h.first_row")
    )
    subjects = {o for o in parents.values() if o and int(o) % 7 == 0}
    holds = {i for i in parents if i.lstrip("C").isdigit() and int(i.lstrip("C")) % 19 == 0}
    count = Counter[str]()
    methods = {k: Counter[str]() for k in ("direct", "parent", "reconciled")}
    orders: dict[str, Order] = {}
    children: list[Entry] = []
    times: list[int] = []
    baseline: list[int] = []
    join_times: list[int] = []
    faults = Counter[str]()
    shard_counts = Counter[str]()

    def flush() -> None:
        if not orders:
            return
        p = Packet(
            schema_id="erasure-recall/v1",
            restore="drill",
            previous=None,
            complete=True,
            policy=Policy(revision=1, subjects=sorted(subjects), holds=sorted(holds), released=[]),
            snapshot=Snapshot(orders=list(orders.values()), search=children),
        )
        t = time.perf_counter_ns()
        direct = sum(e.owner in subjects and e.invoice not in holds for e in children)
        baseline.append(time.perf_counter_ns() - t)
        t = time.perf_counter_ns()
        joined = sum(
            orders[e.invoice].owner in subjects and e.invoice not in holds for e in children
        )
        join_times.append(time.perf_counter_ns() - t)
        t = time.perf_counter_ns()
        report, after = reconcile(p)
        times.append(time.perf_counter_ns() - t)
        if report["decision"] != "pending":
            raise ValueError("known-owner shard requires investigation")
        if joined != report["counts"]["erase_entries"]:
            raise ValueError("unexpected baseline mismatch")
        # Isolate a single parent assignment error in an otherwise genuine batch.
        candidate = next(
            (e for e in children if e.owner and e.owner not in subjects and e.invoice not in holds),
            None,
        )
        if candidate:
            changed = [
                o.model_copy(update={"owner": min(subjects)})
                if o.invoice == candidate.invoice
                else o
                for o in orders.values()
            ]
            altered = p.model_copy(update={"snapshot": Snapshot(orders=changed, search=children)})
            flagged, untouched = reconcile(altered)
            faults["injected_batches"] += 1
            faults["naive_join_wrong_rows"] += sum(e.invoice == candidate.invoice for e in children)
            faults["blocked_without_changes"] += int(
                flagged["decision"] == "blocked" and untouched == altered.snapshot
            )
        shard_counts.update(
            {
                "before": len(children),
                "after": len(after.search),
                "held": report["counts"]["held_entries"],
                "erased": report["counts"]["erase_entries"],
                "direct": direct,
            }
        )
        orders.clear()
        children.clear()

    # SQL supplies labels from original child IDs before any masking.
    sql = """SELECT s.rowid,s.invoice,s.owner,
      CAST(s.owner AS INTEGER)%7=0 AND CAST(ltrim(s.invoice,'C') AS INTEGER)%19!=0,
      s.rowid=h.first_row FROM src s JOIN headers h ON s.invoice=h.invoice ORDER BY s.invoice,s.rowid"""
    last = ""
    for idx, invoice, actual, truth, header in db.execute(sql):
        count["source_rows"] += 1
        count["cancel_lines"] += int(invoice.startswith("C"))
        count["missing_source"] += int(actual is None)
        if header:
            continue
        if actual is None:
            count["unlabeled_children"] += 1
            continue
        owner = parents[invoice]
        direct = actual if idx % 2 else None
        count["masked_children"] += int(direct is None)
        count["labeled_children"] += 1
        count["held_target_children"] += int(int(actual) % 7 == 0 and invoice in holds)
        status = resolve(owner, direct, invoice, subjects, holds)
        for name, match in (
            ("direct", direct in subjects and invoice not in holds),
            ("parent", owner in subjects and invoice not in holds),
            ("reconciled", status == "erase"),
        ):
            bucket = methods[name]
            bucket["tp" if truth and match else "fn" if truth else "fp" if match else "tn"] += 1
            bucket["unresolved"] += int(
                {
                    "direct": direct is None,
                    "parent": owner is None,
                    "reconciled": status == "unresolved",
                }[name]
            )
        if invoice != last and len(children) >= 2000:
            flush()
        last = invoice
        if invoice not in orders:
            orders[invoice] = Order(invoice=invoice, owner=owner, fingerprint=digest(invoice))
        children.append(Entry(row=str(idx), invoice=invoice, owner=direct, fingerprint=digest(idx)))
    flush()
    count.update(
        {
            "invoices": len(parents),
            "modeled_subjects": len(subjects),
            "distinct_customers": db.execute("SELECT COUNT(DISTINCT owner) FROM src").fetchone()[0],
        }
    )
    return {
        "source_sha256": SHA,
        "population": dict(count),
        "methods": {k: scores(v) for k, v in methods.items()},
        "batches": dict(shard_counts),
        "modeled_faults": dict(faults),
        "timing": {
            "plan": distribution(times),
            "parent_count": distribution(join_times),
            "direct_count": distribution(baseline),
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("archive", type=Path)
    parser.add_argument("--fetch", action="store_true")
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    if args.fetch and not args.archive.exists():
        res = httpx.get(URL, timeout=180, follow_redirects=True)
        res.raise_for_status()
        if hashlib.sha256(res.content).hexdigest() != SHA:
            raise ValueError("unexpected archive")
        args.archive.parent.mkdir(parents=True, exist_ok=True)
        with args.archive.open("xb") as stream:
            stream.write(res.content)
    started = time.perf_counter()
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE TABLE src(invoice TEXT NOT NULL,owner TEXT)")
        db.executemany("INSERT INTO src VALUES (?,?)", rows(args.archive.read_bytes()))
        report = replay(db)
    report["timing"].update(
        {
            "total_s": round(time.perf_counter() - started, 3),
            "os": platform.system(),
            "python": platform.python_version(),
        }
    )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(report, indent=2, sort_keys=True)
    args.out.write_text(text + "\n", "utf8")
    print(text)


if __name__ == "__main__":
    main()
