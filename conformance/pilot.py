"""Owned synthetic HTTP client and isolated CLI process for conformance and measurements."""
import http.client
import json
import os
from pathlib import Path
import secrets
import selectors
import subprocess
import sys
import time

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey


def milliseconds():
    return time.time_ns() // 1_000_000


class Pilot:
    def __init__(self, directory, audience):
        self.path = Path(directory) / (audience + ".sqlite")
        self.audience = audience
        self.workers = [
            {"name": name, "role": role, "sources": ["fixture"],
             "expires_ms": milliseconds() + 600000, "secret": secrets.token_urlsafe(32)}
            for name, role in [("admin", "controller"), ("a", "worker"), ("b", "worker")]
        ]
        self.key = Ed25519PrivateKey.generate()
        self.proc = None
        self.idp = None

    def secret(self, name):
        return next(p["secret"] for p in self.workers if p["name"] == name)

    def start(self, port=0):
        public = self.key.public_key().public_bytes_raw().hex()
        sources = {s for p in self.workers for s in p["sources"]}
        config = {"audience": self.audience, "keys": {s: {"k1": public} for s in sources}}
        env = os.environ | {"WHP_PRINCIPALS": json.dumps(self.workers), "WHP_ATTESTATIONS": json.dumps(config)}
        flags = []
        if self.idp:
            env["WHP_IDP"] = json.dumps(self.idp)
            flags.append("--require-idp")
        self.proc = subprocess.Popen([sys.executable, "-m", "watch_handoff.http", "--require-source-proofs",
                                      "--db", str(self.path), "--port", str(port), *flags],
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
        with selectors.DefaultSelector() as selector:
            selector.register(self.proc.stdout, selectors.EVENT_READ)
            if not selector.select(6):
                self.stop()
                raise RuntimeError("WHP startup timed out")
            line = self.proc.stdout.readline().strip()
        if not line.startswith("WHP listening on 127.0.0.1:"):
            self.stop()
            raise RuntimeError("WHP startup rejected configuration")
        self.port = int(line.rsplit(":", 1)[1])

    def stop(self):
        if self.proc is not None:
            self.proc.kill()
            self.proc.communicate(timeout=6)
            self.proc = None

    def call(self, name, path="", body=None, *, credential=None):
        secret = credential if credential is not None else self.secret(name)
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=6)
        try:
            conn.request("GET" if body is None else "POST", "/v0.1/watches" + path,
                         None if body is None else json.dumps(body),
                         {"Authorization": "Bearer " + secret, "Content-Type": "application/json"})
            res = conn.getresponse()
            return res.status, json.loads(res.read())
        finally:
            conn.close()

    def ok(self, name, path="", body=None, *, status=200):
        actual, payload = self.call(name, path, body)
        if actual != status:
            raise AssertionError((actual, payload))
        return payload

    def create(self, ident="watch"):
        return self.ok("admin", body={"id": ident, "source": "fixture", "mode": "poll", "initial_cursor": 0,
                       "max_lag_ms": 5000, "deadline_ms": milliseconds() + 120000,
                       "allowed_action": "draft"}, status=201)
