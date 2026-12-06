import unittest

from examples.overnight import handoff


class OvernightHandoffTest(unittest.TestCase):
    def test_recipient_reads_a_different_live_checkpoint(self):
        # A worker hard-coded to the README's cursor would replay confirmed rows.
        handoff(covered_count=5)
