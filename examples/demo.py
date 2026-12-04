"""Generate a snapshot using two local reference clients and a synthetic input."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from watch_handoff import ProtocolError, Store

now = 1_000


def clock():
    return now


def main():
    global now
    with TemporaryDirectory() as d:
        db = Path(d) / "demo.sqlite"
        a, b = Store(db, clock=clock), Store(db, clock=clock)
        try:
            a.create("shift-watch", source="fixture.shift", mode="poll", initial_cursor=4,
                     deadline_ms=10_000, max_lag_ms=500, allowed_action="prepare_draft")
            old = a.claim("shift-watch", "assistant-a", 3_000)
            a.report(old, report_id="check-1", outcome="blocked", cursor_from=4,
                     cursor_to=4, reason_code="source_offline")
            now += 100
            new = b.transfer(old, "assistant-b", 3_000)
            b.report(new, report_id="check-2", outcome="match", cursor_from=4,
                     cursor_to=5, observed_through_ms=now, match_ids=["cancel-42"])
            b.report(new, report_id="check-3", outcome="match", cursor_from=5,
                     cursor_to=6, observed_through_ms=now, match_ids=["cancel-42"])
            assert len(b.snapshot("shift-watch")["intents"]) == 1
            b.cancel("shift-watch")
            try:
                a.report(old, report_id="late", outcome="checked_no_match",
                         cursor_from=6, cursor_to=6, observed_through_ms=now)
            except ProtocolError as e:
                assert str(e) == "cancelled"
            else:
                raise AssertionError("late report was incorrectly accepted")
            print(json.dumps(b.snapshot("shift-watch"), indent=2))
        finally:
            a.close()
            b.close()


if __name__ == "__main__":
    main()
