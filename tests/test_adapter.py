import unittest
from examples.synthetic_source import Observation, inspect


class SyntheticAdapterTest(unittest.TestCase):
    def test_outage_reorder_replay_gap_and_recovery(self):
        self.assertEqual(inspect(None, 3, "down")["outcome"], "blocked")
        rows = ((6, "e6", True), (4, "e4", False), (6, "e6", True))
        gap = Observation(6, 100, rows)
        for attempt in range(2):
            report = inspect(gap, 3, "gap-" + str(attempt))
            self.assertEqual((report["outcome"], report["cursor_to"]), ("partial", 3))
            self.assertNotIn("observed_through_ms", report)
        recovered = inspect(Observation(6, 105, rows + ((5, "e5", True),)), 3, "recovered")
        self.assertEqual((recovered["cursor_to"], recovered["match_ids"]), (6, ["e5", "e6"]))
        self.assertEqual(inspect(Observation(6, 106, ()), 6, "quiet")["outcome"], "checked_no_match")
        conflict = inspect(Observation(6, 100, rows + ((6, "another", False),)), 3, "conflict")
        self.assertEqual(conflict["reason_code"], "inconsistent_position")
