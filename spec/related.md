# Relationship to adjacent protocols

Primary texts consulted on 2026-12-03. WHP's proposed incremental agreement is the combination of a fenced change of monitor, a durable contiguous source cursor and explicit evidence for complete, partial or blocked coverage within a time-bounded watch.

| Primary text | Existing agreement | Where a WHP integration adds meaning |
|---|---|---|
| [A2A specification](https://a2a-protocol.org/latest/specification/) | Agents exchange tasks, state, artifacts, subscriptions and push updates. | An A2A artifact can carry the WHP snapshot. A task update alone gives the next monitor no source cursor or coverage interval. |
| [MCP Tasks extension, 2026-07-28](https://tasks.extensions.modelcontextprotocol.io/specification/2026-07-28/tasks) | Durable handles for asynchronous tool calls support polling, updates and cancellation. | A tool can implement a watch operation. Workers need a separate shared definition of ownership epoch, source completeness and replay. |
| [OpenID AAuth charter](https://openid.net/wg/aauth/charter/) and [AAuth protocol draft 11, §8](https://datatracker.ietf.org/doc/html/draft-hardt-oauth-aauth-protocol-11#section-8) | Missions express approved intent and support supervision and a mission log. The individual draft and WG charter have different status. | Bind the approved mission to immutable watch terms. Resuming observation requires a current lease and cursor even with a valid mission. |
| [CloudEvents 1.0.2](https://github.com/cloudevents/spec/blob/v1.0.2/cloudevents/spec.md) | Source and event ID identify distinct events and redelivery. | Map these to stable source and match IDs. Coverage through a watermark also needs source-specific completeness and ordering. |
| [COSE Receipts, RFC 9942](https://datatracker.ietf.org/doc/rfc9942/) | Receipts can prove properties such as inclusion or consistency in a verifiable data structure. | WHP records a source statement about an interval. Its SQLite journal offers no transparency or append-only proof. |
| [Agent Action Receipts, individual draft 01](https://datatracker.ietf.org/doc/html/draft-sahu-agent-action-receipts-01) and [Signed Handoff Context, individual draft 01](https://datatracker.ietf.org/doc/draft-srivastava-agentproto-handoff-context/01/) | The first describes attributable, chained action records. The second describes signed handoff context and status. | WHP uses a coordinator to serialize ownership changes and retains an adapter's signed observation. A handoff receipt by itself cannot establish continuing source coverage. |

This is a profile proposal for implementers. Interoperation with those specifications would require explicit bindings and testing. No novelty, endorsement or conformance to those systems is asserted.
