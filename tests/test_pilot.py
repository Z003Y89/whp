import base64
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import secrets
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat
from jsonschema import Draft202012Validator
from conformance.contracts import validate
from conformance.synthetic_idp import issuer
from conformance.pilot import Pilot, milliseconds
from watch_handoff import ProtocolError, Store
from watch_handoff.attest import AttestationPolicy, signing_bytes


class StrictPilotTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = tmp.name
        self.p = self.pilot("synthetic-a")

    def pilot(self, name):
        p = Pilot(self.directory, name)
        self.addCleanup(p.stop)
        p.start()
        return p

    def prepare(self, p):
        p.create()
        return p.ok("a", "/watch/claim", {"lease_ms": 60000})["epoch"]

    def test_strict_handoff_crash_and_backup(self):
        p = Pilot(self.directory, "strict-idp-handoff")
        with issuer(self.directory, p):
            self.addCleanup(p.stop)
            p.start()
            self.check_handoff_restore(p)

    def check_handoff_restore(self, p):
        epoch = self.prepare(p)
        p.ok("a", "/watch/report", {"epoch": epoch, "report_id": "down", "cursor_from": 0,
             "cursor_to": 0, "outcome": "blocked", "reason_code": "adapter_offline"})
        p.ok("a", "/watch/offer", {"epoch": epoch, "offer_id": "take", "recipient": "b", "ttl_ms": 60000})
        p.stop()
        p.start()
        key = p.key.private_bytes(Encoding.DER, PrivateFormat.PKCS8, NoEncryption())
        config = dict(port=p.port, audience=p.audience, secret=p.secret("b"),
                      pkcs8=base64.b64encode(key).decode(), public_hex=p.key.public_key().public_bytes_raw().hex())
        worker = subprocess.run(["node", "conformance/strict-worker.mjs"], input=json.dumps(config),
                                capture_output=True, text=True, timeout=15)
        self.assertEqual(worker.returncode, 0, worker.stderr)
        packet = json.loads(worker.stdout)
        validate("ReportStrict", packet)
        before = p.ok("admin", "/watch")
        validate("Snapshot", before)
        Draft202012Validator(json.loads(Path("spec/snapshot.schema.json").read_text())).validate(before)
        self.assertEqual((before["watch"]["cursor"], len(before["intents"])), (2, 2))
        self.assertEqual(p.call("a", "/watch/report", packet | {"epoch": epoch})[1]["error"], "stale_lease")
        copy = Path(self.directory) / "backup.sqlite"
        src = sqlite3.connect(p.path)
        dest = sqlite3.connect(copy)
        try:
            src.backup(dest)
            self.assertEqual(dest.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        finally:
            src.close()
            dest.close()
        p.stop()
        p.path = copy
        p.start()
        after = p.ok("admin", "/watch")
        for key in ("watch", "holder", "checks", "intents", "lifecycle"):
            self.assertEqual(after[key], before[key])
        self.assertEqual(p.ok("b", "/watch/report", packet), {"recorded": False})
        p.create("other")
        new_lease = p.ok("b", "/other/claim", {"lease_ms": 5000})
        self.assertEqual(p.call("b", "/other/report", packet | {"epoch": new_lease["epoch"]})[1]["error"],
                         "invalid_source_signature")

    def test_rotation_scope_and_offers(self):
        p = self.p
        epoch = self.prepare(p)
        p.ok("a", "/watch/offer", {"epoch": epoch, "offer_id": "take", "recipient": "b", "ttl_ms": 60000})
        p.stop()
        old_a = p.secret("a")
        p.workers[1].update(secret=secrets.token_urlsafe(32), sources=["separate"])
        old_key = p.key
        p.key = Ed25519PrivateKey.generate()
        p.start()
        self.assertEqual(p.call("a", "/watch", credential=old_a)[0], 401)
        self.assertEqual(p.call("a", "/watch"), (404, {"error": "not_found"}))
        self.assertEqual(p.call("b", "/watch/accept", {"offer_id": "take", "lease_ms": 1000})[0], 409)
        self.assertEqual(p.ok("admin", "/watch")["state"], "unowned")
        fresh = p.ok("b", "/watch/claim", {"lease_ms": 60000})
        now = milliseconds()
        report = dict(epoch=fresh["epoch"], report_id="r", cursor_from=0, cursor_to=0,
                      outcome="checked_no_match", observed_through_ms=now)
        proof = {"key_id": "k1", "issued_ms": now}
        data = signing_bytes(watch_id="watch", source="fixture", audience=p.audience, report=report, **proof)
        def signed(key):
            sig = base64.urlsafe_b64encode(key.sign(data)).decode().rstrip("=")
            return report | {"source_proof": proof | {"signature": sig}}
        self.assertEqual(p.call("b", "/watch/report", signed(old_key))[1]["error"], "invalid_source_signature")
        self.assertEqual(p.ok("b", "/watch/report", signed(p.key)), {"recorded": True})

    def test_strict_http_proof_scope_and_time(self):
        p = self.p
        epoch = self.prepare(p)
        now = milliseconds()
        base = dict(epoch=epoch, report_id="range", outcome="checked_no_match", cursor_from=0,
                    cursor_to=0, observed_through_ms=now-400000)
        for source, audience, issued, key_id, expected in [
            ("other", p.audience, now, "k1", "invalid_source_signature"),
            ("fixture", "wrong", now, "k1", "invalid_source_signature"),
            ("fixture", p.audience, now-310000, "k1", "stale_source_proof"),
            ("fixture", p.audience, now+300000, "k1", "stale_source_proof"),
            ("fixture", p.audience, now, "retired", "unknown_source_key"),
        ]:
            proof = dict(key_id=key_id, issued_ms=issued)
            message = signing_bytes(audience=audience, source=source, watch_id="watch", report=base, **proof)
            proof["signature"] = base64.urlsafe_b64encode(p.key.sign(message)).decode().rstrip("=")
            payload = base | {"source_proof": proof}
            validate("ReportStrict", payload)
            self.assertEqual(p.call("a", "/watch/report", payload), (400, {"error": expected}))
        self.assertEqual(p.ok("admin", "/watch")["checks"], [])

    def test_concurrent_tenant_isolation(self):
        a, b = self.p, self.pilot("synthetic-b")
        def exercise(pair):
            own, other = pair
            epoch = self.prepare(own)
            own.ok("a", "/watch/report", {"epoch": epoch, "report_id": own.audience, "cursor_from": 0,
                    "cursor_to": 0, "outcome": "partial", "reason_code": "permanent_gap"})
            self.assertEqual(other.call("admin", "/watch", credential=own.secret("admin"))[0], 401)
            view = own.ok("admin", "/watch")
            self.assertEqual([c["report_id"] for c in view["checks"]], [own.audience])
            self.assertEqual((view["coverage_health"], view["watch"]["coverage_ms"]), ("partial", None))
        with ThreadPoolExecutor(2) as pool:
            list(pool.map(exercise, [(a,b), (b,a)]))

    def test_clock_after_observed_expiry_and_rejected_write(self):
        now = [100]
        path = Path(self.directory) / "clock.sqlite"
        s = Store(path, clock=lambda: now[0])
        try:
            s.create("w", source="fixture", mode="poll", initial_cursor=0, deadline_ms=500, max_lag_ms=5)
            lease = s.claim("w", "a", 100)
            now[0] = 200
            self.assertEqual(s.snapshot("w")["state"], "unowned")
        finally:
            s.close()
        s = Store(path, clock=lambda: now[0])
        self.addCleanup(s.close)
        now[0] = 199
        with self.assertRaisesRegex(ProtocolError, "clock_rollback"):
            s.renew(lease, 100)
        now[0] = 300
        with self.assertRaisesRegex(ProtocolError, "stale_lease"):
            s.renew(lease, 100)
        now[0] = 299
        with self.assertRaisesRegex(ProtocolError, "clock_rollback"):
            s.snapshot("w")
        self.assertTrue(s.cancel("w"))
        now[0] = 301
        self.assertEqual(s.snapshot("w")["state"], "cancelled")

    def test_strict_default_requires_keys(self):
        env = dict(os.environ, WHP_PRINCIPALS=json.dumps(self.p.workers))
        env.pop("WHP_ATTESTATIONS", None)
        p = subprocess.run([sys.executable, "-m", "watch_handoff.http", "--port", "0",
                            "--db", str(Path(self.directory) / "empty.sqlite")],
                           env=env, timeout=5, capture_output=True)
        self.assertEqual(p.returncode, 2)
        self.assertNotIn(self.p.secret("a").encode(), p.stderr)

    def test_shared_proof(self):
        v = json.loads(Path("conformance/proof.json").read_text())
        args = {k: v["proof"][k] for k in ("key_id", "issued_ms")}
        self.assertEqual(signing_bytes(**v["scope"], **args, report=v["report"]).decode(), v["canonical"])
        policy = AttestationPolicy(audience=v["scope"]["audience"], keys={"fixture":{"k1":v["public_hex"]}})
        self.assertEqual(policy.verify(source="fixture", watch_id=v["scope"]["watch_id"],
                         now_ms=args["issued_ms"], report=v["report"], proof=v["proof"])["digest_sha256"], v["sha256"])
        subprocess.run(["node", "conformance/verify-vector.mjs"], check=True, timeout=5)
