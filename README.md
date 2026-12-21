# Erasure Recall

[![CI](https://github.com/nullviper1/erasure-recall/actions/workflows/ci.yml/badge.svg)](https://github.com/nullviper1/erasure-recall/actions/workflows/ci.yml)

**Can a restored order system go back online without bringing erased customer data with it?**

An old backup puts two search records back. Only one still has a customer ID. A match on that column alone misses the other one. Matching on the invoice fixes that gap, until the order and the index disagree about who owns it.

Erasure Recall gives the restore operator and privacy reviewer a way to test that handoff. It reconciles order CSV and search NDJSON against the current suppression ledger, preserves holds and verifies the exact surviving rows. A separate observer must present both after-exports before the service signs a short-lived receipt.

The service changes **local rehearsal copies only**. It cannot delete production data, decide legal entitlement, prove an export is complete or reopen traffic. Keep the restored environment isolated until your own recovery controller accepts the evidence.

![Erasure Recall demo showing two pending restores and one blocked](docs/demo.png)

*Drawn from the real output of `erasure-recall demo`.*

## Run a three-row rehearsal

Python 3.12, from the repository root. The example needs no credentials. Use a private directory for all subsequent client work.

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install --require-hashes -r requirements-dev.txt
python -m pip install --no-deps --no-build-isolation .
erasure-recall demo
erasure-recall plan fixtures/before north staff private/first
```

In PowerShell activate with `.\.venv\Scripts\Activate.ps1`. Open `private/first/review.html` locally. The same [report](reports/report.json) and [SARIF findings](reports/review.sarif) are checked in for review. The plan command requires a new output directory.

```text
restore | pending | risk 30 | orders 1 | entries 2 | held 0 | inherited 1
held | pending | risk 30 | orders 0 | entries 0 | held 1 | inherited 0
missing | blocked | risk 85 | orders 1 | entries 2 | held 0 | inherited 1
```

Those are candidate counts. A blocked plan changes zero rows. In [the index](fixtures/before/search.ndjson), `x1` inherits `p17` through `a10`. After authorization only `b20` and `y1` should remain. Compare [the independent after-export](fixtures/after). A held invoice remains intact and prevents completion even after all other work succeeds.

## What the replay showed

[UCI Online Retail](https://doi.org/10.24432/C5BW33) contains 541,909 transaction lines. We reserved the first line of each invoice for the parent map and kept 384,639 labeled child rows for evaluation. A deterministic projection hides 192,310 child IDs. The original source has another 131,370 child rows without labels, excluded from accuracy. Requests, retention holds and injected errors are modeled.

| Method | True removals | False removals | Missed | Precision | Recall | F1 |
|---|---:|---:|---:|---:|---:|---:|
| Direct customer ID | 21,707 | 0 | 21,764 | 1 | 0.4993 | 0.6661 |
| Invoice join | 43,471 | 0 | 0 | 1 | 1 | 1 |
| Reconciled | 43,471 | 0 | 0 | 1 | 1 | 1 |

The plain join tied on consistent data and cost less. In a separate run with one contradictory parent per batch, it would have removed **4,238 unrelated lines**. Reconciliation stopped **190 of 190** affected batches without changes. This trades availability for review. Undetectable errors remain possible when every surviving source agrees on the same wrong owner.

The first run measured **32.918 ms p95** for a plan including before/after hashing across 190 batches. Counting plain joins took 0.822 ms p95. This measures local computation. See [method and reproduction](docs/measurement.md), [run 1](reports/benchmark.json) and [run 2](reports/repeat.json).

## Architecture

```mermaid
flowchart LR
  A[Independent policy ledger] --> C[Loader]
  B[Isolated export pair] --> C
  C --> D[FastAPI signed commands]
  E[Reviewer with external checkpoint] --> D
  D --> F[(SQLite jobs and audit)]
  D --> G[Order replica]
  D --> H[Search replica]
  I[Independent after exports] --> J[Observer]
  J --> D
  D --> K[Ed25519 receipt]
  K --> L[Offline verifier]
  A --> L
  I --> L
```

```mermaid
stateDiagram-v2
  [*] --> pending: complete scope
  pending --> approved: independent approval
  approved --> applying: first store
  applying --> applying: retry or second store
  applying --> held: retained target
  applying --> complete: exact readback
  held --> pending: new restore and explicit release
  complete --> pending: successor restore
  approved --> frozen: reviewer freeze
  frozen --> pending: external anchor and new restore
```

Every successor archives the prior attempt. A restart preserves committed steps. Restoring the service database rotates the key and generation, revokes identities and freezes prior scopes. An offline receipt can establish what was observed at issuance. Recheck the current checkpoint and repeat `attest` live immediately before acting.

| Failure | Control | Residual dependency |
|---|---|---|
| A stale restore reintroduces suppressed data | Monotone approved subject list, parent linkage, both postimages | Current independent ledger and complete snapshots |
| Another customer's data is removed | Conflicts, duplicate IDs and orphans block the batch | Unique, stable invoice keys within each scope |
| A valid request is replayed | Ed25519 challenge and single-use digest-bound ticket | Trusted local transport and clock |
| Hold release gets lost | Explicit release delta, new review, withheld receipt | Human authorization outside the service |
| Operator reports a partial success | Two durable store markers plus independent readback | Observer custody and honest export adapter |
| Service backup is stale | Restore freeze, external anchor, fresh identities | Protected off-host checkpoint and signing-key pin |

## Deploy and maintain

```sh
docker compose build
docker compose run --rm -T --no-deps api erasure-recall init /state/app.db
docker compose up -d --no-build --wait
curl -fsS http://127.0.0.1:8795/healthz
```

Initialize once on a fresh volume. Default binding is loopback. The [operator guide](docs/operations.md) covers enrollment, a disposable live drill, offline review, rollback and removal. The [exchange contract](docs/contract.md) covers the API, role boundaries, reference computation and follow-up actions. Read [security assumptions](SECURITY.md) before using client exports.

## Limits

- The measurements use historical transactions with modeled decisions. There are no verified customer erasure requests or natural hold labels. See [ground truth and limits](docs/measurement.md#ground-truth-and-limits).
- It reads order CSV and search NDJSON exports. Stores it is not given are not checked.
- A packet holds at most 25,000 orders and 25,000 index rows. Larger sets are split on whole invoices.

## Why a separate restore check?

[Meta's deletion engineering account](https://engineering.fb.com/2020/08/12/security/delf/) illustrates why dependent objects matter. [Segment](https://www.twilio.com/docs/segment/privacy/user-deletion-and-suppression) handles user-ID suppression across supported destinations. [Transcend](https://docs.transcend.io/docs/dsr-automation/configuring-requests/configuring-data-actions) provides approval before deletion. This project addresses a narrower decision after a disconnected restore, when the team has files, an independent ledger and a short window to compare two rebuilt stores. If a team's existing recovery process already enforces equivalent readback, keep it.

The MIT license covers the code. The optional data source retains its [own attribution and license](docs/measurement.md).
