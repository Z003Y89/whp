"""Run a synthetic overnight handoff. Invoke from the checkout root."""
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from urllib.error import HTTPError
from urllib.request import urlopen

from conformance.pilot import Pilot
from examples.overnight_source import timetable
from examples.synthetic_source import inspect


def observe(feed, cursor):
    try:
        with urlopen(f"{feed}?after={cursor}", timeout=5) as response:
            return json.load(response)
    except HTTPError as error:
        error.close()
        if error.code != 503:
            raise
        return inspect(None, cursor, "offline")


def handoff(covered_count=2):
    with TemporaryDirectory() as directory:
        client = Pilot(directory, "overnight")
        client.start()
        try:
            client.create()
            lease = client.ok("a", "/watch/claim", {"lease_ms": 60000})
            with timetable(client, covered_count) as (feed, reads):
                for outcome in ("checked_no_match", "blocked", "partial"):
                    before = client.ok("a", "/watch")
                    packet = observe(feed, before["watch"]["cursor"])
                    assert packet["outcome"] == outcome
                    result = client.ok("a", "/watch/report", packet | {"epoch": lease["epoch"]})
                    assert result == {"recorded": True}
                    after = client.ok("a", "/watch")
                    assert after["watch"]["cursor"] == covered_count
                    if outcome == "checked_no_match":
                        assert after["watch"]["coverage_ms"] == packet["observed_through_ms"]
                    else:
                        assert after["coverage_health"] == outcome
                        assert after["watch"]["coverage_ms"] == before["watch"]["coverage_ms"]
                    print(f"Python: {outcome}, confirmed cursor {covered_count}", flush=True)

                offer = {"offer_id": "morning", "recipient": "b", "epoch": lease["epoch"], "ttl_ms": 60000}
                client.ok("a", "/watch/offer", offer)
                # Out-of-band enrollment includes no checkpoint, prior lease, private signing key or SQLite path.
                config = {
                    "port": client.port, "secret": client.secret("b"), "offer_id": offer["offer_id"],
                    "feed": feed, "audience": client.audience,
                    "public_hex": client.key.public_key().public_bytes_raw().hex(),
                }
                subprocess.run(["node", str(Path(__file__).with_name("overnight-worker.mjs"))],
                               input=json.dumps(config), text=True, timeout=15, check=True)
                assert reads == [(0, list(range(1, covered_count + 1))), (covered_count, []),
                                 (covered_count, [covered_count + 2]),
                                 (covered_count, [covered_count + 1, covered_count + 2])]

            status, error = client.call("a", "/watch/renew", {"epoch": lease["epoch"], "lease_ms": 60000})
            assert (status, error) == (409, {"error": "stale_lease"})
            final = client.ok("admin", "/watch")
            assert final["holder"] == "b" and final["watch"]["epoch"] > lease["epoch"]
            assert final["watch"]["cursor"] == covered_count + 2
            assert [item["outcome"] for item in final["checks"]] == ["checked_no_match", "blocked", "partial", "match"]
            assert [item["event_id"] for item in final["intents"]] == ["train-cancelled"]
            print("Python: former lease rejected with HTTP 409 stale_lease. One local draft recorded.")
        finally:
            client.stop()


if __name__ == "__main__":
    handoff()
