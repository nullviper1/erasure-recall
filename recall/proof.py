"""Independently verify observed projections with externally trusted context."""

from typing import Literal

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from pydantic import Field

from .engine import (
    Code,
    Hash,
    Json,
    Packet,
    Snapshot,
    Strict,
    canonical,
    digest,
    normalize,
    reconcile,
    reference,
)


class Context(Strict):
    tenant: Code
    audience: Code
    generation: str = Field(pattern=r"^[A-Za-z0-9_-]{43}$")
    reference: Hash
    checkpoint: Hash


class Statement(Context):
    kind: Literal["erasure-recall/completion/v1"]
    after: Hash
    issued: int
    until: int
    creator: Code
    reviewer: Code
    operator: Code
    observer: Code


class Receipt(Strict):
    statement: Statement
    signature: str = Field(pattern=r"^[0-9a-f]{128}$")


def sign(statement: Statement, key: Ed25519PrivateKey) -> Json:
    sig = key.sign(canonical(statement.model_dump())).hex()
    return Receipt(statement=statement, signature=sig).model_dump()


def verify(
    receipt: Receipt, pin: str, context: Context, packet: Packet, observed: Snapshot, now: int
) -> bool:
    s = receipt.statement
    try:
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(pin)).verify(
            bytes.fromhex(receipt.signature), canonical(s.model_dump())
        )
    except (ValueError, InvalidSignature):
        return False
    report, expected = reconcile(packet)
    return (
        s.issued <= now < s.until <= s.issued + 300
        and len({s.creator, s.operator, s.reviewer, s.observer}) == 4
        and all(getattr(s, k) == v for k, v in context.model_dump().items())
        and s.reference == reference(context.tenant, context.audience, packet)
        and s.checkpoint == report["checkpoint"]
        and report["decision"] == "pending"
        and "R2" not in report["rules"]
        and s.after == digest(normalize(observed)) == digest(normalize(expected))
    )
