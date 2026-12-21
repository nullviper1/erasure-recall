# Security boundary

Erasure Recall is a single-host restore rehearsal. Transport assumes trusted loopback, local Docker administration and protected operator directories. Do not expose the API directly. Remote use requires client-controlled authentication, TLS, network policy, rate limits, identity lifecycle, log protection and a separate security review. A local administrator with filesystem access can forge state, change time or replace a key.

Process only minimized opaque identifiers and customer-computed fingerprints. Use different mapping keys for unrelated customers. Low-entropy IDs remain linkable. Source packets, surviving rows, receipts, role identifiers and audit history persist in SQLite and backups. SQLite files and raw private key files require external encryption, filesystem ACLs and restricted backup access. Define deletion dates with the data owner before a drill. No payload is sent to a model or third-party service. Only the optional benchmark fetch uses the public UCI endpoint.

Completeness and authority come from outside the system. A loader can delay service by superseding a run. A dishonest observer can supply a fabricated matching after-export. A colluding group or consistently wrong ownership graph can produce incorrect evidence. Authenticated statements cannot independently establish the contents of an external store. A receipt is a point-in-time observation. Fail closed whenever custody, scope, ledger freshness or authority is uncertain.

Report sensitive defects privately through the repository security contact if enabled or request a private channel from the maintainer. Omit credentials, personal data and client artifacts from public issues.
