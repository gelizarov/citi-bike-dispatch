import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

from citibike.dispatch import (
    Call, Decision, decision_at, first_timely_calls, fit_cutoff, queue_calls,
    rank_frames, run_dispatch, score, summarize,
)


WORKDAY = "2024-03-19"
START = 1_710_818_000


def snapshot(minute, **kwargs):
    return Decision(START + minute * 60, WORKDAY, 0, minute * 60, 8 * 3600, **kwargs)


def station(station_id, *, bikes=1, drop=0, alternatives=0, hit=False, event_ts=None):
    return {
        "id": station_id,
        "bikes": bikes,
        "drop": drop,
        "alternatives": alternatives,
        "unknown_neighbors": 0,
        "hit": hit,
        "event_ts": event_ts,
    }


class DispatchTests(unittest.TestCase):
    def test_quota_is_released_gradually_and_never_exceeded(self):
        timeline = [(snapshot(minute), [(1.0, station(str(minute)))]) for minute in range(0, 480, 15)]
        calls = queue_calls(timeline, 5, 1)
        self.assertEqual([call.decision.elapsed // 60 for call in calls], [0, 105, 195, 300, 390])

    def test_cooldown_survives_shift_boundary_and_another_station_can_be_called(self):
        a, b = station("a"), station("b")
        frames = [
            (snapshot(475), [(1.0, a)]),
            (Decision(START + 480 * 60, WORKDAY, 8, 0, 8 * 3600), [(1.0, a), (1.0, b)]),
        ]
        self.assertEqual([call.candidate["id"] for call in queue_calls(frames, 5, 1)], ["a", "b"])

    def test_replay_does_not_consult_future_outcomes(self):
        now = snapshot(0)
        truth = station("a", alternatives=2, hit=True, event_ts=START + 15 * 60)
        modified = {**truth, "hit": None, "event_ts": None}
        b = station("b", bikes=2, alternatives=2)
        for rule in ("stock", "trend", "neighbors"):
            with self.subTest(rule=rule):
                ranked1 = rank_frames([{"candidates": [truth, b]}], [now], rule, 30)
                ranked2 = rank_frames([{"candidates": [modified, b]}], [now], rule, 30)
                selected1 = queue_calls(ranked1, 5, 4)[0]
                selected2 = queue_calls(ranked2, 5, 4)[0]
                self.assertEqual(selected1.candidate["id"], selected2.candidate["id"])
                self.assertNotEqual(selected1.outcome(600), selected2.outcome(600))

    def test_neighbors_have_no_hard_plateau_and_unknown_does_not_change_score(self):
        a = station("a", alternatives=3)
        b = station("b", alternatives=4)
        self.assertLess(score("neighbors", a, 30), score("neighbors", b, 30))
        self.assertEqual(score("neighbors", a, 30), score("neighbors", {**a, "unknown_neighbors": 15}, 30))

    def test_fitting_abstention_and_tie_breaks(self):
        event = station("a", hit=True, event_ts=START + 600)
        detail = fit_cutoff([(snapshot(0), [(1.0, event)])], 5)
        self.assertEqual(detail, {"threshold": 1.0, "utility": 9, "issued": 1, "timely_caught": 1})
        self.assertIsNone(fit_cutoff([(snapshot(0), [(1.0, station("b"))])], 5)["threshold"])

    def test_metrics_keep_late_false_and_unknown_separate_and_check_interval_lead(self):
        decisions = [snapshot(i * 15) for i in range(4)]
        event_ts = decisions[0].timestamp + 600
        candidates = [
            station("a", hit=True, event_ts=event_ts),
            station("b", hit=True, event_ts=decisions[1].timestamp + 599),
            station("c"),
            station("d", hit=None),
        ]
        calls = [Call(d, c, 1.0) for d, c in zip(decisions, candidates)]
        events = {("a", event_ts): {"isolated": True, "previous_ts": decisions[0].timestamp + 300}}
        result = summarize(calls, first_timely_calls(calls), events, 1, {decisions[0].shift}, 5, 1)
        self.assertEqual((result["timely_caught"], result["late"], result["false"], result["unknown"]), (1, 1, 1, 1))
        self.assertAlmostEqual(result["precision"], 1 / 3)
        self.assertEqual(result["confirmed_caught"], 0)

    def test_external_labels_cannot_change_calibration_or_requested_dispatches(self):
        def period(dev_days, test_days, *, hit=True):
            frames, episodes = [], []
            for days, split in [(dev_days, "dev"), (test_days, "test")]:
                for day in days:
                    ts = int(datetime.fromisoformat(f"{day}T08:00:00+00:00").timestamp())
                    event_ts = ts + 15 * 60 if hit else None
                    candidate = station("a", hit=hit, event_ts=event_ts)
                    frames.append({"ts": ts, "day": day, "split": split, "availability": [["a", 1]], "candidates": [candidate]})
                    if hit:
                        episodes.append({"id": "a", "ts": event_ts, "day": day, "split": split,
                                         "isolated": False, "previous_ts": ts})
            meta = {"timezone": "UTC", "horizon_min": 30, "radius_m": 500,
                    "development_days": dev_days, "holdout_days": test_days}
            area = {"id": "manhattan", "name": "Manhattan", "bbox": [0, 0, 1, 1], "quality": {},
                    "stations": [], "frames": frames, "episodes": episodes}
            return meta, [area]

        original = period(["2024-03-13"], ["2024-03-22"])
        positive = period([], ["2026-10-12"])
        negative = period([], ["2026-10-12"], hit=False)
        baseline, _ = run_dispatch(*original)
        with_positive, dashboard = run_dispatch(*original, external=positive)
        with_negative, _ = run_dispatch(*original, external=negative)

        self.assertEqual(baseline["meta"]["calibration"], with_positive["meta"]["calibration"])
        self.assertEqual(with_positive["meta"]["calibration"], with_negative["meta"]["calibration"])
        self.assertEqual(baseline["areas"], with_negative["areas"])
        ext_p, ext_n = with_positive["external_validation"], with_negative["external_validation"]
        self.assertEqual(ext_p["meta"]["calibration"], ext_n["meta"]["calibration"])
        self.assertEqual(ext_p["meta"]["calibration_development_days"], ["2024-03-13"])
        self.assertNotIn("frames", dashboard["external_validation"]["areas"][0])
        self.assertNotIn("stations", dashboard["external_validation"]["areas"][0])
        stock_p = ext_p["areas"][0]["metrics"]["10"]["stock"]
        stock_n = ext_n["areas"][0]["metrics"]["10"]["stock"]
        self.assertEqual((stock_p["issued"], stock_n["issued"]), (1, 1))
        self.assertEqual((stock_p["timely_caught"], stock_n["timely_caught"]), (1, 0))

    def test_local_shift_uses_elapsed_instant_on_dst_transition(self):
        tz = ZoneInfo("America/New_York")
        midnight = datetime(2024, 3, 10, 0, tzinfo=tz)
        now = datetime(2024, 3, 10, 3, tzinfo=tz)
        decision = decision_at({"day": "2024-03-10", "ts": int(now.timestamp())}, tz)
        self.assertEqual(decision.shift_hour, midnight.hour)
        self.assertEqual(decision.elapsed, 2 * 3600)
        self.assertEqual(decision.duration, 7 * 3600)


if __name__ == "__main__":
    unittest.main()
