import unittest
from datetime import datetime

from citibike.analytics import NYC
from citibike.history_eval import compare_choices, paired_summary, replay


DAY = "2026-11-11"


def frame(time, *candidates):
    ts = int(datetime.fromisoformat(f"{DAY}T{time}").replace(tzinfo=NYC).timestamp())
    return {"ts": ts, "day": DAY, "candidates": list(candidates)}


def station(station_id, bikes=1, score=0, hit=False):
    return {"id": station_id, "bikes": bikes, "score": score, "hit": hit, "event_ts": None}


def sample(*frames):
    return {"id": "test", "frames": [frame("00:00"), *frames, frame("16:00")], "episodes": []}


def row(day, area, hour, early=0, no_zero=0):
    return {"date": day, "area": area, "hour": hour, "issued": early + no_zero,
            "early": early, "no_zero": no_zero, "short_or_uncertain": 0, "unknown": 0}


class HistoryReplayTests(unittest.TestCase):
    def test_one_bike_baseline_and_score_ties(self):
        area = sample(frame("08:00", station("z", 1, 0), station("a", 1, 1, None),
                            station("b", 2, 1), station("c", 3, 5), station("d", 0, 7)))
        times = []

        def score(features, local_time):
            self.assertNotIn("hit", features)
            self.assertNotIn("event_ts", features)
            times.append(local_time)
            return features["score"]

        for reverse in [False, True]:
            # a and b have equal scores, so a wins on stock even with descending IDs.
            rows = replay(area, score, max_bikes=2, reverse=reverse)
            self.assertEqual(rows[1]["unknown"], 1)
            self.assertEqual([r["issued"] for r in rows], [0, 1, 0])
        self.assertEqual(times, [datetime(2026, 11, 11, 8, tzinfo=NYC)] * 6)
        self.assertEqual(replay(area, None, max_bikes=3)[1]["unknown"], 1)
        self.assertEqual(replay(area, None, reverse=True)[1]["no_zero"], 1)
        self.assertEqual(replay(area, score, max_bikes=3)[1]["no_zero"], 1)
        only_two = sample(frame("08:00", station("b", 2)))
        self.assertEqual(replay(only_two, None, max_bikes=3)[1]["issued"], 0)

    def test_last_positive_status_and_unknown_outcomes(self):
        area = sample(frame("08:00", station("a", hit=True)), frame("09:00", station("b", hit=True)),
                      frame("10:00", station("c")), frame("11:00", station("d", hit=None)))
        for f, lead in zip(area["frames"][1:3], (600, 599), strict=True):
            candidate = f["candidates"][0]
            candidate["event_ts"] = f["ts"] + 1200
            area["episodes"].append({"id": candidate["id"], "ts": candidate["event_ts"],
                                     "previous_ts": f["ts"] + lead})
        self.assertEqual(replay(area, None)[1], {
            "date": DAY, "area": "test", "hour": 8, "issued": 4,
            "early": 1, "no_zero": 1, "short_or_uncertain": 1, "unknown": 1,
        })

    def test_queue_keeps_cooldown_across_shifts_and_carries_unused_slots(self):
        area = sample(frame("07:55", station("a")), frame("08:00", station("a")),
                      frame("08:24", station("a")), frame("08:25", station("a", hit=None)),
                      frame("08:30", station("b")))
        rows = replay(area, None)
        self.assertEqual(rows[0]["no_zero"], 1)
        self.assertEqual(rows[1]["unknown"], 1)
        self.assertEqual(rows[1]["issued"], 1)
        self.assertEqual(rows[2]["issued"], 0)

    def test_choice_diagnostics_apply_cooldown_and_match_events_across_different_signal_times(self):
        # The 08:00 and 08:48 quota slots are both still available at 08:55.
        area = sample(frame("08:55", station("a"), station("b", score=1)),
                      frame("09:00", station("a"), station("b", score=1)),
                      frame("09:40", station("c"), station("d", score=1)),
                      frame("10:25", station("e"), station("x", bikes=2)))
        onset = frame("09:20")["ts"]
        area["episodes"] = [{"id": "a", "ts": onset, "previous_ts": onset - 300}]
        for f in area["frames"][1:3]:
            f["candidates"][0].update(hit=True, event_ts=onset)

        facts = compare_choices(area, lambda c, when: c["score"])
        self.assertEqual(facts["baseline"], {"single": 2, "median": 1.5})
        self.assertEqual(facts["ranked"], facts["baseline"])
        self.assertEqual((facts["sameTime"], facts["sameStationAtSameTime"]), (4, 1))
        self.assertEqual((facts["earlyBoth"], facts["earlyBaselineOnly"], facts["earlyRankedOnly"]),
                         (1, 0, 0))

    def test_rejects_bad_scores_missing_and_duplicate_frames(self):
        area = sample(frame("08:00", station("a")))
        with self.assertRaises(ValueError):
            replay(area, lambda *_: float("nan"))
        with self.assertRaises(ValueError):
            replay(sample(), None)
        with self.assertRaises(ValueError):
            replay(sample(frame("08:00"), frame("08:00")), None)


class PairedSummaryTests(unittest.TestCase):
    def setUp(self):
        self.rows = [row(day, area, hour) for day in (DAY, "2026-11-12")
                     for area in ("west", "east") for hour in (0, 8, 16)]

    def test_resamples_both_areas_together_keeps_zero_days_and_unequal_volumes(self):
        before, after = self.rows.copy(), self.rows.copy()
        before[0] = row(DAY, "west", 0, no_zero=3)
        before[4] = row(DAY, "east", 8, early=1)
        after[0] = row(DAY, "west", 0, early=3)
        self.assertEqual(paired_summary(before, after[::-1]), {
            "days": 2, "matching_shifts": 11, "total_shifts": 12,
            "delta_early": 2, "interval_early": [0, 4],
            "delta_no_zero": -3, "interval_no_zero": [-6, 0],
        })

    def test_rejects_missing_duplicate_or_misaligned_shift_keys_and_bad_counts(self):
        for other in (self.rows[:-1], self.rows + self.rows[:1],
                      [{**self.rows[0], "date": "2026-11-13"}, *self.rows[1:]],
                      [{**self.rows[0], "issued": 1}, *self.rows[1:]]):
            with self.assertRaises(ValueError):
                paired_summary(self.rows, other)
        with self.assertRaises(ValueError):
            paired_summary(self.rows[:-1], self.rows[:-1])


if __name__ == "__main__":
    unittest.main()
