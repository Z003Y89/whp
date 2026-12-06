# Watch Handoff Protocol (WHP)

At 01:00 an assistant watching for overnight train cancellations checks two timetable updates. Neither train was cancelled. At 02:00 the feed goes offline. When it comes back, update 4 is visible but update 3 is missing. At shift change, what can the next assistant safely tell a passenger?

**“No cancellations through update 2.”** That is a confirmed `checked_no_match`. The failed request is `blocked`. The incomplete page is `partial`. Neither advances the cursor or its time watermark. If the assistant misses a poll entirely, there is no report for that poll. Once the last confirmed observation is older than the watch's allowed lag, a quiet feed can no longer be called current. Silence alone says nothing about cancellations.

WHP is an open HTTP protocol for transferring an active watch between AI agents. The incoming assistant accepts a new lease, reads the journal and asks the recovered source for updates **after 2**. This time the feed returns 3 and 4, including a cancellation. The coordinator records one local draft and rejects the former holder's late renewal.

## Run the overnight handoff

From a fresh checkout, use Bash on Linux with Python and Node on your path. The supported quickstart pairs are Python 3.13 with Node 22 and Python 3.12 with Node 24. The demo uses temporary loopback services, a disposable SQLite database and generated synthetic credentials. No account or npm packages are needed.

```sh
python -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[test]'
python -m examples.overnight
```

The first three lines of demo output show `checked_no_match`, `blocked` and `partial`, each with confirmed cursor 2. JavaScript then prints `resumed after 2, confirmed through 4, found train-cancelled`. The final line reports HTTP 409 `stale_lease` and one local draft.

Python and JavaScript run in separate processes and use the same coordinator over authenticated HTTP. The JavaScript worker learns the cursor from the snapshot and verifies the source signature using its own wire encoder. The synthetic source records the actual positions it reads. A regression repeats the exchange with five previously covered updates to catch a hard-coded checkpoint. This demonstrates two client implementations against one Python coordinator. [Receiving worker](examples/overnight-worker.mjs) · [Integration guide](docs/integration.md)

The `test` extra declares the signing and schema-validation dependencies, including `cryptography`, `jsonschema` and `referencing`. To run the developer tests in the same environment:

```sh
python -m unittest discover -s tests -v
```

For a smaller, dependency-free snapshot example, run `python -m examples.demo | node examples/read-snapshot.mjs`. For the release evidence, use the exact runtime and wheel pins below.

| To evaluate | Start here |
|---|---|
| Build a worker | [Independent integration guide](docs/integration.md) and [shared vectors](conformance/) |
| Implement the wire format | [Core](spec/whp-0.1.md), [HTTP](spec/http-0.1.md), [source proof](spec/source-proof-0.1.md), [OpenAPI](spec/openapi.json) and [snapshot schema](spec/snapshot.schema.json) |
| Reproduce tenant isolation | [Linux commands, expected results and provenance](docs/linux-isolation.md) |
| Evaluate a pilot | [Single-node profile, runbooks and trial criteria](docs/pilot.md) and [security reporting](SECURITY.md) |
| Review the project | [Release notes](CHANGELOG.md), [contributing](CONTRIBUTING.md) and [Apache-2.0 license](LICENSE) |

A2A specifies task status and artifact updates. The MCP Tasks extension lets clients poll an asynchronous tool call for its result. WHP adds a record for the next monitor to act on, with an ownership epoch, a source cursor and evidence of coverage. The project has tested the WHP HTTP binding. [Protocol comparison and primary sources](spec/related.md)

## Reproduce the pinned conformance run

Use CPython 3.12.16 and Node 24.22.3 on Linux x86-64. From the checkout root run the following in Bash.

```sh
python -m venv .venv
source .venv/bin/activate
python -m pip install --only-binary=:all: --require-hashes -r requirements-pilot.lock
bash scripts/verify.sh
python -m conformance.measure
```

The suite runs a Python-to-JavaScript HTTP handoff, verifies signed source evidence and exercises crash recovery. For an isolated archive run, put the pinned runtimes on PATH and run `bash scripts/reproduce.sh /new/private/evidence-directory`. Set `WHP_WHEELHOUSE` to an absolute directory of the hash-locked wheels for offline installation.

**Evaluation scope.** WHP 0.1.1rc1 implements wire version 0.1. The single-node profile uses a separate SQLite store per tenant, live identity checks and signed source observations. A signature attributes a statement to a configured source key. Coverage still depends on the source reporting honestly. The only side effect tested is recording a local draft intent. Independent coordinators, vendor adoption, independent human audit, production readiness, high availability and external delivery guarantees remain outside the evidence.
