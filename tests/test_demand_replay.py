import sqlite3
import unittest
from datetime import date

from citibike.analytics import local_midnight
from citibike.demand_replay import observed, replay, slots
from citibike.ingest import SCHEMA


DAY = date(2026, 12, 8)
START = local_midnight(DAY)


def profile(histogram):
    return {"slots": [[sum(histogram), 0, 0, histogram]] + [None] * 95}


class DemandReplayTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.executescript(SCHEMA)
        self.db.executemany("INSERT INTO stations VALUES (?, ?, ?, -74, 20)", [
            ("a", "Quiet", 40.71), ("b", "Busy", 40.73), ("c", "Outside", 40.7109),
            ("d", "Closed", 40.73001), ("e", "Stale", 40.73002),
        ])

    def reading(self, ts, sid, bikes, reported=None, renting=1):
        self.db.execute("INSERT INTO snapshots VALUES (?, ?, ?, ?, 1, ?)",
                        (ts, sid, bikes, renting, ts if reported is None else reported))

    def test_choice_uses_trip_history_and_alternatives_outside_the_zone(self):
        ts = START + 11
        self.reading(ts, "a", 0)
        self.reading(ts, "b", 2)
        self.reading(ts, "c", 1)
        self.reading(ts, "d", 3, renting=0)
        self.reading(ts, "e", 3, reported=ts - 601)
        self.reading(ts + 300, "b", 0, reported=ts)  # cached
        self.reading(ts + 600, "b", 1)
        self.reading(ts + 900, "b", 0)
        # A scores 100/300. B scores 4/10. At 200 metres A wins instead.
        result = replay(self.db, {"queens": {"a", "b"}},
                        {"a": profile([0, 10]), "b": profile([6, 0, 0, 4])}, DAY, DAY)
        counts = result["zones"]["queens"]
        self.assertEqual((counts["paired"], counts["changed_vs_empty"]), (1, 1))
        self.assertEqual((counts["changed_at_200m"], counts["changed_at_400m"]), (1, 0))
        self.assertEqual((counts["picked_two_plus"], counts["two_plus_followed"], counts["two_plus_zero"]),
                         (1, 1, 1))
        example = result["queens_example"]
        self.assertEqual(example["empty_first"]["nearest"], {"name": "Outside", "metres": 100, "stock": 1})
        self.assertEqual(example["demand"]["name"], "Busy")
        self.assertIn("00:15:11", example["demand"]["follow_up"]["first_zero"])
        self.assertIsNone(example["empty_first"]["follow_up"])

    def test_missing_and_zero_scores_are_not_recommendations(self):
        self.reading(START, "a", 0)
        for histogram, reason in (([0, 4], "skip_no_positive_score"), ([5], "skip_no_positive_score")):
            result = replay(self.db, {"queens": {"a"}}, {"a": profile(histogram)}, DAY, DAY)
            counts = result["zones"]["queens"]
            self.assertEqual((counts["slots"], counts["skip_midnight"], counts["skip_no_snapshot"]),
                             (48, 1, 46))
            self.assertEqual((counts[reason], counts["paired"]), (1, 0))

    def test_tied_distances_use_name_but_tied_scores_use_id(self):
        self.reading(START, "a", 0)
        self.reading(START, "b", 0)
        self.reading(START, "c", 1)
        self.db.execute("UPDATE stations SET lat = 40.72 WHERE station_id = 'c'")
        # Equidistant empty stations. Alphabetical Busy (b) versus ID a (Quiet).
        result = replay(self.db, {"queens": {"a", "b"}},
                        {"a": profile([0, 5]), "b": profile([0, 5])}, DAY, DAY)
        self.assertEqual(result["zones"]["queens"]["changed_vs_empty"], 1)

    def test_first_poll_only_and_no_carry_over_after_the_boundary(self):
        for offset in (119, 18, 1920, 84615):
            self.reading(START + offset, "a", 0)
        times = list(slots(self.db, DAY, DAY))
        self.assertEqual(times[0], (START + 18, None))
        self.assertEqual(times[1], (None, "skip_no_snapshot"))
        self.assertEqual(times[-1], (None, "skip_midnight"))
        self.reading(START + 1919, "a", 0, reported=START + 119)
        self.assertIsNone(observed(self.db, "a", START + 119))


if __name__ == "__main__":
    unittest.main()
