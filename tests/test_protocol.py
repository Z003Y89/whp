from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest

from watch_handoff import ProtocolError, Store, effect_key


class ProtocolTest(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "watch.sqlite"
        self.now = 1_000
        self.a = self.open()
        self.b = self.open()
        self.a.create("watch-1", source="fixture.booking", mode="poll", initial_cursor=4,
                      deadline_ms=10_000, max_lag_ms=500, allowed_action="prepare_draft")

    def open(self):
        store = Store(self.path, clock=lambda: self.now)
        self.addCleanup(store.close)
        return store

    def report(self, owner, lease, **kw):
        base = dict(report_id="r-1", outcome="checked_no_match", cursor_from=4,
                    cursor_to=4, observed_through_ms=self.now)
        owner.report(lease, **(base | kw))

    def test_outage_and_recovery(self):
        l = self.a.claim("watch-1", "assistant-a", 5_000)
        self.assertEqual(self.b.snapshot("watch-1")["coverage_health"], "unknown")
        self.report(self.a, l, outcome="blocked", reason_code="source_offline",
                    observed_through_ms=None)
        self.assertEqual(self.b.snapshot("watch-1")["coverage_health"], "blocked")
        self.assertIsNone(self.b.snapshot("watch-1")["watch"]["coverage_ms"])
        self.report(self.a, l, report_id="r-2", cursor_to=6)
        self.assertEqual(self.b.snapshot("watch-1")["coverage_health"], "fresh")
        self.assertEqual(self.b.snapshot("watch-1")["watch"]["cursor"], 6)

    def test_handoff_fences_writer_and_retains_cursor(self):
        old = self.a.claim("watch-1", "assistant-a", 1_000)
        self.report(self.a, old, cursor_to=7)
        new = self.b.transfer(old, "assistant-b", 2_000)
        self.assertEqual(new.epoch, old.epoch + 1)
        with self.assertRaisesRegex(ProtocolError, "stale_lease"):
            self.report(self.a, old, report_id="r-2", cursor_from=7, cursor_to=8)
        self.report(self.b, new, report_id="r-2", cursor_from=7, cursor_to=8,
                    outcome="match", match_ids=["cancel-42"])
        self.assertEqual(len(self.a.snapshot("watch-1")["intents"]), 1)

    def test_replay_deduplicates_across_owners(self):
        old = self.a.claim("watch-1", "assistant-a", 1_000)
        change = dict(outcome="match", cursor_to=5, match_ids=["cancel-42"])
        self.report(self.a, old, **change)
        new = self.b.transfer(old, "assistant-b", 1_000)
        self.report(self.b, new, **change)
        self.report(self.b, new, report_id="r-2", cursor_from=5, **(change | {"cursor_to": 6}))
        self.assertEqual(len(self.b.snapshot("watch-1")["intents"]), 1)

    def test_report_id_conflict(self):
        l = self.a.claim("watch-1", "assistant-a", 1_000)
        self.report(self.a, l)
        with self.assertRaisesRegex(ProtocolError, "idempotency_conflict"):
            self.report(self.a, l, cursor_to=5)

    def test_cancel_stops_late_results_not_existing_history(self):
        l = self.a.claim("watch-1", "assistant-a", 1_000)
        self.report(self.a, l, outcome="match", cursor_to=5, match_ids=["cancel-42"])
        self.assertTrue(self.b.cancel("watch-1"))
        self.assertFalse(self.b.cancel("watch-1"))
        with self.assertRaisesRegex(ProtocolError, "cancelled"):
            self.report(self.a, l, report_id="r-2", cursor_from=5, cursor_to=6)
        s = self.b.snapshot("watch-1")
        self.assertEqual((s["state"], len(s["intents"])), ("cancelled", 1))

    def test_expiry_and_renew(self):
        old = self.a.claim("watch-1", "assistant-a", 300)
        self.now += 100
        same = self.a.renew(old, 500)
        self.assertEqual(old.epoch, same.epoch)
        self.now = same.expires_ms
        with self.assertRaisesRegex(ProtocolError, "stale_lease"):
            self.report(self.a, old)
        new = self.b.claim("watch-1", "assistant-b", 200)
        self.assertEqual(new.epoch, old.epoch + 1)
        self.now = 10_000
        with self.assertRaisesRegex(ProtocolError, "deadline_passed"):
            self.report(self.b, new)

    def test_missed_initial_and_later_checks(self):
        l = self.a.claim("watch-1", "assistant-a", 9_000)
        self.now = 1_501
        self.assertEqual(self.a.snapshot("watch-1")["coverage_health"], "overdue")
        self.report(self.a, l)
        self.assertEqual(self.a.snapshot("watch-1")["coverage_health"], "fresh")
        self.now = 2_002
        self.assertEqual(self.a.snapshot("watch-1")["coverage_health"], "overdue")

    def test_gap_cannot_silently_advance(self):
        l = self.a.claim("watch-1", "assistant-a", 1_000)
        with self.assertRaisesRegex(ProtocolError, "cursor_mismatch"):
            self.report(self.a, l, cursor_from=6, cursor_to=7)
        with self.assertRaisesRegex(ProtocolError, "unverified_coverage"):
            self.report(self.a, l, outcome="partial", reason_code="cursor_gap",
                        cursor_to=7, observed_through_ms=None)
        self.assertEqual(self.a.snapshot("watch-1")["watch"]["cursor"], 4)

    def test_future_and_regressing_watermarks(self):
        l = self.a.claim("watch-1", "assistant-a", 1_000)
        with self.assertRaisesRegex(ProtocolError, "invalid_watermark"):
            self.report(self.a, l, observed_through_ms=self.now + 1)
        self.report(self.a, l)
        with self.assertRaisesRegex(ProtocolError, "invalid_watermark"):
            self.report(self.a, l, report_id="r-2", observed_through_ms=self.now - 1)

    def test_parallel_claim_has_one_winner(self):
        barrier = Barrier(2)
        def claim(holder):
            st = Store(self.path, clock=lambda: self.now)
            try:
                barrier.wait(timeout=5)
                try:
                    return st.claim("watch-1", holder, 500).holder
                except ProtocolError as e:
                    return str(e)
            finally:
                st.close()
        with ThreadPoolExecutor(2) as pool:
            outcomes = list(pool.map(claim, ("assistant-a", "assistant-b")))
        self.assertEqual(outcomes.count("already_owned"), 1)

    def test_offers_cannot_override_new_ownership(self):
        lease = self.a.claim("watch-1", "assistant-a", 1000)
        self.a.offer(lease, offer_id="to-b", recipient="assistant-b", ttl_ms=500)
        self.a.offer(lease, offer_id="to-c", recipient="assistant-c", ttl_ms=500)
        winner = self.b.accept("watch-1", offer_id="to-b", recipient="assistant-b", lease_ms=1000)
        again = self.b.accept("watch-1", offer_id="to-b", recipient="assistant-b", lease_ms=1000)
        self.assertEqual(winner, again)
        with self.assertRaisesRegex(ProtocolError, "stale_offer"):
            self.b.accept("watch-1", offer_id="to-c", recipient="assistant-c", lease_ms=1000)

    def test_expired_offer_does_not_transfer(self):
        lease = self.a.claim("watch-1", "assistant-a", 1000)
        self.a.offer(lease, offer_id="short", recipient="assistant-b", ttl_ms=10)
        self.now += 10
        with self.assertRaisesRegex(ProtocolError, "stale_offer"):
            self.b.accept("watch-1", offer_id="short", recipient="assistant-b", lease_ms=1000)
        self.assertEqual(self.b.snapshot("watch-1")["holder"], "assistant-a")

    def test_many_replays_create_one_local_intent(self):
        lease = self.a.claim("watch-1", "assistant-a", 1000)
        for i in range(1000):
            self.report(self.a, lease, report_id=f"check-{i}", outcome="match",
                        cursor_from=i+4, cursor_to=i+5, match_ids=["same-event"])
        view = self.b.snapshot("watch-1")
        self.assertEqual(len(view["checks"]), 1000)
        self.assertEqual(len(view["intents"]), 1)
        self.assertEqual(view["watch"]["cursor"], 1004)

    def test_persistence_and_effect_key(self):
        l = self.a.claim("watch-1", "assistant-a", 1_000)
        self.report(self.a, l, outcome="match", cursor_to=5, match_ids=["cancel-42"])
        self.assertEqual(
            self.open().snapshot("watch-1")["intents"][0]["effect_key"],
            effect_key("watch-1", "fixture.booking", "cancel-42", "prepare_draft"),
        )


if __name__ == "__main__":
    unittest.main()
