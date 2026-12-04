# Release notes

## 0.1.1rc1 • private release candidate

The HTTP CLI now defaults to signed observations and finite-lived credentials. An enterprise evaluation adds live HTTPS token introspection with `--require-idp`. Supply both strict profile flags in the deployment command. An isolated unsigned demonstration requires `--unsigned-fixture`.

Source evidence retains issue time and signature for independent verification. Lease decisions, credentials and proof freshness use the serialized decision time. Reads and rejected state changes durably advance the observed clock floor. Configuration rotation fences old epochs and pending offers. Resource ceilings bound journals and preserve cancellation. The backup and sealed restore commands support recovery rehearsals.

The wire version remains 0.1 in this private candidate. New evidence fields and the policy_changed lifecycle event extend the earlier private checkpoint. Consumers with closed schemas must upgrade together. Existing unsigned history, flattened legacy evidence and pre-policy databases require an explicit migration decision. See the operator runbook.

## 0.1.0 • private checkpoint

Single-source watch, lease/epoch, coverage and local draft semantics. Python/SQLite coordinator, loopback HTTP binding, source-scoped roles, JavaScript worker, restart/crash and duplicate-event tests. The checkpoint introduced optional Ed25519 attestations and an initial clock floor.
