"""Owned synthetic timetable feed. Source authentication keys stay with the fixture."""
import base64
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import re
from threading import Thread

from conformance.pilot import milliseconds
from examples.synthetic_source import Observation, inspect
from watch_handoff.attest import signing_bytes


@contextmanager
def timetable(pilot, covered_count):
    # The first page contains routine updates. The last position is a cancellation.
    rows = [(i, f"update-{i}", False) for i in range(1, covered_count + 2)]
    rows.append((covered_count + 2, "train-cancelled", True))
    reads = []
    stages = ("complete", "offline", "incomplete", "restored")

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            query = re.fullmatch(r"/changes\?after=([0-9]+)", self.path)
            if not query or len(reads) >= len(stages):
                return self.send_error(400)
            cursor = int(query[1])
            stage = stages[len(reads)]
            upper = covered_count if stage == "complete" else len(rows)
            page = rows[cursor:upper]
            if stage == "offline":
                reads.append((cursor, []))
                return self.send_error(503)
            if stage == "incomplete":
                page = page[1:]  # The feed lost the first position after the checkpoint.
            reads.append((cursor, [row[0] for row in page]))
            now = milliseconds()
            packet = inspect(Observation(upper, now, tuple(page)), cursor, stage)
            if packet["outcome"] in ("match", "checked_no_match"):
                proof = {"key_id": "k1", "issued_ms": now}
                message = signing_bytes(audience=pilot.audience, watch_id="watch", source="fixture",
                                        report=packet, **proof)
                signature = base64.urlsafe_b64encode(pilot.key.sign(message)).decode().rstrip("=")
                packet["source_proof"] = proof | {"signature": signature}
            body = json.dumps(packet).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02})
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/changes", reads
        finally:
            server.shutdown()
            thread.join()
