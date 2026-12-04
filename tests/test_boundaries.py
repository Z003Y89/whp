from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import http.client
import json
from pathlib import Path
import secrets
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Barrier
import time
import unittest

from conformance.pilot import Pilot, milliseconds
from watch_handoff import ProtocolError, Store


class BoundaryTest(unittest.TestCase):
    def test_lost_response_and_stale_backup(self):
        with TemporaryDirectory() as d:
            p = Pilot(d, "tenant")
            self.addCleanup(p.stop)
            p.start()
            p.create()
            conn = http.client.HTTPConnection("127.0.0.1", p.port, timeout=5)
            conn.request("POST", "/v0.1/watches/watch/claim", json.dumps({"lease_ms": 60000}),
                         {"authorization": "Bearer " + p.secret("a"), "content-type": "application/json"})
            conn.close()  # Caller discards its response before reading any bytes.
            limit = time.monotonic() + 3
            while time.monotonic() < limit:
                s = p.ok("admin", "/watch")
                if s["holder"] == "a":
                    break
                time.sleep(.01)
            self.assertEqual((s["holder"], s["watch"]["epoch"]), ("a", 1))
            backup = Path(d) / "point-in-time.sqlite"
            restored = Path(d) / "sealed.sqlite"
            command = [sys.executable, "-m", "watch_handoff.recovery"]
            subprocess.run(command + ["backup", str(p.path), str(backup)], check=True, timeout=5)
            p.ok("admin", "/watch/cancel", {})
            p.stop()
            subprocess.run(command + ["restore-sealed", str(backup), str(restored)], check=True, timeout=5)
            p.path = restored
            p.start()
            self.assertEqual(p.ok("admin", "/watch")["state"], "cancelled")
            self.assertEqual(p.call("a", "/watch/renew", {"epoch": 1, "lease_ms": 1000})[0], 409)

    def test_expired_credential_on_live_lease(self):
        with TemporaryDirectory() as d:
            p = Pilot(d, "tenant")
            self.addCleanup(p.stop)
            p.workers[1]["expires_ms"] = milliseconds() + 1200
            p.start()
            p.create()
            p.ok("a", "/watch/claim", {"lease_ms": 60000})
            p.ok("a", "/watch/offer", {"epoch": 1, "offer_id": "offer", "recipient": "b", "ttl_ms": 60000})
            time.sleep(max(0, (p.workers[1]["expires_ms"] - milliseconds())/1000) + .01)
            self.assertEqual(p.call("a", "/watch/renew", {"epoch": 1, "lease_ms": 100})[0], 401)
            self.assertEqual(p.call("b", "/watch/accept", {"offer_id": "offer", "lease_ms": 100})[0], 409)

    def test_transfer_cancel_and_exact_expiry_races(self):
        with TemporaryDirectory() as d:
            path = Path(d) / "races.sqlite"
            now = [100]
            with closing(Store(path, clock=lambda: now[0])) as coordinator:
                def prepare(w):
                    coordinator.create(w, source="fixture", mode="poll", initial_cursor=0,
                                       deadline_ms=2000, max_lag_ms=5)
                    lease = coordinator.claim(w, "a", 100)
                    coordinator.offer(lease, offer_id="offer", recipient="b", ttl_ms=100)
                def race(first, second):
                    barrier = Barrier(2)
                    def run(fn):
                        with closing(Store(path, initialize=False, clock=lambda: now[0])) as st:
                            barrier.wait(timeout=5)
                            try:
                                return fn(st)
                            except ProtocolError as error:
                                return str(error)
                    with ThreadPoolExecutor(2) as pool:
                        return list(pool.map(run, (first,second)))
                prepare("w")
                result = race(lambda st: st.accept("w", offer_id="offer", recipient="b", lease_ms=5),
                              lambda st: st.cancel("w"))
                self.assertTrue(result[1])
                view = coordinator.snapshot("w")
                self.assertEqual((view["state"], view["lifecycle"][-1]["type"]), ("cancelled", "cancelled"))
                self.assertEqual(view["watch"]["epoch"], 2 if result[0] == "cancelled" else 3)
                prepare("v")
                now[0] = 200
                result = race(lambda st: st.accept("v", offer_id="offer", recipient="b", lease_ms=5),
                              lambda st: st.claim("v", "c", 100))
                self.assertEqual(result[0], "stale_offer")
                self.assertEqual((result[1].epoch, coordinator.snapshot("v")["holder"]), (2, "c"))

    def test_journal_capacity_is_atomic_and_cancel_available(self):
        with TemporaryDirectory() as d, closing(Store(Path(d) / "cap.sqlite", clock=lambda: 5)) as s:
            s.create("w", source="s", mode="poll", initial_cursor=0, deadline_ms=200, max_lag_ms=1)
            lease = s.claim("w", "a", 50)
            for i in range(1024):
                s.report(lease, report_id=f"r{i}", outcome="checked_no_match", cursor_from=i, cursor_to=i+1,
                         observed_through_ms=5)
            with self.assertRaisesRegex(ProtocolError, "capacity_reached"):
                s.report(lease, report_id="over", outcome="match", cursor_from=1024, cursor_to=1025,
                         observed_through_ms=5, match_ids=["e"])
            self.assertTrue(s.cancel("w"))
            view = s.snapshot("w")
            self.assertEqual((view["watch"]["cursor"], len(view["checks"]), view["intents"]), (1024,1024,[]))
