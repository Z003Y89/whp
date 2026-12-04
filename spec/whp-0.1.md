# Watch Handoff Protocol 0.1

Status: private release candidate. Snapshot wire version is the string "0.1"; the reference
distribution uses package version 0.1.1rc1. Breaking changes require a new wire version.
The uppercase requirement terms are used as described in RFC 2119 and RFC 8174.
Incompatible versions and unknown enum values MUST NOT be acted upon.

## 1. Scope and roles

A watch is a time-bounded obligation to observe one logical, replayable source.
The principal or a trusted policy service approves the source, predicate,
deadline, maximum tolerated observation lag, and optional preparatory action.
The coordinator is the single logical authority for ownership, journal, and
checkpoint. A worker drives the adapter and reports observations. A consumer
views the snapshot and MUST NOT treat it as a credential. The reference profile
supports exactly one source per watch; combine multiple sources at the UI level
without labeling partial results complete.

AAuth missions, OAuth grants, MCP, A2A, and CloudEvents can be used upstream or
downstream. WHP defines a companion HTTP binding and a restricted Ed25519 source-proof profile. Upstream identity and grants remain deployment responsibilities. Producers may transport the JSON snapshot in an authenticated
response over an agreed binding. The companion schema defines the data format;
cross-field and transition rules below are authoritative.

## 2. Source and terms

Identifiers are case-sensitive 1–128-character ASCII tokens matching
`[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}`. Identifiers are opaque, not executable.
Integers are nonnegative and at most 2^53−1. Time fields ending in `_ms` are
Unix UTC milliseconds. A coordinator MUST use its own trusted clock for
deadline, lease, and report acceptance. The coordinator serializes time observations with state changes. It persists the greatest observed decision time, including snapshots and rejected transactions. On clock rollback, ordinary reads and writes return 503 until time catches up. Emergency cancellation uses the higher durable floor and still checks identity. A clock rollback between two samples cannot be detected until it crosses an observed floor.

A source cursor is a monotonic position in a stable stream. Equal positions in
different sources or stream incarnations are unrelated. Use a new source ID
after an incompatible stream reset. The adapter MUST NOT advance over content
it could not inspect. It may attest that a range contains no matching events,
including a zero-width cursor range if the source also attests freshness.
A source that cannot prove completeness through a timestamp MUST NOT report
that time as covered. Local receipt time and successful HTTP transport alone
are not completeness evidence.

The approved predicate and any grant MUST be bound to the watch identity by
the integrating application. The snapshot intentionally does not carry the
grant or free-form predicate; the receiver obtains applicable configuration
and credentials from its authorized integration. A material change of scope
requires a new watch in this profile.

## 3. Ownership and transitions

Create establishes a watch ID, source, initial cursor, deadline, mode (`event`
or `poll`), maximum tolerated lag, and optional action identifier. Creation does
not attest source access. A watch is initially unowned and its coverage unknown.

Claim is allowed only if no unexpired lease exists. Each claim or transfer
issues a strictly newer epoch, atomically installs one holder, and caps its
lease expiry at the watch deadline (and the configured maximum lease duration).
An authenticated current holder may renew without changing epoch. An authorized
handoff MUST verify the recipient and its source permission before replacing
the current holder. Do not copy tokens or secrets. The checkpoint remains the
coordinator's; the former holder cannot advance it after transfer. If the
current holder disappears, the successor waits until lease expiry.

For every report, the coordinator atomically checks effective principal,
ownership, epoch, lease expiry, and deadline before accepting. A caller-supplied
holder string is not authentication. Cancel is idempotent and terminal,
invalidates the active epoch, and rejects any later report. Termination does
not undo already committed intents or external effects. Deadline expiry
also prevents more reports; it does not assert that observation succeeded.

## 4. Reports and coverage

A report contains a stable `report_id`, current cursor as `cursor_from`,
`cursor_to`, `outcome`, `observed_through_ms`, normalized list of stable
matching event IDs, and optional reason code. Cursor ranges are (from, to].
Positive reports MUST start at the stored cursor; accept an unchanged cursor
for an authoritative empty observation, never for a match. Time watermarks
MUST be monotonic, no later than coordinator time, and source-backed.

- `match`: complete observation and at least one matched ID.
- `checked_no_match`: complete observation under the approved predicate and zero matches.
- `partial`: some information exists, but completeness cannot be established.
- `blocked`: the adapter could not perform the observation.

Partial and blocked reports MUST supply a reason code and MUST NOT advance
the cursor, set a watermark, or create draft intents. For a permanent replay
gap, keep reporting partial or stop and request a newly approved baseline;
never silently patch a gap. The source adapter is the trust boundary for
coverage and matched event claims.

A replay of the same normalized report ID/body by the current holder
does not write another record. An ID with a changed body is a conflict.
A retransmission from a stale worker still fails ownership checks.

Coverage health is separate from lease or watch state. It is blocked or
partial if the latest observation says so; otherwise it is unknown until
an initial observation, fresh within the maximum lag, or overdue if the
target observation window has advanced beyond that lag. Before the first
observation use creation time as the lag baseline, not as verified coverage.
For expiration, clamp the target observation window to the watch deadline.
A fresh, partial, overdue, or unknown snapshot is not a statement about
source activity outside the verified interval. Report loss of access
separately from “no match.”

## 5. Draft intent and external effects

The reference's only follow-through is the creation of a local intent record.
When configured, the coordinator MUST commit positive coverage and any local
intent records in one transaction. Each intent key is the lowercase hexadecimal
SHA-256 of compact JSON UTF-8 bytes for the ASCII array
`[watch_id, source_id, event_id, action_id]`, with ordinary JSON string quotes,
comma separators and no whitespace. The epoch MUST NOT be in this key.
The same event ID replayed by a new worker yields the same key. This is
deduplication of a local record, not proof of an effect or global exactly-once
execution. An external dispatcher is out of this profile; if added, it needs
fresh authorization, receiver-side idempotency, confirmation or reconciliation,
and explicit handling of in-flight actions after cancellation.

## 6. Interop and conformance

The JSON snapshot has fields for terms and cursor, watch state, coverage health,
reports, local intents, and lease lifecycle. A consumer should display state
and coverage independently. Do not use a snapshot to transfer credentials or
as proof that a report was sourced correctly. Consult the schema and tests.

Required scenarios for this profile: distinguish an outage from an empty
authoritative check; preserve cursor and fence the former worker on handoff;
deduplicate a repeated matching event across epochs; reject late reports after
cancel and deadline; mark missed observations overdue; reject noncontiguous
replay and future or regressing watermarks. Two independent implementations
should reproduce the expected states for these scenarios before any claim of
external interoperability.

## Bounds and outcomes

The coordinator accepts only integer wire tokens for numeric fields. Schema integer constraints describe values; lexical checks, cursor equality, authoritative source coverage, monotonic watermarks, deadlines and role checks are additional normative rules. Cursor intervals may span several positions only if the source attests complete inspection of the entire interval. The normalized positive report and signature are defined in [source observations](source-proof-0.1.md). Snapshot signatures can be verified with the configured historical audience and source trust registry. Coverage health is separate from authentication of the source statement.

A policy change fences held leases with the lifecycle type policy_changed. Only the current holder of a live lease may report. The local profile caps request, watch and journal sizes as defined in [the HTTP binding](http-0.1.md). A full journal MUST reject a new observation atomically and preserve the previous cursor.

## References

- [Related standards and drafts](related.md)
- [MCP Tasks](https://tasks.extensions.modelcontextprotocol.io/)
- [CloudEvents](https://github.com/cloudevents/spec)
- [OpenID AAuth](https://openid.net/wg/aauth/)
- [RFC 8174](https://www.rfc-editor.org/rfc/rfc8174.html)
