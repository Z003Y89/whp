# WHP 0.1 signed source observations

A strict coordinator MUST authenticate the worker and require a proof for every match or checked_no_match. Partial and blocked reports MUST omit source_proof. Configure the audience, clock and the source-to-key registry out of band. The audience MUST uniquely name a tenant and coordinator generation. Each logical source MUST name one stream incarnation. The watch ID MUST bind an immutable predicate, source and baseline at the issuing adapter. Reusing an ID for a changed predicate invalidates this binding.

The source signs an object with exactly these members. All strings are WHP ASCII identifiers. All numbers are nonnegative integers through 9007199254740991.

| Member | Value |
|---|---|
| context | Literal `whp.source_observation.0.1` |
| audience, watch_id, source, key_id | Deployment audience, watch ID, logical source and configured key name |
| issued_ms | UTC Unix milliseconds at issuance |
| report | Object containing exactly report_id, outcome, cursor_from, cursor_to, observed_through_ms and match_ids |

Normalize missing match_ids to an empty array and order the unique IDs by ASCII byte value. For this restricted subset, recursively sort object keys by ASCII byte value, serialize integers in decimal without leading zeros, encode compact JSON without whitespace or a terminal newline, then encode as UTF-8. This is the RFC 8785 encoding of this subset. The source signs these bytes with pure Ed25519 (RFC 8032). Never sign a caller-supplied digest. The HTTP source_proof object contains exactly key_id, issued_ms and signature. The signature encodes 64 bytes as canonical unpadded base64url. Public keys encode 32 raw bytes in lowercase hex. Epoch and worker identity are outside the signed object so a new authorized holder can retry the same observation.

Select the public key by the watch's configured source and proof key_id. Reconstruct the watch and audience from trusted state. Require observed_through_ms ≤ issued_ms ≤ the coordinator decision time, and decision time − issued_ms ≤ max_age_ms (default 300000). Check the cursor, current lease, epoch, deadline and freshness under the same serialized decision. A repeat of the same proof and body returns recorded=false while it is still admissible. An expired proof is rejected even for a previously accepted report. Reconcile a lost response by reading the journal and checking its digest. A replacement proof under an existing report ID changes its evidence and conflicts. Use a fresh report ID for a new observation at the current cursor.

The check journal retains key ID, issue time, signature and lowercase SHA-256 of the signed bytes. Independently verify against the original audience and the authenticated historical public key. Legacy journals may contain a digest alone or no evidence. A strict HTTP service requires a fresh approved baseline for a legacy database. The digest alone cannot authenticate anything.

A valid signature attributes the bounded statement to the holder of an authorized source private key. Coverage truth still depends on its completeness contract, stable sequence, predicate binding and key custody. Neither the clock nor the signature can detect an authorized source omitting a matching event inside a claimed complete interval. A strict consumer treats missing or unverifiable historical evidence as unknown. The journal provides no cryptographic protection against history deletion by a database administrator.
