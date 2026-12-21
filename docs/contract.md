# Exchange contract v1

## File boundary

Export from a quiesced recovery point. Use opaque tokens stable across systems within a tenant. The customer supplies a keyed fingerprint covering the full logical record including content and version. The example uses synthetic digests. Preserve case, leading zeroes and ordering. File paths are local CLI inputs only.

* [control.json](../fixtures/before/control.json) holds the immutable restore identifier, preceding reference or null, completeness assertion and independent policy. One tenant and audience use one linear series. Revisions start positive. Sort and deduplicate subjects, held invoice IDs and released invoice IDs. Each change advances one revision. Subjects can only accumulate. Released IDs must equal exactly the prior holds removed. Replay the identical policy unchanged on a new restore. Scope policies are for permanent suppression with invoice-specific holds. Re-registration and purpose-specific expiry require a different policy.
* [orders.csv](../fixtures/before/orders.csv) has the exact header `invoice,owner,fingerprint`. Empty owner means unknown and prevents acceptance. Each order has at least one search row in the before-export. A legitimately sparse projection needs a different adapter.
* [search.ndjson](../fixtures/before/search.ndjson) has one object per line. Row and invoice IDs are mandatory. A null owner inherits only through an unambiguous parent. A contradictory direct ID blocks the whole run. Repeated IDs, dangling links and empty inputs never establish completion. An empty after-export is valid for a fully erased scope.
* `pack DIRECTORY` returns the [packet](packet-v1.schema.json). `plan DIRECTORY TENANT AUDIENCE OUT` derives the reference and expected readback hash. `observe DIRECTORY REFERENCE` produces the observation from fresh exports. `verify BEFORE RECEIPT CONTEXT AFTER PIN` checks the [receipt](receipt-v1.schema.json) against an independently supplied [context](context-v1.schema.json) and public key hex. The receipt file contains only the returned `receipt` object. An offline check cannot detect revocation after issuance.

Maximum 25,000 orders and 25,000 index rows per packet, 8 MB per projection file and 16 MB per packed object. Shard on whole invoice boundaries in **separate audiences** with an external manifest requiring every shard. One passing shard cannot authorize a larger scope. No shard aggregation service is included.

## Local HTTP protocol

The CLI invokes `POST /v1/challenge` with tenant, actor, operation and the SHA-256 of canonical payload bytes. Sign `erasure-recall/v1/` followed by the canonical full challenge using Ed25519. Submit the challenge and hex signature to `POST /v1/exchange` within 30 seconds. Send intent, ticket and payload to `POST /v1/call` within 45 seconds. The ticket binds one intent. Canonical JSON uses Python sorted keys, ASCII escapes, no NaN and separators `,` and `:` without whitespace. The [client](../recall/service.py) checks the generation. All calls require JSON and content length. Origins, queries and duplicate members are rejected.

| Role | Operation and JSON body | Result |
|---|---|---|
| loader | `submit` with full packet | pending with reference or a blocking report |
| reviewer | `approve` with `{"reference":"…"}` | 15-minute execution window if submitted within 30 minutes |
| operator | `apply` with reference and `store` of orders or search | durable marker per store, retry returns the same effect |
| observer | `attest` with reference and `observed` containing both after arrays | complete and signed receipt, held or blocked |
| reviewer | `freeze` with reference, then `anchor` with `checkpoint` | closes old attempt, permits intake at the independently sourced policy digest |
| reader or any workflow role | `status` with `{}` | historical state, counts, markers, deadline and current reference within scope |
| admin | `audit` with optional integer `after`, `revoke` with `actor` | up to 100 tenant events per page, or disable a different principal |

Generate the reference independently as SHA-256 of canonical `[tenant,audience,packet]`. Recompute the checkpoint from the canonical policy. Use the latest externally witnessed values. Readback hashes sort orders by invoice and search entries by row. Compare entire postimages, including untouched records. Trust neither an unverified receipt key nor a policy hash copied from the receipt.

`status` is historical, even for expired receipts. Require a successful live `attest` repeated by the same observer on fresh exports with the same returned receipt immediately before use. The maximum receipt lifetime is five minutes, limited by the approval deadline. If there is any lapse or newer restore, stay isolated and start a new restore ID using the latest reference. Stop writes throughout the handoff.

HTTP 400, 403 and 503 cover protocol failures, access refusal and unavailability. HTTP 200 can include a business rejection. Check `decision` every time. CLI exit 1 means a failed decision or verification, exit 2 an input or transport error. A successful plan is pending review. Score is additive, capped at 100. R1 returned targets +30, R2 hold +30, R3 conflicting or incomplete links +45, R4 stale evidence +60, R5 missing or invalid evidence +55. Decisions follow hard conditions independently of score.
