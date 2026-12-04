from pathlib import Path
from tempfile import TemporaryDirectory
import json
import os
import secrets
import subprocess
import sys
import time
import unittest
from urllib.request import Request, urlopen

from watch_handoff import Store


@unittest.skipUnless(os.name == "posix", "hard-kill test is POSIX-specific")
class CrashRecoveryTest(unittest.TestCase):
    def test_acknowledged_checkpoint_and_intent_survive_process_kill(self):
        with TemporaryDirectory() as d:
            db = Path(d) / "crash.sqlite"
            workers = [
                {"name": p, "secret": secrets.token_urlsafe(32), "role": r, "sources": ["fixture"]}
                for p, r in [("admin", "controller"), ("a", "worker")]
            ]
            env = os.environ | {"WHP_PRINCIPALS": json.dumps(workers)}
            proc = subprocess.Popen(
                [sys.executable, "-m", "watch_handoff.http", "--unsigned-fixture", "--db", str(db), "--port", "0"],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env,
            )
            try:
                line = proc.stdout.readline()
                self.assertTrue(line.startswith("WHP listening on 127.0.0.1:"), line)
                base = "http://" + line.strip().rsplit(" ", 1)[1] + "/v0.1/watches"
                now = time.time_ns() // 1_000_000

                def post(path, body, who):
                    req = Request(base + path, method="POST", data=json.dumps(body).encode(),
                                  headers={"Content-Type": "application/json",
                                           "Authorization": "Bearer " + workers[who]["secret"]})
                    with urlopen(req, timeout=4) as resp:
                        return json.load(resp)

                post("", {"id": "crash", "source": "fixture", "mode": "poll",
                          "initial_cursor": 0, "deadline_ms": now + 120000, "max_lag_ms": 1000,
                          "allowed_action": "draft"}, 0)
                lease = post("/crash/claim", {"lease_ms": 60000}, 1)
                result = post("/crash/report", {
                    "epoch": lease["epoch"], "report_id": "result-1", "outcome": "match",
                    "cursor_from": 0, "cursor_to": 1, "observed_through_ms": now,
                    "match_ids": ["one"],
                }, 1)
                self.assertTrue(result["recorded"])
            finally:
                proc.kill()
                proc.communicate(timeout=5)
            restarted = Store(db)
            try:
                view = restarted.snapshot("crash")
                self.assertEqual(view["watch"]["cursor"], 1)
                self.assertEqual(view["checks"][0]["report_id"], "result-1")
                self.assertEqual(len(view["intents"]), 1)
            finally:
                restarted.close()
