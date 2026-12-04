"""Cross-language, authenticated, real TCP integration tests on loopback."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import http.client
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
from tempfile import TemporaryDirectory
from threading import Thread
import unittest

from watch_handoff.http import Coordinator, parse_principals


class HttpProfileTest(unittest.TestCase):
    def setUp(self):
        fixture = TemporaryDirectory()
        self.addCleanup(fixture.cleanup)
        self.path = Path(fixture.name) / "protocol.sqlite"
        self.now = 1_000
        config = [
            {"name": name, "secret": secrets.token_urlsafe(32), "role": role, "sources": [source]}
            for name, role, source in [
                ("controller", "controller", "fixture.booking"),
                ("worker-a", "worker", "fixture.booking"),
                ("worker-b", "worker", "fixture.booking"),
                ("reader", "reader", "fixture.booking"),
                ("other-worker", "worker", "isolated.booking"),
            ]
        ]
        self.principals = parse_principals(json.dumps(config))
        self.secrets = {i["name"]: i["secret"] for i in config}

    @contextmanager
    def server(self):
        with Coordinator(self.path, self.principals, clock=lambda: self.now) as service:
            thread = Thread(target=service.serve_forever, kwargs={"poll_interval": .025})
            thread.start()
            self.port = service.server_port
            try:
                yield
            finally:
                service.shutdown()
                thread.join(2)

    def call(self, identity, path="", body=None, raw=None):
        headers = {}
        if identity:
            headers["Authorization"] = "Bearer " + self.secrets[identity]
        if body is not None or raw is not None:
            headers["Content-Type"] = "application/json"
            raw = raw if raw is not None else json.dumps(body)
        with Connection("127.0.0.1", self.port, timeout=6) as conn:
            conn.request("GET" if raw is None else "POST", "/v0.1/watches" + path, raw, headers)
            res = conn.getresponse()
            return res.status, json.loads(res.read())

    def ok(self, identity, path="", body=None, status=200):
        actual, msg = self.call(identity, path, body)
        self.assertEqual(actual, status, msg)
        return msg

    def create(self):
        body = dict(
            id="fixture", source="fixture.booking", mode="poll", initial_cursor=4,
            deadline_ms=200_000, max_lag_ms=500, allowed_action="prepare_draft",
        )
        self.assertEqual(self.ok("controller", body=body, status=201)["state"], "unowned")

    def claim(self):
        return self.ok("worker-a", "/fixture/claim", {"lease_ms": 60000})["epoch"]

    def report(self, identity, epoch, **changes):
        return self.call(identity, "/fixture/report", {
            "epoch": epoch, "outcome": "checked_no_match", "report_id": "p-1",
            "cursor_from": 4, "cursor_to": 4, "observed_through_ms": self.now,
        } | changes)

    def test_authentication_scope_and_role(self):
        with self.server():
            self.assertEqual(self.call(None, "/fixture")[0], 401)
            self.create()
            self.assertEqual(self.call("other-worker", "/fixture")[0], 404)
            self.assertEqual(self.call("reader", "/fixture/claim", {"lease_ms": 1000})[0], 403)
            self.assertEqual(self.call("worker-a", "/fixture/cancel", {})[0], 403)
            self.assertEqual(self.ok("reader", "/fixture")["state"], "unowned")
            epoch = self.claim()
            self.assertEqual(self.report("worker-b", epoch)[1]["error"], "stale_lease")

    def test_rejects_duplicate_keys_and_large_body(self):
        with self.server():
            self.create()
            self.assertEqual(
                self.call("worker-a", "/fixture/claim", raw='{"lease_ms":1,"lease_ms":2}'),
                (400, {"error": "duplicate_json_key"}),
            )
            self.assertEqual(
                self.call("worker-a", "/fixture/claim", raw=" " * 48001)[0], 413,
            )

    def test_authenticated_cross_language_handoff_survives_restart(self):
        self.assertIsNotNone(shutil.which("node"), "install Node.js 20+ for interop tests")
        with self.server():
            self.create()
            epoch = self.claim()
            code, _ = self.report("worker-a", epoch, outcome="blocked",
                                  observed_through_ms=None, reason_code="source_offline")
            self.assertEqual(code, 200)
            self.ok("worker-a", "/fixture/offer", {
                "epoch": epoch, "offer_id": "take-1", "recipient": "worker-b", "ttl_ms": 1000,
            })
            self.assertEqual(self.call("worker-a", "/fixture/accept", {
                "offer_id": "take-1", "lease_ms": 60000,
            })[0], 404)
        with self.server():
            self.assertEqual(self.ok("reader", "/fixture")["coverage_health"], "blocked")
            self.now += 50
            subprocess.run(
                ["node", str(Path(__file__).parent.parent / "examples/worker-b.mjs")],
                env=os.environ | {
                    "WHP_DEMO_HTTP": f"http://127.0.0.1:{self.port}",
                    "WHP_DEMO_SECRET": self.secrets["worker-b"],
                    "WHP_DEMO_CLOCK": str(self.now),
                },
                check=True, timeout=15,
            )
            self.assertEqual(self.report("worker-a", epoch)[1]["error"], "stale_lease")
            before = self.ok("reader", "/fixture")
            self.assertEqual((before["watch"]["cursor"], len(before["intents"])), (6, 1))
            self.ok("controller", "/fixture/cancel", {})
            new_epoch = before["watch"]["epoch"]
            self.assertEqual(self.report("worker-b", new_epoch, cursor_from=6, cursor_to=6),
                             (409, {"error": "cancelled"}))
            self.assertEqual(self.ok("reader", "/fixture")["state"], "cancelled")

    def test_cancel_racing_reports_fences_later_writes(self):
        with self.server():
            self.create()
            epoch = self.claim()
            def writer(i):
                return self.report("worker-a", epoch, report_id=f"check-{i}")[0]
            with ThreadPoolExecutor(max_workers=8) as pool:
                writes = [pool.submit(writer, i) for i in range(24)]
                self.ok("controller", "/fixture/cancel", {})
                self.assertTrue(all(f.result() in (200, 409) for f in writes))
            for i in range(3):
                self.assertEqual(writer(i + 100), 409)
            s = self.ok("reader", "/fixture")
            self.assertEqual(s["state"], "cancelled")
            self.assertEqual(s["watch"]["epoch"], epoch + 1)


class Connection(http.client.HTTPConnection):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


if __name__ == "__main__":
    unittest.main()
