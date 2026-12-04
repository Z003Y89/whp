"""Optional Ed25519 source attestation for the HTTP profile (RFC 8032)."""
from __future__ import annotations

import base64
import hashlib
import re

from .store import ProtocolError, canonical, token, uint

B64URL_SIG = re.compile(r"[A-Za-z0-9_-]{86}\Z")
HEX_PUBLIC = re.compile(r"[0-9a-f]{64}\Z")
POSITIVE = {"match", "checked_no_match"}


def signing_bytes(*, audience, watch_id, source, key_id, issued_ms, report):
    """RFC 8785-compatible encoding for this restricted ASCII/integer subset."""
    fields = ("report_id", "outcome", "cursor_from", "cursor_to", "observed_through_ms")
    try:
        values = {k: report[k] for k in fields}
    except KeyError as e:
        raise ProtocolError("invalid_attestation_payload") from e
    for f in ("cursor_from", "cursor_to", "observed_through_ms"):
        uint(values[f])
    token(values["report_id"])
    if not isinstance(values["outcome"], str) or values["outcome"] not in POSITIVE:
        raise ProtocolError("invalid_attestation_payload")
    matches = report.get("match_ids", [])
    if not isinstance(matches, list) or len(matches) > 256:
        raise ProtocolError("invalid_matches")
    values["match_ids"] = sorted(token(x) for x in matches)
    return canonical({
        "context": "whp.source_observation.0.1",
        "audience": token(audience), "watch_id": token(watch_id),
        "source": token(source), "key_id": token(key_id), "issued_ms": uint(issued_ms),
        "report": values,
    }).encode("ascii")


class AttestationPolicy:
    def __init__(self, *, audience, keys, max_age_ms=300_000):
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

        self.audience = token(audience)
        self.max_age_ms = uint(max_age_ms, minimum=1)
        if not isinstance(keys, dict) or not keys:
            raise ProtocolError("invalid_attestation_keys")
        self.keys = {}
        for source, entries in keys.items():
            token(source)
            if not isinstance(entries, dict) or not entries:
                raise ProtocolError("invalid_attestation_keys")
            for key_id, encoded in entries.items():
                token(key_id)
                if not isinstance(encoded, str) or not HEX_PUBLIC.fullmatch(encoded):
                    raise ProtocolError("invalid_attestation_keys")
                self.keys[source, key_id] = Ed25519PublicKey.from_public_bytes(
                    bytes.fromhex(encoded)
                )

    def verify(self, *, source, watch_id, now_ms, report, proof):
        from cryptography.exceptions import InvalidSignature

        if not isinstance(proof, dict) or set(proof) != {"key_id", "issued_ms", "signature"}:
            raise ProtocolError("source_proof_required")
        key_id = token(proof["key_id"])
        issued_ms = uint(proof["issued_ms"])
        key = self.keys.get((source, key_id))
        if key is None:
            raise ProtocolError("unknown_source_key")
        if issued_ms > now_ms or now_ms - issued_ms > self.max_age_ms:
            raise ProtocolError("stale_source_proof")
        sig_str = proof["signature"]
        if not isinstance(sig_str, str) or not B64URL_SIG.fullmatch(sig_str):
            raise ProtocolError("invalid_source_signature")
        signature = base64.urlsafe_b64decode(sig_str + "==")
        if base64.urlsafe_b64encode(signature).decode().rstrip("=") != sig_str:
            raise ProtocolError("invalid_source_signature")
        message = signing_bytes(
            audience=self.audience, watch_id=watch_id, source=source,
            key_id=key_id, issued_ms=issued_ms, report=report,
        )
        if report["observed_through_ms"] > issued_ms:
            raise ProtocolError("invalid_attestation_payload")
        try:
            key.verify(signature, message)
        except InvalidSignature as e:
            raise ProtocolError("invalid_source_signature") from e
        return {"source_key_id": key_id, "digest_sha256": hashlib.sha256(message).hexdigest(),
                "issued_ms": issued_ms, "signature": sig_str}
