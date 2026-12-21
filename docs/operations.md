# Controlled deployment and recovery

## Choose the boundary

A small shop can run the offline plan and inspect the monochrome HTML in a private directory. A team can use a single trusted host with separately controlled client keys and a local operator. For the isolated enterprise reference, dedicate one host and one encrypted volume per client or trust boundary. The supplied Compose service binds loopback, runs as UID 10001 with dropped capabilities and a read-only root, uses a writable state mount and limited tmpfs, and requests two CPUs, 1 GiB RAM and 64 PIDs. One SQLite writer serializes changes. No cluster failover, remote identity provider or public endpoint is supplied.

Reserve disk for all snapshots, WAL growth and backups. Restrict host and Docker administration, deny outbound connections at the host, and use encrypted backups in the approved region. Do not put the operator files, raw logs or keys in source control. Keep replicas isolated from traffic. A client-owned integration must control the final switch, prevent interleaved writes and establish that both complete exports describe the same recovery point.

## Witness a signed drill

Run the README Python install, then use a fresh Compose project from a shell with Docker access. The script refuses other project prefixes. It uses fresh keys for each role in one temporary directory. This is a reproducibility test. Production duties require separate custodians.

```sh
export COMPOSE_PROJECT_NAME=recall-check-drill
export APP_PORT=18795
docker compose build
docker compose run --rm -T --no-deps api erasure-recall init /state/app.db
docker compose up -d --no-build --wait --wait-timeout 120
python -m scripts.smoke
docker compose down
```

The [drill](../scripts/smoke.py) compares a reviewed reference to independently loaded inputs, applies orders, recreates the container, retries that step and applies search. It first presents a stale postimage and requires rejection. It then verifies a good receipt, revokes the operator, requires a live refusal, freezes the scope and restores a backup to a separate filename. All data are fixtures. A persisted test volume is left for inspection. To repeat, choose a new project and free loopback port.

## Working with a client

Use the README deployment in a separate non-test project. Restrict key directories to each principal. An example for one custodian follows. Repeat with different keys and names for reviewer, operator, observer, reader and admin. Share only the public key with the enrollment operator. The first two commands below represent different custodians.

```sh
umask 077
mkdir -p private
pub=$(erasure-recall keygen private/intake.key)
docker compose exec -T api erasure-recall enroll /state/app.db north intake loader staff "$pub"
generation=$(docker compose exec -T api erasure-recall info /state/app.db)
docker compose exec -T api erasure-recall pin /state/app.db
erasure-recall pack fixtures/before | erasure-recall call north intake submit private/intake.key "$generation"
```

Pin generation and receipt public key through a separate trusted channel. Use the [contract](contract.md) and the same CLI argument order for each role. An operator must freshly extract the control file from the external ledger, reconcile row counts against independently retained source manifests and freeze the scope whenever authority changes. The reviewer must compare a locally calculated plan reference with the pending reference. Require the observer to read actual client after-exports from both isolated systems. Never substitute a predicted survivor list. A completed rehearsal receipt only describes those inputs.

For a pilot, start with a customer-selected de-identified pair and an independent count of eligible and held rows. Require zero unexplained changes, refusal of a deliberately inconsistent test export, preservation of all holds, successful retry after restart and no receipt on a stale readback. Record operator minutes and evidence preparation time against the existing runbook. Hand over the pinned release, redacted report, status, exported audit range, key custody record and a signed receipt for a clean drill. Stop if trustworthy evidence or separation of duties is unavailable.

## Monitor and recover

* Poll `GET /healthz` for HTTP 200. It tests the write lock, clock and active generation. Alert on repeated 503s, storage pressure or time regression. Stop dispatch on uncertain state. An expired operation requires a newly signed intent. Query `status` before retrying. `apply` is idempotent per reference and store.
* Page through `audit` with an administrator and save the highest sequence externally. Count decisions and refusals by operation. Track the time between submit and complete from event timestamps, held scopes, retry counts in operator telemetry and outstanding deadlines. The audit is local and can be changed by a database administrator. Forward to an independently controlled append-only store where required.
* Back up using `docker compose exec -T api erasure-recall backup /state/app.db /state/backup.db` to a fresh filename and `docker compose cp api:/state/backup.db ./private/backup.db`. Verify a digest over the closed copy, encrypt and move it off-host. Snapshot backups exclude the signing key. Keep the current policy checkpoint, live head and key pins outside the failure domain.
* For recovery stop intake and isolate traffic. With the service stopped, run `docker compose run --rm -T --no-deps api erasure-recall restore /state/rebuilt.db /state/backup.db` on a known-good copy. Use a new DB filename. Set `APP_DB=/state/rebuilt.db` in an audited Compose override under `services.api.environment` and recreate. Verify fresh pin and generation. Previously enrolled keys are inactive. Enroll new actors with new keys, review the latest external ledger, anchor its policy digest for frozen scopes and submit a fresh linked restore. If multiple revisions were missed, replay each approved transition in order from an independently witnessed history. Stop when any transition cannot be established.
* To rotate a user key, revoke the old principal and enroll a distinct actor with a new key. Reissue affected work. Service key rotation follows the recovery procedure. For suspected compromise isolate the host first, invalidate external pins and rebuild on a trusted host.

## Upgrades, patches and removal

Current database format is 2. The release includes a migration from the format 1 test schema. It archives old work and freezes affected scopes. Test on a copy with the service stopped. `erasure-recall upgrade private/stage.db private/pre-migration.db` requires a fresh backup destination when upgrading. It verifies integrity, copies before schema changes, clears pending credentials and uses one transaction. The test suite injects an SQL failure and checks both originals and recovery. Refuse newer formats. For rollback use the previous pinned image with the matching untouched backup through its restore procedure and reconcile all newer checkpoints. Never downgrade the active file in place.

Update exact pins in `pyproject.toml` and `requirements-build.in` together. Use uv in a clean checkout and review transitive changes.

```sh
uv pip compile pyproject.toml --python-version 3.12 --generate-hashes --universal -o requirements.txt
uv pip compile pyproject.toml --extra dev --python-version 3.12 --generate-hashes --universal -o requirements-dev.txt
uv pip compile requirements-build.in --python-version 3.12 --generate-hashes --universal -o requirements-build.txt
ruff check .
ruff format --check .
mypy --strict
bandit -q -r recall scripts
python -m pytest --cov=recall --cov-fail-under=80
python -m scripts.verify
```

Refresh both base digests from the official Python image together. Update the package, Compose, CI and Docker version references, rebuild with a fresh pull, repeat the drill and verify the new hashes. Review Dependabot PRs together with regenerated locks. Additive exchange changes require compatibility tests. Breaking changes require a different schema ID and verifier path. Never silently accept a different v1 schema.

Stop with `docker compose down`. This retains the named state volume. Only after custody transfer, hold review and verified backup should the owner remove the specific volume, working files, local image, keys and retained backups under their disposal procedure. Decommissioning needs a record of which copies were removed. There is no automatic purge.
