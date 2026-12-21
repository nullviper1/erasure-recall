"""Pure reconciliation. No identity inference across different invoices."""

import hashlib
import json
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

type Json = dict[str, Any]
type Code = Annotated[str, Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,95}$")]
type Hash = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
type Store = Literal["orders", "search"]
LIMIT = 25000


class Strict(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)


class Policy(Strict):
    revision: int = Field(ge=1, le=2**53 - 1)
    subjects: list[Code] = Field(min_length=1, max_length=LIMIT)
    holds: list[Code] = Field(max_length=LIMIT)
    released: list[Code] = Field(max_length=LIMIT)

    @model_validator(mode="after")
    def unique(self) -> "Policy":
        for values in (self.subjects, self.holds, self.released):
            if sorted(set(values)) != values:
                raise ValueError("canonical ledger lists must be sorted and unique")
        if set(self.holds) & set(self.released):
            raise ValueError("contradictory hold")
        return self


class Order(Strict):
    invoice: Code
    owner: Code | None
    fingerprint: Hash


class Entry(Strict):
    row: Code
    invoice: Code
    owner: Code | None
    fingerprint: Hash


class Snapshot(Strict):
    orders: list[Order] = Field(max_length=LIMIT)
    search: list[Entry] = Field(max_length=LIMIT)


class Packet(Strict):
    schema_id: Literal["erasure-recall/v1"]
    restore: Code
    previous: Hash | None
    complete: bool
    policy: Policy
    snapshot: Snapshot


class Reference(Strict):
    reference: Hash


class Step(Reference):
    store: Store


class Observation(Reference):
    observed: Snapshot


def canonical(value: object) -> bytes:
    return json.dumps(
        value, sort_keys=True, ensure_ascii=True, separators=(",", ":"), allow_nan=False
    ).encode()


def digest(value: object) -> str:
    return hashlib.sha256(canonical(value)).hexdigest()


def normalize(snapshot: Snapshot) -> Json:
    return {
        "orders": [x.model_dump() for x in sorted(snapshot.orders, key=lambda r: r.invoice)],
        "search": [x.model_dump() for x in sorted(snapshot.search, key=lambda r: r.row)],
    }


def reference(tenant: str, audience: str, p: Packet) -> str:
    return digest([tenant, audience, p.model_dump()])


RULES = {
    "R1": (30, "Suppressed rows returned. Reconcile both stores."),
    "R2": (30, "Preserve held invoices. Obtain an explicit release and resubmit."),
    "R3": (45, "Incomplete or conflicting links. Re-export both projections."),
    "R4": (60, "Stale authority or readback mismatch. Check the checkpoint and row fingerprints."),
    "R5": (55, "Missing or invalid evidence. Supply a complete export and ledger."),
}


def summary(rules: set[str]) -> Json:
    return {
        "risk": min(100, sum(RULES[k][0] for k in rules)),
        "rules": sorted(rules),
        "reasons": [{"id": k, "weight": RULES[k][0], "action": RULES[k][1]} for k in sorted(rules)],
    }


type Action = Literal["erase", "keep", "preserve", "unresolved"]


def resolve(
    parent: str | None, direct: str | None, invoice: str, subjects: set[str], holds: set[str]
) -> Action:
    if not parent or (direct is not None and direct != parent):
        return "unresolved"
    if parent not in subjects:
        return "keep"
    return "preserve" if invoice in holds else "erase"


def reconcile(p: Packet) -> tuple[Json, Snapshot]:
    s = p.snapshot
    subjects, holds = set(p.policy.subjects), set(p.policy.holds)
    parents = {o.invoice: o.owner for o in s.orders}
    counts = {
        k: 0
        for k in (
            "conflicts",
            "orphans",
            "missing_owner",
            "missing_children",
            "duplicates",
            "held_orders",
            "held_entries",
            "erase_orders",
            "erase_entries",
            "inherited",
        )
    }
    children = {e.invoice for e in s.search}
    counts["duplicates"] = (
        len(s.orders) - len(parents) + len(s.search) - len({e.row for e in s.search})
    )
    counts["missing_children"] = len(parents.keys() - children)
    orders = []
    entries = []
    for o in s.orders:
        status = resolve(o.owner, None, o.invoice, subjects, holds)
        if status == "erase":
            counts["erase_orders"] += 1
            continue
        counts["held_orders"] += int(status == "preserve")
        counts["missing_owner"] += int(status == "unresolved")
        orders.append(o)
    for e in s.search:
        owner = parents.get(e.invoice)
        status = resolve(owner, e.owner, e.invoice, subjects, holds)
        if status == "erase":
            counts["erase_entries"] += 1
            counts["inherited"] += int(e.owner is None)
            continue
        counts["held_entries"] += int(status == "preserve")
        counts["orphans"] += int(e.invoice not in parents)
        counts["conflicts"] += int(bool(owner and e.owner and owner != e.owner))
        entries.append(e)
    rules = set()
    if not p.complete or counts["missing_owner"] or not s.orders or not s.search:
        rules.add("R5")
    if any(counts[k] for k in ("orphans", "conflicts", "duplicates", "missing_children")):
        rules.add("R3")
    if counts["held_orders"]:
        rules.add("R2")
    if counts["erase_orders"]:
        rules.add("R1")
    blocked = bool(rules & {"R3", "R5"})
    after = s if blocked else Snapshot(orders=orders, search=entries)
    return {
        **summary(rules),
        "decision": "blocked" if blocked else "pending",
        "counts": counts,
        "before": digest(normalize(s)),
        "expected": digest(normalize(after)),
        "checkpoint": digest(p.policy.model_dump()),
    }, after


def sarif(report: Json) -> Json:
    return {
        "version": "2.1.0",
        "runs": [
            {
                "tool": {
                    "driver": {
                        "name": "erasure-recall",
                        "rules": [
                            {"id": code, "shortDescription": {"text": msg}}
                            for code, (_, msg) in RULES.items()
                        ],
                    }
                },
                "results": [
                    {
                        "ruleId": code,
                        "level": "error",
                        "message": {"text": RULES[code][1]},
                        "locations": [
                            {"physicalLocation": {"artifactLocation": {"uri": "restore.json"}}}
                        ],
                    }
                    for code in report["rules"]
                ],
            }
        ],
    }
