# WHP 0.1 HTTP interoperability profile

This is a binding for the single-source [core profile](whp-0.1.md). Clients
need no shared runtime, model provider, or storage access. Use HTTPS between
trust domains. The reference binds only to IPv4 loopback; a TLS/authentication
gateway and independent deployment review are required for remote use.

## Authentication and scope

The enterprise profile enrolls finite-lived opaque bearer credentials for one tenant and introspects them before admission. An isolated signed fixture may use local enrollment alone. Authenticated identity determines the actor. Caller-supplied actor fields are invalid. Controllers create and cancel
watches; workers claim, renew, offer, accept, and report; readers cannot mutate.
All accesses are further restricted to an allowed logical source. Do not assign
a source to a principal if they cannot see all watches and journal records
under that source. This profile does not define cross-tenant authorization.

The reference accepts an environment variable `WHP_PRINCIPALS`: a JSON array
of objects with `name`, `secret`, `role` (`controller`, `worker`, or `reader`),
`sources` (nonempty string array), and `expires_ms` (finite UTC milliseconds in strict mode). Generate secrets with a cryptographically
secure random generator and inject them through a secret manager, not source
control or CLI arguments. Reference secrets are 32–256 base64url characters.
For the enterprise evaluation CLI use `python -m watch_handoff.http --require-source-proofs --require-idp --db /secure/path/whp.sqlite --port 8765`.
Port 0 lets the OS allocate a loopback port for tests.
The config never travels with a watch.

## Endpoints

Root: `/v0.1/watches`. In the table, `/{id}` is relative to that root.
Use UTF-8 JSON with `Content-Type: application/json` and Content-Length on
POST. Unknown or duplicate keys are errors. No request may exceed 48,000 bytes
in the reference. Profile operation responses are non-cacheable JSON. HTTP parser or unsupported-method errors can occur before dispatch. See [OpenAPI](openapi.json).

| Method / path | Role | Request | Success |
|---|---|---|---|
| POST root | Controller | `id, source, mode, initial_cursor, deadline_ms, max_lag_ms`, optional `allowed_action` | 201 snapshot |
| GET `/{id}` | All | None | 200 snapshot |
| POST `/{id}/claim` | Worker | `lease_ms` | 200 lease |
| POST `/{id}/renew` | Current worker | `epoch, lease_ms` | 200 lease |
| POST `/{id}/offer` | Current worker | `epoch, offer_id, recipient, ttl_ms` | 200 `expires_ms` |
| POST `/{id}/accept` | Named recipient | `offer_id, lease_ms` | 200 new lease |
| POST `/{id}/report` | Current worker | `epoch, report_id, outcome, cursor_from, cursor_to`, optional `observed_through_ms, match_ids, reason_code, source_proof` subject to core rules | 200 `recorded` boolean |
| POST `/{id}/cancel` | Controller | Empty object | 200 `cancelled` boolean (false if already cancelled) |

A lease response contains `watch_id, holder, epoch, expires_ms`.
The maximum reference lease and offer duration is 300,000 ms.
A snapshot records `as_of_ms` and effective `lease_expires_ms`; the latter
is null if there is no active lease.

Acceptance MUST atomically check the offered epoch, matching recipient, source
authorization, offer expiry, current sender, and current watch state, then
fence the former owner. A pending offer cannot outlive the sender's active
lease or the watch deadline. The coordinator MUST NOT allow another principal
to take over using only a watch or offer ID. Retrying successful acceptance
returns the same lease only while its epoch is current and it is unexpired.
A successful claim whose response was lost is discoverable in the authorized
snapshot; use its current holder, epoch and expiry or wait for expiry, do not
assume a failed HTTP response means no claim committed. Offer IDs and report IDs
are scoped by watch. Use a new offer after its expiry.

Errors have the shape `{"error":"machine_readable_code"}`: 400 malformed
request, 401 missing/invalid identity, 403 disallowed action/scope, 404 missing
or hidden resource, 409 ownership/expiry/replay conflict, 413 request too large,
415 unsupported media type, 503 temporary coordinator error. Treat a network
timeout as ambiguous, and reconcile before retrying potentially effectful work.


## Signed and enterprise profiles

The default CLI requires expiring principals and WHP_ATTESTATIONS. That object contains audience, keys and optional max_age_ms. The keys object maps each logical source to a map of key IDs and raw public keys in lowercase hex. Every enrolled source must have a key. A match or checked_no_match requires a source_proof object. In unsigned fixture mode any supplied proof is an error. Partial and blocked reports always omit it. See [the normative proof encoding](source-proof-0.1.md).

For the enterprise evaluation also pass --require-idp. WHP_IDP contains url (an HTTPS introspection endpoint without query, userinfo or fragment), issuer, audience, client_id, client_secret and optionally ca_file. The audience must equal the source-proof audience. Use a separate confidential introspection client per tenant. The service matches the opaque bearer to pre-enrollment and POSTs a form-encoded token over verified TLS with client authentication. There are no redirects or cached allow decisions. Require active=true, exact iss and sub, audience membership, finite integer exp, nbf if supplied, the role scope whp.ROLE and an allowed whp.source.SOURCE scope. IdP exp and nbf are Unix seconds. Effective authority is the intersection with enrolled permissions. A positive decision lasts at most two seconds through transaction admission, bounded by both expiries. A concurrent revocation can race a decision already admitted. The next request consulting a revoked grant fails. Accepting a pending offer rechecks the sender's live scope. Malformed or unavailable identity service replies fail closed. The same database cannot reopen under a different identity-service binding or in unsigned mode. [RFC 7662](https://www.rfc-editor.org/rfc/rfc7662.html)

128 watches per tenant; 1,024 reports, 2,097,152 normalized body bytes, 4,096 local intents and 2,048 ordinary lifecycle entries per watch. Final cancellation and policy fencing remain possible. On capacity_reached (409), stop or seek a newly approved baseline. On clock_rollback or identity_unavailable (503), do not advance the source cursor. Local request and reconciliation limits are described in the [pilot runbook](../docs/pilot.md).
