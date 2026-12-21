from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from recall.commands import collect, example, pack
from recall.engine import Json, Packet, Snapshot, digest, reconcile, reference
from recall.proof import Context, Receipt, verify
from recall.service import Principal, Service, generate, make_app, open_db, provision
from tests.test_service import Session
from tests.test_service import session as session


@pytest.fixture
def team(session: Session) -> Session:
    for role in ("loader", "reviewer", "operator", "observer", "reader"):
        session.enroll(role, role)
    return session


def call(s: Session, actor: str, op: str, payload: Json, status: int = 200) -> Json:
    return s.post("call", s.authorize(op, payload, actor=actor), status)


def submit(s: Session, p: Packet) -> str:
    result = call(s, "loader", "submit", p.model_dump())
    assert result["decision"] == "pending"
    expected = reference("north", "staff", p)
    assert result["reference"] == expected
    return expected


def approve(s: Session, p: Packet) -> str:
    ref = submit(s, p)
    assert call(s, "reviewer", "approve", {"reference": ref})["decision"] == "approved"
    return ref


def step(s: Session, ref: str, store: str) -> Json:
    return call(s, "operator", "apply", {"reference": ref, "store": store})


def see(s: Session, ref: str, observed: Snapshot) -> Json:
    return call(s, "observer", "attest", {"reference": ref, "observed": observed.model_dump()})


def both(s: Session, p: Packet) -> str:
    ref = approve(s, p)
    assert not step(s, ref, "search")["retry"]
    assert not step(s, ref, "orders")["retry"]
    return ref


def test_readback_and_independent_verification(team: Session) -> None:
    p = pack(Path("fixtures/before"))
    assert p == example()
    observed = collect(Path("fixtures/after"))
    ref = both(team, p)
    assert see(team, ref, p.snapshot)["reason"] == "external_readback_mismatch"
    response = see(team, ref, observed)
    assert response == see(team, ref, observed)
    receipt = Receipt.model_validate(response["receipt"])
    pin = team.store.signer.public_key().public_bytes_raw().hex()
    context = Context(
        tenant="north",
        audience="staff",
        generation=team.store.generation,
        reference=ref,
        checkpoint=digest(p.policy.model_dump()),
    )
    now = team.clock.now
    assert verify(receipt, pin, context, p, observed, now)
    assert not verify(receipt, pin, context, p, p.snapshot, now)
    assert not verify(receipt, pin, context, p, observed, now + 300)
    assert not verify(
        receipt, pin, context.model_copy(update={"tenant": "other"}), p, observed, now
    )
    assert not verify(receipt, "00" * 32, context, p, observed, now)
    assert not verify(
        receipt.model_copy(update={"signature": "aa" * 64}), pin, context, p, observed, now
    )
    team.clock.now += 300
    assert see(team, ref, observed)["reason"] == "fresh_attestation_required"


def test_concurrent_resume_and_rollback(team: Session) -> None:
    p = example()
    ref = approve(team, p)
    with ThreadPoolExecutor(max_workers=4) as pool:
        out = list(pool.map(lambda _: step(team, ref, "orders"), range(6)))
    assert sum(not o["retry"] for o in out) == 1
    assert see(team, ref, reconcile(p)[1])["reason"] == "missing_store"
    with closing(open_db(team.store.path)) as db:
        db.execute(
            "CREATE TRIGGER outage BEFORE INSERT ON search_copy BEGIN SELECT RAISE(ABORT,'busy'); END;"
        )
    call(team, "operator", "apply", {"reference": ref, "store": "search"}, 503)
    assert call(team, "reader", "status", {})["applied"] == ["orders"]
    with closing(open_db(team.store.path)) as db:
        db.execute("DROP TRIGGER outage")
    assert step(team, ref, "search")["decision"] == "applied"
    assert see(team, ref, reconcile(p)[1])["decision"] == "complete"


def test_hold_release_and_old_generation(team: Session) -> None:
    p = example()
    held = p.model_copy(update={"policy": p.policy.model_copy(update={"holds": ["a10"]})})
    ref = both(team, held)
    result = see(team, ref, p.snapshot)
    assert result["decision"] == "held" and "receipt" not in result
    change = p.model_copy(update={"restore": "drill-02", "previous": ref})
    assert call(team, "loader", "submit", change.model_dump())["reason"] == "ledger_regression"
    good = change.model_copy(
        update={"policy": p.policy.model_copy(update={"revision": 2, "released": ["a10"]})}
    )
    next_ref = both(team, good)
    assert step(team, ref, "search")["reason"] == "not_current"
    assert see(team, next_ref, reconcile(good)[1])["decision"] == "complete"
    assert call(team, "loader", "submit", good.model_dump())["state"] == "complete"
    assert call(team, "loader", "submit", p.model_dump())["reason"] == "head_changed"


def test_live_revocation_and_segregation(team: Session) -> None:
    ref = approve(team, example())
    call(team, "loader", "approve", {"reference": ref}, 403)
    call(team, "ops", "apply", {"reference": ref, "store": "search"}, 403)
    team.enroll("outsider", "operator", "south")
    req = team.authorize(
        "apply", {"reference": ref, "store": "orders"}, actor="outsider", tenant="south"
    )
    assert team.post("call", req)["reason"] == "not_current"
    team.store.enroll(
        Principal(tenant="north", actor="wrong", role="reader", audience="other"),
        generate(team.root / "north-wrong.key"),
    )
    assert call(team, "wrong", "status", {})["state"] == "empty"
    assert step(team, ref, "orders")["decision"] == "applied"
    assert call(team, "ops", "revoke", {"actor": "reviewer"})["decision"] == "revoked"
    assert step(team, ref, "search")["reason"] == "authority_revoked"


def test_frozen_recovery(team: Session) -> None:
    p = example()
    ref = approve(team, p)
    step(team, ref, "orders")
    backup = team.root / "backup"
    backup.touch()
    with closing(open_db(team.store.path)) as src, closing(open_db(backup)) as dst:
        src.backup(dst)
    path = team.root / "replacement.db"
    assert provision(path, backup) != team.store.generation
    service = Service(path, team.clock)
    with TestClient(make_app(service)) as api:
        s = Session(api, team.clock, service, team.root)
        for actor, role in (("privacy", "reviewer"), ("intake", "loader")):
            s.enroll(actor, role)
        assert call(s, "privacy", "status", {})["state"] == "frozen"
        new = p.model_copy(update={"restore": "restore-02", "previous": ref}).model_dump()
        assert call(s, "intake", "submit", new)["reason"] == "external_checkpoint_required"
        assert (
            call(s, "privacy", "anchor", {"checkpoint": digest(p.policy.model_dump())})["decision"]
            == "ok"
        )
        result = call(s, "intake", "submit", new)
        assert result["decision"] == "pending"
        assert (
            call(s, "privacy", "freeze", {"reference": result["reference"]})["decision"] == "frozen"
        )
        assert (
            call(s, "privacy", "approve", {"reference": result["reference"]})["decision"]
            == "blocked"
        )


def test_drift_and_invalid_packet(team: Session) -> None:
    p = example()
    for data, expected in (({}, "invalid"), ({**p.model_dump(), "complete": False}, "blocked")):
        assert call(team, "loader", "submit", data)["decision"] == expected
    ref = both(team, p)
    with closing(open_db(team.store.path)) as db:
        db.execute("UPDATE order_copy SET owner='changed'")
    assert see(team, ref, reconcile(p)[1])["reason"] == "replica_drift"


@pytest.mark.parametrize("pre", [True, False])
def test_deadline(team: Session, pre: bool) -> None:
    ref = submit(team, example()) if pre else approve(team, example())
    team.clock.now += 1800 if pre else 900
    if pre:
        assert call(team, "reviewer", "approve", {"reference": ref})["reason"] == "approval_closed"
    else:
        assert step(team, ref, "orders")["reason"] == "approval_missing_or_expired"
