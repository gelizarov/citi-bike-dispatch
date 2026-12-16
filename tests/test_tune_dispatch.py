import json
import unittest
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from citibike.dispatch import Call, decision_at, queue_calls
from citibike.tune_dispatch import (
    OCTOBER_START, best_policies, confirmed, evaluation_data, expected_days, fit_bucket,
    fit_october, fit_risk, model_from_risk, rank_policy, run_november,
)
from citibike.tuning_report import dashboard_risk, dashboard_text


TZ = ZoneInfo("America/New_York")
DAY = "2026-10-19"
START = int(datetime(2026, 10, 19, tzinfo=TZ).timestamp())


def candidate(station, bikes, *, hit=False, event_ts=None, drop=0):
    return {"id": station, "bikes": bikes, "drop": drop, "hit": hit, "event_ts": event_ts}


def frame(offset, *candidates):
    return {"ts": START + offset, "day": DAY, "candidates": list(candidates)}


class TuneDispatchTests(unittest.TestCase):
    def test_risk_counts_only_checkable_observations_and_reproduces_fit(self):
        zero = START + 1_200
        frames = [
            frame(0, candidate("a", 9), candidate("b", 4), candidate("c", 1, hit=None),
                  candidate("d", 1, drop=1, hit=True, event_ts=zero),
                  candidate("e", 1, drop=2, hit=True, event_ts=zero)),
            frame(8 * 3_600, candidate("f", 1, drop=1)),
        ]
        events = {("d", zero): {"previous_ts": START + 600}, ("e", zero): {"previous_ts": START + 599}}
        risk = fit_risk(frames, events, TZ)
        self.assertEqual(risk, {"prior": 0.2, "weight": 120, "groups": [
            {"bikes": 1, "falling": True, "hour": 0, "n": 2, "k": 1},
            {"bikes": 1, "falling": True, "hour": 8, "n": 1, "k": 0},
            {"bikes": 4, "falling": False, "hour": 0, "n": 2, "k": 0},
        ]})
        model = fit_bucket(frames, events, TZ)
        self.assertEqual(model, model_from_risk(json.loads(json.dumps(risk))))
        self.assertAlmostEqual(model[1][(1, True, 0)], (1 + 120 * 0.2) / (2 + 120))

    def test_november_uses_and_exports_the_frozen_october_counts(self):
        october = {"timezone": TZ.key, "horizon_min": 30, "holdout_days": expected_days(OCTOBER_START)}
        area = {"id": "test", "name": "Test", "bbox": [], "frames": [], "episodes": []}
        for day in ("2026-10-12", DAY):
            ts = int(datetime.fromisoformat(day).replace(tzinfo=TZ).timestamp())
            area["frames"].append({"day": day, "ts": ts, "candidates": [
                candidate("b", 1), candidate("a", 2, drop=0.1, hit=True, event_ts=ts + 1200),
            ]})
            area["episodes"].append({"day": day, "id": "a", "ts": ts + 1200,
                                     "previous_ts": ts + 600, "isolated": False})
        # A late observation on the final fit day would use outcomes from the next period.
        area["frames"].insert(1, {"day": "2026-10-18", "ts": START - 600, "candidates": [candidate("b", 1)]})
        frozen, _, _ = fit_october(october, [area])
        self.assertEqual(frozen["test"]["risk"]["prior"], 0.5)
        day = datetime(2026, 11, 9, tzinfo=TZ)
        november = {**october, "holdout_days": ["2026-11-09"]}
        area["episodes"] = []
        area["frames"] = [
            {"day": "2026-11-09", "ts": int((day + timedelta(hours=h)).timestamp()),
             "candidates": [candidate("a", 2, drop=0.1)]} for h in (0, 8, 16)
        ]
        frozen["test"]["scenarios"][1]["policy"] = {"rule": "none", "threshold": None}
        frozen["test"]["scenarios"][2]["policy"] = {"rule": "stock", "threshold": 1}
        results = run_november(november, [area], frozen)
        script = dashboard_text({"areas": results})
        exported = json.loads(script.removeprefix("window.CITI_BIKE_NOVEMBER = ").removesuffix(";\n"))["areas"][0]
        self.assertEqual(exported["risk"], frozen["test"]["risk"])
        self.assertEqual(exported["scenarios"][0]["rule"], "bucket")
        self.assertEqual(exported["scenarios"][0]["cutoff"], 1 - (1 - 61 / 121))
        self.assertEqual(exported["scenarios"][0]["metrics"]["issued"], 1)
        self.assertIsNone(exported["scenarios"][1]["cutoff"])
        self.assertIsNone(exported["scenarios"][2]["cutoff"])

    def test_dashboard_rejects_missing_or_inconsistent_risk_data(self):
        group = {"bikes": 1, "falling": True, "hour": 8, "n": 10, "k": 1}
        risk = {"prior": 0.1, "weight": 120, "groups": [group]}
        with self.assertRaises(ValueError):
            dashboard_risk({})
        for invalid in ({"prior": 0.2}, {"weight": 0}, {"groups": [group, group]},
                        {"groups": [{**group, "k": 11}]}, {"groups": [{**group, "falling": 1}]}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                dashboard_risk({"risk": {**risk, **invalid}, "scenarios": []})
        for cutoff in (None, float("nan"), 0.4):
            with self.subTest(cutoff=cutoff), self.assertRaises(ValueError):
                dashboard_risk({"risk": risk, "scenarios": [{"policy": {"rule": "bucket", "threshold": cutoff}}]})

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
