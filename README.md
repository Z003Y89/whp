# Watch Handoff Protocol

WHP transfers an active monitor between assistants. A recipient can see who holds the lease, which source interval the previous worker inspected, and where to resume after an outage. A successful empty observation and a coverage gap have different wire representations.

**WHP 0.1 private release candidate.** The pilot profile uses one Linux host and SQLite database per tenant, expiring identities, HTTPS token introspection and Ed25519 source observations. Its only side effect is recording local draft intents. The project has no independent human audit, live production pilot, foundation endorsement or demonstrated frontier-company adoption.

## Run the evidence

Use CPython 3.12.16 and Node 24.22.3 on Linux x86-64. From the checkout run the following in Bash.

```sh
python -m venv .venv
source .venv/bin/activate
python -m pip install --only-binary=:all: --require-hashes -r requirements-pilot.lock
bash scripts/verify.sh
python -m conformance.measure
```

For an isolated archive run, place the pinned runtimes on PATH and run `bash scripts/reproduce.sh /new/private/evidence-directory` from the Git checkout. Set WHP_WHEELHOUSE to an absolute directory of the hash-locked wheels for offline installation. Set WHP_TEST_NAMESPACES=1 on a Linux host supporting unprivileged bubblewrap mount/PID namespaces for the additional tenant rehearsal.

For a short demonstration run `python -m examples.demo | node examples/read-snapshot.mjs`. The complete suite also starts real loopback services, transfers a watch to a Node worker, verifies signed source evidence, and restores a sealed backup. All fixtures are synthetic. No service account is required.

| Reader | Start here |
|---|---|
| Implementer | [Core](spec/whp-0.1.md), [HTTP binding](spec/http-0.1.md), [source proof](spec/source-proof-0.1.md), [OpenAPI](spec/openapi.json), [snapshot schema](spec/snapshot.schema.json) |
| Integrator | [Independent worker guide](docs/integration.md), [shared conformance vectors](conformance/), [comparison with adjacent standards](spec/related.md) |
| Operator | [Pilot profile, runbooks and trial proposal](docs/pilot.md), [security and reporting](SECURITY.md) |
| Reviewer | [Release notes](CHANGELOG.md), [contributing](CONTRIBUTING.md), [Apache-2.0 license](LICENSE) |

The coordinator serializes ownership, cursor, observations and local drafts. Coverage depends on a source with a meaningful replay boundary. A signer can misreport the source. The service supplies neither high availability nor delivery or exactly-once execution of external effects.
