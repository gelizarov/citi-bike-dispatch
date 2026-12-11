import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

from citibike.dispatch import Call, decision_at, queue_calls
from citibike.tune_dispatch import best_policies, confirmed, evaluation_data, rank_policy


TZ = ZoneInfo("America/New_York")
DAY = "2026-10-19"
START = int(datetime(2026, 10, 19, tzinfo=TZ).timestamp())


def candidate(station, bikes, *, hit=False, event_ts=None, drop=0):
    return {"id": station, "bikes": bikes, "drop": drop, "hit": hit, "event_ts": event_ts}


def frame(offset, *candidates):
    return {"ts": START + offset, "day": DAY, "candidates": list(candidates)}


class TuneDispatchTests(unittest.TestCase):
    def test_confirmed_uses_last_positive_observation_not_first_zero(self):
        decision = decision_at(frame(0), TZ)
        zero = START + 1_200
        call = Call(decision, candidate("station", 1, hit=True, event_ts=zero), 1)
        events = {("station", zero): {"previous_ts": START + 599}}
        self.assertEqual(call.outcome(600), "timely")
        self.assertFalse(confirmed(call.candidate, START, events))
        events[("station", zero)]["previous_ts"] += 1
        self.assertTrue(confirmed(call.candidate, START, events))

    def test_limit_protects_workload_even_when_best_coverage_needs_more(self):
        zero = START + 8_400
        frames = [frame(1, candidate("a", 1)), frame(3_600, candidate("b", 1)),
                  frame(7_200, candidate("c", 2, hit=True, event_ts=zero))]
        episodes = [{"id": "c", "ts": zero, "day": DAY, "isolated": False, "previous_ts": START + 8_100}]
        counters = evaluation_data(frames, episodes, TZ, 30)
        self.assertEqual(counters[-1], 1)
        policies = best_policies(frames, episodes, TZ, 30, (0.05, {}))
        self.assertEqual(policies[0]["policy"], {"rule": "none", "threshold": None})
        self.assertEqual(policies[0]["calibration"]["issued"], 0)
        self.assertEqual(policies[1]["calibration"]["false"], 2)
        self.assertEqual(policies[1]["calibration"]["confirmed_caught"], 1)

    def test_learned_ranking_and_queue_ignore_frozen_frames_future_labels(self):
        model = (0.05, {(2, True, 0): 0.3, (1, False, 0): 0.1})
        frames = [frame(20, candidate("a", 1), candidate("b", 2, drop=1))]
        with_other_future = [frame(20, candidate("a", 1, hit=True, event_ts=START + 1_200),
                                   candidate("b", 2, drop=1, hit=None))]
        for input_frames in (frames, with_other_future):
            decisions = [decision_at(row, TZ) for row in input_frames]
            ranked, _ = rank_policy(input_frames, decisions, "bucket", 30, model)
            self.assertEqual([call.candidate["id"] for call in queue_calls(ranked, 10, 0.8)], ["b"])


if __name__ == "__main__":
    unittest.main()
