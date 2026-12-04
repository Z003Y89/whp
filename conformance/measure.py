"""Eight synthetic sources of work in one tenant. Prints measurements and checks every result."""
import base64
from contextlib import ExitStack
from concurrent.futures import ThreadPoolExecutor
import json
import math
import platform
import sqlite3
import statistics
from tempfile import TemporaryDirectory
from time import perf_counter

from conformance.synthetic_idp import issuer
from conformance.pilot import Pilot, milliseconds
from watch_handoff.attest import signing_bytes


def measure():
    with TemporaryDirectory() as d, ExitStack() as stack:
        p = Pilot(d, "load-fixture")
        stack.enter_context(issuer(d, p))
        p.start()
        try:
            watches = [f"w-{i}" for i in range(8)]
            leases = {}
            for w in watches:
                p.create(w)
                leases[w] = p.ok("a", f"/{w}/claim", {"lease_ms": 120000})["epoch"]
            def drive(w):
                latencies = []
                for i in range(16):
                    now = milliseconds()
                    report = dict(report_id=f"r-{i}", outcome="checked_no_match", cursor_from=i,
                                  cursor_to=i+1, observed_through_ms=now, epoch=leases[w])
                    proof = {"key_id": "k1", "issued_ms": now}
                    msg = signing_bytes(audience=p.audience, watch_id=w, source="fixture", report=report, **proof)
                    proof["signature"] = base64.urlsafe_b64encode(p.key.sign(msg)).decode().rstrip("=")
                    start = perf_counter()
                    assert p.ok("a", f"/{w}/report", report | {"source_proof": proof})["recorded"]
                    latencies.append(1000 * (perf_counter() - start))
                return latencies
            start = perf_counter()
            with ThreadPoolExecutor(len(watches)) as pool:
                times = sorted(t for group in pool.map(drive, watches) for t in group)
            elapsed = perf_counter() - start
            start = perf_counter()
            p.stop()
            p.start()
            for w in watches:
                view = p.ok("admin", "/" + w)
                assert (view["watch"]["cursor"], len(view["checks"])) == (16, 16)
            recovery = perf_counter() - start
            return dict(python=platform.python_version(), sqlite=sqlite3.sqlite_version,
                        architecture=platform.machine(), concurrency=len(watches), completed=len(times),
                        seconds=round(elapsed,4), reports_per_second=round(len(times)/elapsed,1),
                        p50_ms=round(statistics.median(times),2), p95_ms=round(times[math.ceil(.95*len(times))-1],2),
                        max_ms=round(max(times),2), kill_restart_and_read_all_ms=round(recovery*1000,2))
        finally:
            p.stop()


if __name__ == "__main__":
    print(json.dumps(measure(), sort_keys=True))
