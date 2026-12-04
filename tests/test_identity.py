from tempfile import TemporaryDirectory
import unittest
from conformance.pilot import Pilot
from conformance.synthetic_idp import issuer


class IdentityTest(unittest.TestCase):
    def test_https_introspection_revocation_outage_and_scope(self):
        with TemporaryDirectory() as directory:
            p = Pilot(directory, "tenant-test")
            with issuer(directory, p) as authority:
                self.addCleanup(p.stop)
                p.start()
                p.create()
                p.ok("a", "/watch/claim", {"lease_ms": 60000})
                p.ok("a", "/watch/offer", {"offer_id": "take", "recipient": "b", "ttl_ms": 60000, "epoch": 1})
                claims = authority["claims"][p.secret("a")]
                claims["active"] = False
                self.assertEqual(p.call("a", "/watch")[0], 401)
                self.assertEqual(p.call("b", "/watch/accept", {"offer_id": "take", "lease_ms": 1000})[0], 409)
                authority["available"] = False
                self.assertEqual(p.call("admin", "/watch/cancel", {}), (503, {"error": "identity_unavailable"}))
                authority["available"] = True
                view = p.ok("admin", "/watch")
                self.assertEqual((view["state"], view["watch"]["epoch"]), ("active", 1))
                claims["active"] = True
                for field, value, expected in [("sub","other",401), ("aud","other",401), ("iss","other",401),
                                                ("exp",1,401), ("scope","whp.worker whp.source.other",403)]:
                    old = claims[field]
                    claims[field] = value
                    self.assertEqual(p.call("a", "/watch")[0], expected)
                    claims[field] = old
                self.assertEqual(p.ok("b", "/watch/accept", {"offer_id":"take","lease_ms":1000})["epoch"], 2)
                p.stop()
                p.idp = None
                with self.assertRaisesRegex(RuntimeError, "startup rejected configuration"):
                    p.start()
