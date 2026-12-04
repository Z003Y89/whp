# Security and private reporting

The enterprise evaluation boundary is a separate OS account, network namespace, volume, audience, source registry and service process for each tenant. Place a private authenticated TLS ingress in front of the loopback service. Enable source proofs and live IdP decisions. The trusted inputs and concrete runbooks are in [the pilot profile](docs/pilot.md).

| Abuse or failure | Control and residual exposure |
|---|---|
| Stolen bearer or stale scope | Require pre-enrollment and live HTTPS introspection, match issuer, audience and subject, intersect scopes, cap decision lifetime and enforce expiry at the serialized operation. A stolen live bearer remains usable until expiry or revocation; isolate backend credentials. |
| Stale worker or competing accept/cancel | A current epoch and deadline are checked with the SQLite write lock. Accepted local intents survive cancellation. Coordinate any external follow-through separately. |
| Replay of source evidence | Bind signature to audience, watch, source, key, report ID, interval, matches and time. An authorized source can lie or omit events. Keep predicate and stream incarnation immutable. Restrict historical trust-anchor access. |
| Database rollback, fork or corruption | OS service lock, WAL, full synchronization, durable clock floor and sealed restore. A copied database can fork state on a different host. Fence the original independently. No tamper-evident journal or HA protocol. |
| Cross-tenant disclosure | Separate deployment and credentials per tenant. Within a source scope, readers see the entire watch history. Opaque IDs, key fingerprints and timestamps may still be sensitive. |
| Malformed or excessive input | Bounded body, token grammar, JSON duplicate-key rejection, journal caps and concurrency slots. A gateway must enforce total request duration, rate and storage budgets. |
| Dependency or release compromise | Exact runtime versions, action commit pins, read-only CI permissions, hashed binary wheels, local evidence command and an exact source archive. Review dependency updates and rerun all checks. Package hashes do not establish publisher trust. |

For a private deployment, use the operator's restricted security ticket or incident channel. Include the version, affected operation, sanitized synthetic evidence and observed effect. The operator coordinates remediation and disclosure with the maintainer. For a public repository use GitHub's **Security → Report a vulnerability** if enabled. If the form is unavailable, request a private contact without disclosing technical details. Never send real tokens, signing keys, customer events or an unredacted database. No monitored public reporting endpoint is claimed for this private candidate.
