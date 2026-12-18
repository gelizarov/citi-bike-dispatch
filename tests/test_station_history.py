import csv
from contextlib import redirect_stdout
from io import StringIO
import json
import unittest
from collections import defaultdict
from datetime import date, datetime, timedelta

from citibike.analytics import NYC, ROOT
from citibike.comparison import FIELDS
from citibike.dispatch import DEFAULT_BUDGET
from citibike.history_eval import paired_summary
from citibike.history_experiment import BLOCKS, check_export, choose, diagnostics
from citibike.station_history import (
    CONTROLS, VARIANTS, add_period, changes, estimate, features, new_area, new_station,
)
from citibike.study import AREAS


MONDAY = datetime(2026, 11, 9, 8, 15, tzinfo=NYC)


def candidate(**overrides):
    return {"id": "a", "bikes": 1, "elapsed": 300, "delta": 1,
            "drop15": 2, "drop30": None, "drop60": None, **overrides}


class StationHistoryTests(unittest.TestCase):
    def test_only_complete_known_one_bike_windows_are_counted(self):
        ts = int(MONDAY.timestamp())
        early = candidate(hit=True, event_ts=ts + 900)
        area = {
            "stations": [{"id": sid, "name": "Central"} for sid in ("a", "b", "c")],
            "episodes": [{"id": "a", "ts": ts + 900, "previous_ts": ts + 600},
                         {"id": "b", "ts": ts + 900, "previous_ts": ts + 599}],
            "frames": [
                {"ts": ts, "candidates": [
                    early, candidate(id="b", hit=True, event_ts=ts + 900, drop15=-1),
                    candidate(id="c", hit=False, drop15=None),
                ]},
                {"ts": ts + 300, "candidates": [early]},
                {"ts": ts + 1800, "candidates": []},
            ],
        }
        model = new_area()
        add_period(model, area)
        self.assertEqual(model["totals"], [3, 1, 2])
        self.assertEqual(model["clock"], {"8": [3, 1, 2]})
        self.assertEqual(model["trend"], {
            "2:5:1": [3, 1, 2], "2:15:2": [1, 1, 1], "2:15:-1": [1, 0, 1],
        })
        stations = model["stations"]
        self.assertEqual(stations["a"]["local"], {"2": [1, 1, 1]})
        self.assertEqual(stations["b"]["totals"], [1, 0, 1])
        self.assertEqual([stations[k]["loss15"] for k in "abc"], [[1, 2], [1, 0], [0, 0]])
        area["frames"][0]["candidates"] = [
            candidate(hit=None), candidate(id="b", hit=False, bikes=2), candidate(id="c", hit=False),
        ]
        add_period(model, area)
        self.assertEqual(model["totals"], [4, 1, 2])
        self.assertEqual(stations["c"]["totals"], [2, 0, 0])

    def test_local_weekend_and_change_buckets(self):
        friday = datetime(2026, 11, 13, 23, tzinfo=NYC)
        self.assertEqual(features(friday, (-1, 0, None, 7)),
                         ("119", "5", ["5:5:-1", "5:15:0", "5:60:3"]))
        self.assertEqual(features(friday + timedelta(hours=1), (None,) * 4), ("120", "6", []))
        for elapsed in (None, 119, 120, 480, 481):
            expected = 1 if elapsed in (120, 480) else None
            self.assertEqual(changes(candidate(elapsed=elapsed)), (expected, 2, None, None))

    def setUp(self):
        model = self.model = new_area()
        model["totals"] = [1000, 100, 500]
        model["clock"]["8"] = [100, 30, 50]
        model["stations"]["a"] = dict(new_station("Central"), totals=[60, 26, 30],
                                     local={"2": [16, 8, 12]})
        model["trend"]["2:5:1"] = [40, 18, 30]

    def test_smoothing_uses_early_counts_and_ignores_outcomes_at_scoring(self):
        # Area .10, station .30, hour .20, station window .35.
        # The missing 15-minute trend falls back to .20, the 5-minute trend gives .30.
        expected = {"station": .30, "calendar": .35, "full": (.70 + .25) / 3,
                    "no_station": (.40 + .25) / 3}
        for mode, score in expected.items():
            for row in (candidate(), candidate(hit=True, event_ts=1), candidate(hit=False)):
                self.assertAlmostEqual(estimate(self.model, row, MONDAY, mode), score)

    def test_missing_station_or_time_history(self):
        self.model["stations"]["empty"] = new_station("Empty")
        for sid in ("empty", "unknown"):
            row = candidate(id=sid, elapsed=None, drop15=None)
            self.assertAlmostEqual(estimate(self.model, row, MONDAY, "station"), .10)
            self.assertAlmostEqual(estimate(self.model, row, MONDAY), .20)
            self.assertAlmostEqual(estimate(self.model, row, MONDAY.replace(hour=13)), .10)
        self.assertAlmostEqual(estimate(self.model, candidate(), MONDAY.replace(hour=13), "calendar"), .20)

    def test_invalid_inputs(self):
        with self.assertRaises(ValueError):
            estimate(new_area(), candidate(), MONDAY)
        with self.assertRaises(ValueError):
            estimate(self.model, candidate(), MONDAY, "unknown")
        for bikes in (0, 2):
            with self.assertRaises(ValueError):
                estimate(self.model, candidate(bikes=bikes), MONDAY)

    def test_selection_prioritises_early_then_fewer_no_zero_then_simplicity(self):
        def result(early, no_zero):
            return [dict(issued=early + no_zero, early=early, no_zero=no_zero,
                         short_or_uncertain=0, unknown=0)]

        results = {"stock": result(8, 0), "no_station": result(7, 0),
                   "station": result(4, 0), "calendar": result(5, 3), "full": result(5, 2)}
        self.assertEqual(choose(results), "full")
        results["calendar"] = result(5, 2)
        self.assertEqual(choose(results), "calendar")
        results["station"] = result(5, 2)
        self.assertEqual(choose(results), "station")


class StationReportTests(unittest.TestCase):
    def test_diagnostics_count_each_reachable_episode_once_before_the_quota(self):
        area = {
            "id": "test", "stations": [{"id": sid} for sid in ("a", "b", "c")],
            "episodes": [{"id": "a", "ts": 1800, "previous_ts": 1000}],
            "frames": [{"ts": t, "candidates": [
                candidate(hit=True, event_ts=1800), candidate(id="b", hit=False, event_ts=None),
            ]} for t in (0, 300, 900)],
        }
        model = new_area()
        model["stations"]["a"] = new_station("A")
        model["stations"]["a"]["totals"] = [5, 1, 2]
        model["stations"]["b"] = new_station("B")
        facts = diagnostics(area, model, {"stock": [], "calendar": []}, "calendar")
        self.assertEqual(facts["eligibleEpisodes"], 1)
        self.assertEqual(facts["oneBikeStations"], 2)
        self.assertEqual(facts["oneBikeWithoutHistory"], 1)
        self.assertEqual(facts["newStationIDs"], ["c"])

    def test_embedded_model_matches_the_original_fit_and_published_results(self):
        with redirect_stdout(StringIO()) as console:
            check_export()
        data = (ROOT / "dashboard" / "history-data.js").read_text(encoding="utf-8")
        payload = json.loads(data.removeprefix("window.CITI_STATIONS = ").strip().removesuffix(";"))
        self.assertIn(payload["summary"]["freezeSHA256"], console.getvalue())
        self.assertEqual(payload["summary"], json.loads((ROOT / "reports" / "station_results.json").read_text(encoding="utf-8")))
        self.assertEqual(sum(m["totals"][0] for m in payload["models"].values()), 185299)
        for model in payload["models"].values():
            for groups in [model["clock"].values(), (s["totals"] for s in model["stations"].values())]:
                self.assertEqual([sum(vals) for vals in zip(*groups)], model["totals"])
        self.assertEqual(sum(a["eligibleEpisodes"] for a in payload["summary"]["areas"].values()), 2043)

    def test_regional_results_reconcile_with_full_replay(self):
        summary = json.loads((ROOT / "reports" / "station_results.json").read_text(encoding="utf-8"))
        expected = {"manhattan": (23, 26, [-8, 13], 0, 135, 2), "queens": (14, 34, [7, 32], 10, 0, 20)}
        for area_id, (base, ranked, interval, reverse, singles, mid) in expected.items():
            facts = summary["areas"][area_id]
            choices = facts["choices"]
            self.assertEqual(choices["baseline"], {"single": singles, "median": mid})
            self.assertEqual(choices["earlyBoth"] + choices["earlyRankedOnly"], ranked)
            self.assertEqual(choices["earlyBoth"] + choices["earlyBaselineOnly"], base)
            self.assertEqual(choices["sameTime"], facts["results"]["stock"]["issued"])
            self.assertEqual(facts["comparison"]["interval_early"], interval)
            self.assertEqual(facts["reverse"]["comparison"]["delta_early"], reverse)
            self.assertEqual(sum(facts["dayDifferences"].values()), ranked - base)
            self.assertEqual(sum(h["calendar"] for h in facts["shifts"].values()), ranked)

    def test_report_reproduces_from_shift_rows(self):
        reports = ROOT / "reports"
        summary = json.loads((reports / "station_results.json").read_text(encoding="utf-8"))
        stages = {"validation": defaultdict(list), "test": defaultdict(list)}
        with (reports / "station_shifts.csv").open(encoding="utf-8", newline="") as stream:
            for row in csv.DictReader(stream):
                for field in ("hour", *FIELDS):
                    row[field] = int(row[field])
                self.assertEqual(row["issued"], sum(row[k] for k in FIELDS[1:]))
                self.assertLessEqual(row["issued"], DEFAULT_BUDGET)
                self.assertTrue(all(row[k] >= 0 for k in FIELDS))
                stage, rule = row.pop("stage"), row.pop("rule")
                stages[stage][rule].append(row)

        validation, test = stages["validation"], stages["test"]
        selected = choose(validation)
        self.assertEqual(summary["selected"], selected)
        self.assertEqual(set(validation), {*CONTROLS, *VARIANTS})
        self.assertEqual(set(test), {*validation, "stock_reverse", selected + "_reverse"})
        for results, key, (_, start, days) in (
            (validation, "validation", BLOCKS[2]), (test, "totals", BLOCKS[3]),
        ):
            dates = [(date.fromisoformat(start) + timedelta(days=i)).isoformat() for i in range(days)]
            expected = [(day, area, hour) for day in dates for area, _, _ in AREAS for hour in (0, 8, 16)]
            self.assertEqual(set(summary[key]), set(results))
            for rule, rows in results.items():
                with self.subTest(stage=key, rule=rule):
                    self.assertCountEqual([(r["date"], r["area"], r["hour"]) for r in rows], expected)
                    totals = {field: sum(row[field] for row in rows) for field in FIELDS}
                    self.assertEqual(summary[key][rule], totals)
        days = [r["date"] for r in test["stock"]]
        self.assertEqual((summary["first"], summary["last"]), (min(days), max(days)))
        self.assertEqual(summary["differences"], {
            rule: paired_summary(test["stock"], rows) for rule, rows in test.items() if rule != "stock"
        })
        self.assertEqual(summary["reverse"], paired_summary(test["stock_reverse"], test[selected + "_reverse"]))
        self.assertEqual(summary["versusNoStation"], paired_summary(test["no_station"], test[selected]))


if __name__ == "__main__":
    unittest.main()
