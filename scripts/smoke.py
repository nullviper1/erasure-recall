"""Disposable signed handover across a real Compose restart. No external writes."""

import os
import secrets
import subprocess  # nosec B404
import tempfile
import time
from pathlib import Path
from typing import Any

import httpx

from recall.commands import collect, pack
from recall.engine import Json, digest, reference
from recall.proof import Context, Receipt, verify
from recall.service import Identity, client, generate


def compose(*args: str) -> str:
    command = ["docker", "compose", *args]
    return subprocess.check_output(command, text=True, timeout=180).strip()  # nosec B603


def check(ok: bool) -> None:
    if not ok:
        raise RuntimeError("unexpected live decision")


def main() -> None:
    if not os.environ.get("COMPOSE_PROJECT_NAME", "").startswith("recall-check-"):
        raise SystemExit("Use an isolated recall-check- project")
    before = Path("fixtures/before")
    packet = pack(before)
    product = "shop"

    def local(op: str, *args: str) -> str:
        return compose("exec", "-T", "api", "erasure-recall", op, "/state/app.db", *args)

    generation = local("info")
    pin = local("pin")
    tenant = "test-" + secrets.token_hex(5)
    port = int(os.environ.get("APP_PORT", "8795"))
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)

        def call(who: str, op: str, **data: Any) -> Json:
            return client(
                port, Identity(tenant=tenant, actor=who), root / who, generation, op, data
            )

        for role in ("admin", "loader", "operator", "reader", "reviewer", "observer"):
            local("enroll", tenant, role, role, product, generate(root / role))
        check(
            call("loader", "submit", **dict(packet.model_dump(), complete=False))["decision"]
            == "blocked"
        )
        start = call("loader", "submit", **packet.model_dump())
        ref = reference(tenant, product, pack(before))
        check(start["reference"] == ref)
        check(call("reviewer", "approve", reference=ref)["decision"] == "approved")
        check(not call("operator", "apply", reference=ref, store="orders")["retry"])
        compose("up", "-d", "--force-recreate", "--no-build", "--wait", "--wait-timeout", "120")
        check(call("reader", "status")["applied"] == ["orders"])
        check(call("operator", "apply", reference=ref, store="orders")["retry"])
        check(call("operator", "apply", reference=ref, store="search")["decision"] == "applied")
        check(
            call("observer", "attest", reference=ref, observed=packet.snapshot.model_dump())[
                "decision"
            ]
            == "blocked"
        )
        post = collect(Path("fixtures/after"))

        def attest() -> Json:
            return call("observer", "attest", reference=ref, observed=post.model_dump())

        finish = attest()
        receipt = Receipt.model_validate(finish["receipt"])
        context = Context(
            tenant=tenant,
            audience=product,
            reference=ref,
            generation=generation,
            checkpoint=digest(packet.policy.model_dump()),
        )
        check(verify(receipt, pin, context, packet, post, int(time.time())))
        check(attest() == finish)
        check(call("admin", "revoke", actor="operator")["decision"] == "revoked")
        check(attest()["reason"] == "authority_revoked")
        try:
            call("operator", "status")
        except httpx.HTTPStatusError as error:
            check(error.response.status_code == 403)
        else:
            raise RuntimeError("revocation failed")
        check(call("reviewer", "freeze", reference=ref)["decision"] == "frozen")
        check(bool(call("admin", "audit")["events"]))
        backup = "/state/" + tenant + ".backup"
        local("backup", backup)
        replacement = "/state/" + tenant + ".db"
        changed = compose("exec", "-T", "api", "erasure-recall", "restore", replacement, backup)
        check(changed != generation)
        print(
            "Verified signed workflow, restart, retry, stale readback refusal, receipt, revocation, freeze and fresh recovery generation."
        )


if __name__ == "__main__":
    main()
