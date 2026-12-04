import base64
import unittest

from watch_handoff import ProtocolError
from watch_handoff.attest import AttestationPolicy, signing_bytes

try:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
except ImportError:
    Ed25519PrivateKey = None


@unittest.skipIf(Ed25519PrivateKey is None, "install the signed extra for proof conformance")
class ProofTest(unittest.TestCase):
    def setUp(self):
        self.private = Ed25519PrivateKey.generate()
        self.policy = AttestationPolicy(
            audience="coordinator-a",
            keys={"fixture": {"k1": self.private.public_key().public_bytes_raw().hex()}},
            max_age_ms=1000,
        )
        self.report = {"report_id": "test", "outcome": "checked_no_match",
                       "cursor_from": 4, "cursor_to": 5, "observed_through_ms": 1000}
        self.proof = {"key_id": "k1", "issued_ms": 1010}
        data = signing_bytes(audience="coordinator-a", source="fixture", watch_id="watch-a",
                             report=self.report, **self.proof)
        self.proof["signature"] = base64.urlsafe_b64encode(
            self.private.sign(data)).decode().rstrip("=")

    def verify(self, **kw):
        return self.policy.verify(**({
            "source": "fixture", "watch_id": "watch-a", "now_ms": 1030,
            "report": self.report, "proof": self.proof,
        } | kw))

    def test_valid(self):
        self.assertEqual(self.verify()["source_key_id"], "k1")

    def test_scope_and_integrity(self):
        with self.assertRaisesRegex(ProtocolError, "invalid_source_signature"):
            self.verify(watch_id="watch-b")
        with self.assertRaisesRegex(ProtocolError, "invalid_source_signature"):
            self.verify(report=self.report | {"cursor_to": 6})
        with self.assertRaisesRegex(ProtocolError, "unknown_source_key"):
            self.verify(source="other")

    def test_proof_missing_and_expired(self):
        with self.assertRaisesRegex(ProtocolError, "source_proof_required"):
            self.verify(proof=None)
        with self.assertRaisesRegex(ProtocolError, "stale_source_proof"):
            self.verify(now_ms=3000)
