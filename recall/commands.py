"""Local-only exchange files and operator evidence. No network connectors."""

from __future__ import annotations

import argparse
import csv
import html
import json
import time
from pathlib import Path
from typing import Any

from .engine import (
    LIMIT,
    Entry,
    Json,
    Order,
    Packet,
    Policy,
    Snapshot,
    canonical,
    digest,
    reconcile,
    reference,
    sarif,
)
from .migrations import upgrade
from .proof import Context, Receipt, verify
from .service import unique_pairs


def read(path: Path) -> Json:
    if path.stat().st_size > 16_000_000:
        raise ValueError("input too large")
    obj = json.loads(path.read_bytes().decode(), object_pairs_hook=unique_pairs)
    if not isinstance(obj, dict):
        raise ValueError("expected JSON object")
    return obj


def collect(root: Path) -> Snapshot:
    orders = []
    search = []
    for name in ("orders.csv", "search.ndjson"):
        if (root / name).stat().st_size > 8_000_000:
            raise ValueError("export too large")
    with (root / "orders.csv").open(encoding="utf-8-sig", newline="") as stream:
        source = csv.reader(stream, strict=True)
        if next(source, []) != ["invoice", "owner", "fingerprint"]:
            raise ValueError("expected order header")
        for invoice, owner, fingerprint in source:
            orders.append(Order(invoice=invoice, owner=owner or None, fingerprint=fingerprint))
            if len(orders) > LIMIT:
                raise ValueError("shard too large")
    with (root / "search.ndjson").open(encoding="utf8") as stream:
        for line in stream:
            search.append(Entry.model_validate(json.loads(line, object_pairs_hook=unique_pairs)))
            if len(search) > LIMIT:
                raise ValueError("shard too large")
    return Snapshot(orders=orders, search=search)


def pack(root: Path) -> Packet:
    control = read(root / "control.json")
    if "snapshot" in control:
        raise ValueError("unexpected snapshot")
    p = Packet.model_validate({**control, "snapshot": collect(root).model_dump()})
    if len(canonical(p.model_dump())) > 16_000_000:
        raise ValueError("split by invoice")
    return p


def review(p: Packet, tenant: str, audience: str) -> Json:
    report, _ = reconcile(p)
    return {**report, "reference": reference(tenant, audience, p)}


def screen(report: Json) -> str:
    action = (
        "Stop and repair"
        if report["decision"] == "blocked"
        else ("Preserve holds" if "R2" in report["rules"] else "Review required")
    )
    fields = "".join(
        f"<tr><th scope='row'>{html.escape(name.replace('_', ' '))}</th><td>{count:,}</td></tr>"
        for name, count in report["counts"].items()
    )
    reasons = "".join(f"<li>{r['id']} · {html.escape(r['action'])}</li>" for r in report["reasons"])
    return f"""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>Restore review | Erasure Recall</title>
<style>body{{margin:3rem auto;padding:0 1.4rem;max-width:42rem;background:#111;color:#fafafa;font:1.05rem/1.55 system-ui}}
header,code,caption{{font-family:monospace;color:#ddd}}h1{{line-height:1.1;font-size:2.5rem}}
table{{width:100%;border-collapse:collapse}}caption,th{{text-align:left}}th{{font-weight:400}}
th,td{{padding:.4rem 0;border-bottom:1px solid #686868}}td{{text-align:right;font-variant-numeric:tabular-nums}}
code{{overflow-wrap:anywhere}}li{{margin:.7rem 0}}@media print{{body,header,code,caption{{background:white;color:black}}}}</style>
<header>ERASURE RECALL / 01</header><main><h1>{action}</h1>
<p>Intake risk {report["risk"]} / 100. This plan grants no permission to reopen.</p>
<ul>{reasons or "<li>Confirm both readbacks before serving.</li>"}</ul>
<table><caption>Proposed scope and exceptions</caption><tbody>{fields}</tbody></table>
<h2>Compare before approval</h2><p>Reference<br><code>{report["reference"]}</code></p>
<p>Policy checkpoint<br><code>{report["checkpoint"]}</code></p></main></html>"""


def export(report: Json, folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=False)
    for name, value in (("report.json", report), ("review.sarif", sarif(report))):
        (folder / name).write_text(json.dumps(value, indent=2) + "\n", "utf8")
    (folder / "review.html").write_text(screen(report), "utf8")


def example() -> Packet:
    return Packet(
        schema_id="erasure-recall/v1",
        restore="drill-01",
        previous=None,
        complete=True,
        policy=Policy(revision=1, subjects=["p17"], holds=[], released=[]),
        snapshot=Snapshot(
            orders=[
                Order(invoice=i, owner=o, fingerprint=digest(i))
                for i, o in (("a10", "p17"), ("b20", "p18"))
            ],
            search=[
                Entry(row=k, invoice=i, owner=o, fingerprint=digest(k))
                for k, i, o in (("x1", "a10", None), ("x2", "a10", "p17"), ("y1", "b20", "p18"))
            ],
        ),
    )


def demo() -> None:
    p = example()
    for label in ("restore", "held", "missing"):
        if label == "held":
            p = p.model_copy(update={"policy": p.policy.model_copy(update={"holds": ["a10"]})})
        if label == "missing":
            p = example().model_copy(update={"complete": False})
        report = reconcile(p)[0]
        counts = report["counts"]
        print(
            f"{label} | {report['decision']} | risk {report['risk']} | orders {counts['erase_orders']} | entries {counts['erase_entries']} | held {counts['held_orders']} | inherited {counts['inherited']}"
        )


def configure(commands: argparse._SubParsersAction[Any]) -> None:
    for name in ("plan", "pack", "observe", "verify", "upgrade"):
        parser = commands.add_parser(name)
        parser.add_argument("input", type=Path)
        if name == "plan":
            parser.add_argument("tenant")
            parser.add_argument("audience")
            parser.add_argument("out", type=Path)
        if name == "observe":
            parser.add_argument("reference")
        if name == "upgrade":
            parser.add_argument("backup", type=Path)
        if name == "verify":
            parser.add_argument("receipt", type=Path)
            parser.add_argument("context", type=Path)
            parser.add_argument("readback", type=Path)
            parser.add_argument("pin")


def execute(args: argparse.Namespace) -> None:
    if args.op == "upgrade":
        print(upgrade(args.input, args.backup))
    elif args.op == "observe":
        print(
            json.dumps({"reference": args.reference, "observed": collect(args.input).model_dump()})
        )
    elif args.op == "pack":
        print(canonical(pack(args.input).model_dump()).decode())
    elif args.op == "plan":
        report = review(pack(args.input), args.tenant, args.audience)
        export(report, args.out)
        print(json.dumps(report, indent=2))
        if report["decision"] == "blocked":
            raise SystemExit(1)
    else:
        ok = verify(
            Receipt.model_validate(read(args.receipt)),
            args.pin,
            Context.model_validate(read(args.context)),
            pack(args.input),
            collect(args.readback),
            int(time.time()),
        )
        if not ok:
            raise SystemExit(1)
        print("Verified against supplied checkpoint and readback. Recheck live status before use.")
