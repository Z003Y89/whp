import http.client
import json
from pathlib import Path
import secrets
import subprocess
from tempfile import TemporaryDirectory
from threading import Thread
import unittest

from watch_handoff.http import Coordinator, parse_principals


class TraceTest(unittest.TestCase):
    def test_wire_and_independent_model(self):
        trace = json.loads(Path("conformance/trace.json").read_text())
        subprocess.run(["node", "conformance/model.mjs"], check=True, timeout=5)
        principals = parse_principals(json.dumps([
            {"name": n, "role": r, "sources": ["fixture"], "secret": secrets.token_urlsafe(32)}
            for n, r in [("a", "worker"), ("b", "worker"), ("admin", "controller")]]))
        keys = {p.name: p.secret for p in principals}
        clock = [100]
        with TemporaryDirectory() as d, Coordinator(Path(d) / "trace.sqlite", principals,
                                                  clock=lambda: clock[0]) as server:
            thread = Thread(target=server.serve_forever, kwargs={"poll_interval": .01})
            thread.start()
            def request(who, verb, body):
                route = {"snapshot": "/w", "create": ""}.get(verb, "/w/" + verb)
                conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
                try:
                    conn.request("GET" if body is None else "POST", "/v0.1/watches" + route,
                                 None if body is None else json.dumps(body),
                                 {"authorization": "Bearer " + keys[who], "content-type": "application/json"})
                    response = conn.getresponse()
                    return response.status, json.loads(response.read())
                finally:
                    conn.close()
            try:
                for step in trace:
                    clock[0] = step["t"]
                    status, msg = request(step["actor"], step["op"], step["body"])
                    self.assertEqual(status, step["status"], (step, msg))
                    _, view = request("admin", "snapshot", None)
                    actual = dict(state=view["state"], holder=view["holder"], health=view["coverage_health"],
                                  epoch=view["watch"]["epoch"], cursor=view["watch"]["cursor"],
                                  intents=len(view["intents"]))
                    self.assertEqual(actual, step["view"])
            finally:
                server.shutdown()
                thread.join()
