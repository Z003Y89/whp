# Watch Handoff Protocol (WHP)

WHP is an open protocol for handing an active watch from one AI agent to another. Suppose one assistant monitors a source, loses access, and hands the watch to a second assistant. The recipient can read the last confirmed cursor, see the gap, and resume from that cursor. A lease epoch lets the coordinator reject late writes from the former holder.

Use WHP when two workers need to agree on **who is watching, what interval was checked, and where to resume**. A signed observation can record a completed check with no matches. A blocked check records the gap. For teams evaluating agent interoperability, the repository includes a wire specification, a Python/SQLite coordinator, a JavaScript worker, and executable conformance vectors.

## Try a handoff

From the checkout root with Python 3.12 and Node 24 on your path, run this synthetic demo. It uses a temporary database and the language runtimes alone.

```sh
python -m examples.demo | node examples/read-snapshot.mjs
```

Python records an outage, transfers the watch, and replays a matching event. JavaScript checks the snapshot and verifies that the replay produced one local draft intent. For a handoff over authenticated HTTP, run the conformance suite below.

| To evaluate | Start here |
|---|---|
| Build a worker | [Independent integration guide](docs/integration.md) and [shared vectors](conformance/) |
| Implement the wire format | [Core](spec/whp-0.1.md), [HTTP](spec/http-0.1.md), [source proof](spec/source-proof-0.1.md), [OpenAPI](spec/openapi.json) and [snapshot schema](spec/snapshot.schema.json) |
| Reproduce tenant isolation | [Linux commands, expected results and provenance](docs/linux-isolation.md) |
| Evaluate a pilot | [Single-node profile, runbooks and trial criteria](docs/pilot.md) and [security reporting](SECURITY.md) |
| Review the project | [Release notes](CHANGELOG.md), [contributing](CONTRIBUTING.md) and [Apache-2.0 license](LICENSE) |

A2A specifies task status and artifact updates. The MCP Tasks extension lets clients poll an asynchronous tool call for its result. WHP adds a record for the next monitor to act on, with an ownership epoch, a source cursor and evidence of coverage. The project has tested the WHP HTTP binding. [Protocol comparison and primary sources](spec/related.md)

## Run the conformance suite

Use CPython 3.12.16 and Node 24.22.3 on Linux x86-64. From the checkout root run the following in Bash.

```sh
python -m venv .venv
source .venv/bin/activate
python -m pip install --only-binary=:all: --require-hashes -r requirements-pilot.lock
bash scripts/verify.sh
python -m conformance.measure
```

The suite runs a Python-to-JavaScript HTTP handoff, verifies signed source evidence and exercises crash recovery. For an isolated archive run, put the pinned runtimes on PATH and run `bash scripts/reproduce.sh /new/private/evidence-directory`. Set `WHP_WHEELHOUSE` to an absolute directory of the hash-locked wheels for offline installation.

**Evaluation scope.** WHP 0.1.1rc1 implements wire version 0.1. The single-node profile uses a separate SQLite store per tenant, live identity checks and signed source observations. A signature attributes a statement to a configured source key. Coverage still depends on the source reporting honestly. The only side effect tested is recording a local draft intent. Production deployment, independent human audit, high availability and external delivery guarantees remain outside the evidence.
