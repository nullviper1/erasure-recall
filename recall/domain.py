"""Every authenticated command is one SQLite transaction. Work only on replicas."""

import json
import sqlite3

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from .engine import (
    Hash,
    Json,
    Observation,
    Order,
    Packet,
    Policy,
    Reference,
    Snapshot,
    Step,
    Strict,
    canonical,
    digest,
    normalize,
    reconcile,
    reference,
    summary,
)
from .proof import Statement, sign

ACCESS = {
    "submit": "loader",
    "approve": "reviewer",
    "freeze": "reviewer",
    "anchor": "reviewer",
    "apply": "operator",
    "attest": "observer",
    "status": "reader",
}
ROLES = {"admin", *ACCESS.values()}


class Anchor(Strict):
    checkpoint: Hash


def reset_after_restore(db: sqlite3.Connection) -> None:
    db.execute("UPDATE jobs SET state='archived'")
    db.execute("UPDATE heads SET frozen=1,anchor=NULL")


def blocked(reason: str) -> Json:
    return {**summary({"R4"}), "decision": "blocked", "reason": reason}


def follows(prior: Policy, new: Policy) -> bool:
    if new == prior:
        return True
    return (
        new.revision == prior.revision + 1
        and set(prior.subjects) <= set(new.subjects)
        and set(prior.holds) - set(new.holds) == set(new.released)
    )


def write_store(db: sqlite3.Connection, ref: str, store: str, value: Snapshot) -> None:
    if store == "orders":
        db.execute("DELETE FROM order_copy WHERE ref=?", (ref,))
        db.executemany(
            "INSERT INTO order_copy VALUES(?,?,?,?)",
            ((ref, r.invoice, r.owner, r.fingerprint) for r in value.orders),
        )
    else:
        document = b"".join(canonical(e.model_dump()) + b"\n" for e in value.search)
        db.execute("INSERT OR REPLACE INTO search_copy VALUES(?,?)", (ref, document))


def readback(db: sqlite3.Connection, ref: str) -> Snapshot | None:
    rows = db.execute("SELECT invoice,owner,fingerprint FROM order_copy WHERE ref=?", (ref,))
    doc = db.execute("SELECT document FROM search_copy WHERE ref=?", (ref,)).fetchone()
    if not doc:
        return None
    return Snapshot(
        orders=[Order.model_validate(dict(row)) for row in rows],
        search=[json.loads(line) for line in doc[0].splitlines()],
    )


def stage(
    db: sqlite3.Connection,
    scope: tuple[str, str],
    actor: str,
    now: int,
    p: Packet,
    head: sqlite3.Row | None,
) -> Json:
    current = head["reference"] if head else None
    ref = reference(*scope, p)
    if current == ref and head and not head["frozen"]:
        state = db.execute("SELECT state FROM jobs WHERE reference=?", (ref,)).fetchone()[0]
        return {"decision": "ok", "state": state, "reference": ref}
    if current != p.previous:
        return blocked("head_changed")
    if (
        head
        and (head["frozen"] or head["anchor"])
        and head["anchor"] != digest(p.policy.model_dump())
    ):
        return blocked("external_checkpoint_required")
    if head and head["confirmed"]:
        prior = db.execute(
            "SELECT packet FROM jobs WHERE reference=?", (head["confirmed"],)
        ).fetchone()
        if not follows(Packet.model_validate_json(prior[0]).policy, p.policy):
            return blocked("ledger_regression")
    elif p.policy.released and not (head and (head["frozen"] or head["anchor"])):
        return blocked("unwitnessed_release")
    report, _ = reconcile(p)
    if report["decision"] == "blocked":
        return report
    if db.execute(
        "SELECT 1 FROM jobs WHERE tenant=? AND audience=? AND restore=?", (*scope, p.restore)
    ).fetchone():
        return blocked("restore_id_reused")
    if current:
        db.execute("UPDATE jobs SET state='archived' WHERE reference=?", (current,))
    db.execute(
        """INSERT INTO jobs(reference,tenant,audience,restore,packet,creator,opened,state)
        VALUES(?,?,?,?,?,?,?,'pending')""",
        (ref, *scope, p.restore, canonical(p.model_dump()), actor, now),
    )
    for store in ("orders", "search"):
        write_store(db, ref, store, p.snapshot)
    db.execute(
        "INSERT OR REPLACE INTO heads VALUES(?,?,?,0,?,?)",
        (*scope, ref, head["anchor"] if head else None, head["confirmed"] if head else None),
    )
    return {**report, "reference": ref}


def dispatch(
    db: sqlite3.Connection,
    user: sqlite3.Row,
    op: str,
    data: Json,
    now: int,
    key: Ed25519PrivateKey,
    generation: str,
) -> Json:
    role = user["role"]
    if op not in ACCESS or (role != ACCESS[op] and not (op == "status" and role != "admin")):
        return {"decision": "refused"}
    scope = (user["tenant"], user["audience"])
    actor = user["actor"]
    head = db.execute("SELECT * FROM heads WHERE tenant=? AND audience=?", scope).fetchone()
    if op == "submit":
        return stage(db, scope, actor, now, Packet.model_validate(data), head)
    if op == "anchor":
        checkpoint = Anchor.model_validate(data).checkpoint
        if not head or not head["frozen"]:
            return blocked("not_frozen")
        db.execute("UPDATE heads SET anchor=? WHERE tenant=? AND audience=?", (checkpoint, *scope))
        return {"decision": "ok"}
    if op == "status":
        Strict.model_validate(data)
        if not head or not head["reference"]:
            return {"decision": "ok", "state": "frozen" if head else "empty", "reference": None}
        row = db.execute("SELECT * FROM jobs WHERE reference=?", (head["reference"],)).fetchone()
        result, _ = reconcile(Packet.model_validate_json(row["packet"]))
        return {
            **result,
            "decision": "ok",
            "state": "frozen" if head["frozen"] else row["state"],
            "reference": head["reference"],
            "deadline": row["deadline"],
            "applied": [
                r[0]
                for r in db.execute(
                    "SELECT store FROM applied WHERE ref=? ORDER BY store", (head["reference"],)
                )
            ],
        }
    command: Reference
    if op == "apply":
        command = Step.model_validate(data)
    elif op == "attest":
        command = Observation.model_validate(data)
    else:
        command = Reference.model_validate(data)
    ref = command.reference
    if not head or head["reference"] != ref or head["frozen"]:
        return blocked("not_current")
    if op == "freeze":
        db.execute("UPDATE heads SET frozen=1,anchor=NULL WHERE reference=?", (ref,))
        return {"decision": "frozen", "reference": ref}
    job = db.execute("SELECT * FROM jobs WHERE reference=?", (ref,)).fetchone()
    packet = Packet.model_validate_json(job["packet"])
    report, expected = reconcile(packet)
    done = {r[0] for r in db.execute("SELECT store FROM applied WHERE ref=?", (ref,))}
    original = packet.snapshot
    required = Snapshot(
        orders=expected.orders if "orders" in done else original.orders,
        search=expected.search if "search" in done else original.search,
    )
    observed = readback(db, ref)
    if observed is None or normalize(observed) != normalize(required):
        return blocked("replica_drift")
    for person in (job["creator"], job["reviewer"], job["operator"]):
        if (
            person
            and not db.execute(
                "SELECT 1 FROM identities WHERE tenant=? AND actor=? AND active=1",
                (scope[0], person),
            ).fetchone()
        ):
            return blocked("authority_revoked")
    if op == "approve":
        if job["state"] != "pending" or now >= job["opened"] + 1800:
            return blocked("approval_closed")
        db.execute(
            "UPDATE jobs SET state='approved',reviewer=?,deadline=? WHERE reference=?",
            (actor, now + 900, ref),
        )
        db.execute("UPDATE heads SET confirmed=?,anchor=NULL WHERE reference=?", (ref, ref))
        return {"decision": "approved", "reference": ref, "deadline": now + 900}
    if not job["deadline"] or now >= job["deadline"]:
        return blocked("approval_missing_or_expired")
    if isinstance(command, Step):
        if job["operator"] and job["operator"] != actor:
            return blocked("operator_changed")
        if command.store in done:
            return {"decision": "applied", "reference": ref, "retry": True}
        write_store(db, ref, command.store, expected)
        db.execute("INSERT INTO applied VALUES(?,?,?,?)", (ref, command.store, actor, now))
        db.execute("UPDATE jobs SET state='applying',operator=? WHERE reference=?", (actor, ref))
        return {"decision": "applied", "reference": ref, "retry": False}
    if not isinstance(command, Observation) or done != {"orders", "search"}:
        return blocked("missing_store")
    if normalize(command.observed) != normalize(expected):
        return blocked("external_readback_mismatch")
    if "R2" in report["rules"]:
        db.execute("UPDATE jobs SET state='held' WHERE reference=?", (ref,))
        return {**report, "decision": "held", "reference": ref}
    if job["receipt"]:
        receipt = json.loads(job["receipt"])
        previous = receipt["statement"]
        if previous["observer"] != actor or now >= previous["until"]:
            return blocked("fresh_attestation_required")
    else:
        statement = Statement(
            tenant=scope[0],
            audience=scope[1],
            generation=generation,
            reference=ref,
            checkpoint=report["checkpoint"],
            kind="erasure-recall/completion/v1",
            after=report["expected"],
            issued=now,
            until=min(now + 300, job["deadline"]),
            creator=job["creator"],
            reviewer=job["reviewer"],
            operator=job["operator"],
            observer=actor,
        )
        receipt = sign(statement, key)
        db.execute(
            "UPDATE jobs SET state='complete',receipt=? WHERE reference=?",
            (canonical(receipt), ref),
        )
    return {"decision": "complete", "reference": ref, "receipt": receipt}
