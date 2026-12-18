import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import date
from pathlib import Path

from citibike.analytics import local_midnight
from citibike.history_data import _add_changes, load_history
from citibike.ingest import SCHEMA
from citibike.study import load_external_study


FEATURES = ("delta", "elapsed", "drop15", "drop30", "drop60")


def sample(rows):
    readings = []
    for ts, stock in rows:
        candidates = [{"id": station, "bikes": n} for station, n in stock.items() if n]
        readings.append((ts, stock, candidates))
    _add_changes(readings)
    return [candidates for _, _, candidates in readings]


class StationHistoryTests(unittest.TestCase):
    def test_signed_changes_use_observed_times_and_zero_stock(self):
        readings = [(5 * i * 60, {"a": 5}) for i in range(13)]
        readings[0] = (0, {"a": 9})
        readings[6] = (1792, {"a": 1})
        readings[9] = (2690, {"a": 0})
        readings[11] = (3284, {"a": 2})
        readings[12] = (3605, {"a": 3})
        final = sample(readings)[-1][0]
        self.assertEqual([final[k] for k in FEATURES], [-1, 321, -3, -2, 6])

    def test_missing_station_and_out_of_tolerance_are_unknown(self):
        final = sample([(0, {"a": 5}), (500, {"b": 7}), (900, {"a": 1})])[-1][0]
        self.assertIsNone(final["elapsed"])
        self.assertIsNone(final["delta"])
        self.assertEqual(final["drop15"], 4)
        # A quarter-hour lag supports a three-minute difference at most.
        for ts, expected in [(720, 4), (1080, 4), (719, None), (1081, None)]:
            row = sample([(0, {"a": 5}), (ts, {"a": 1})])[-1][0]
            self.assertEqual(row["drop15"], expected)

    def test_station_outage_breaks_longer_windows(self):
        after = sample([(0, {"a": 8}), (900, {"b": 1}), (1800, {"a": 2})])[-1][0]
        self.assertTrue(all(after[k] is None for k in FEATURES))
        after = sample([(0, {"a": 8}), (1500, {"a": 2})])[-1][0]
        self.assertEqual((after["delta"], after["elapsed"]), (6, 1500))

    def test_changing_future_stock_never_changes_prior_features(self):
        prefix = [(t, {"a": 2}) for t in range(0, 3601, 300)]
        self.assertEqual(sample(prefix), sample(prefix + [(3900, {"a": 0})])[:-1])

    def test_matches_external_replay_and_keeps_history_above_cap(self):
        start = local_midnight(date(2026, 10, 12))
        with tempfile.TemporaryDirectory() as workdir:
            path = Path(workdir) / "study.sqlite"
            with closing(sqlite3.connect(path)) as db, db:
                db.executescript(SCHEMA)
                db.executemany("INSERT INTO stations VALUES (?, ?, ?, ?, ?)", [
                    ("a", "Central", 40.725, -73.990, 20),
                    ("b", "East", 40.750, -73.910, 20),
                ])
                for i in range(-1, 288):
                    ts = start + i * 300
                    bikes = {-1: 0, 2: 8, 8: 0, 95: 6}.get(i, 2)
                    db.executemany("INSERT INTO snapshots VALUES (?, ?, ?, ?, ?, ?)", [
                        (ts, "a", bikes, 1, 1, ts),
                        (ts, "b", 3, 1, 1, ts - (3600 if i == 5 else 0)),
                    ])
            old_meta, old = load_external_study(path)
            meta, full = load_history(path)
            _, limited = load_history(path, max_bikes=3)
            self.assertEqual(meta, old_meta)
            for area, clipped in zip(full, limited, strict=True):
                self.assertEqual(area["episodes"], clipped["episodes"])
                for frame, subset in zip(area["frames"], clipped["frames"], strict=True):
                    keep = [c for c in frame["candidates"] if c["bikes"] <= 3]
                    self.assertEqual(subset["candidates"], keep)
                    for row in frame["candidates"]:
                        for k in FEATURES:
                            del row[k]
            self.assertEqual(full, old)
            frames = limited[0]["frames"]
            self.assertEqual(frames[0]["candidates"][0]["delta"], -2)
            self.assertEqual(frames[5]["candidates"][0]["drop15"], 6)
            self.assertEqual(frames[96]["candidates"][0]["delta"], 4)
            self.assertIsNone(limited[1]["frames"][6]["candidates"][0]["delta"])
            self.assertIsNone(limited[1]["frames"][8]["candidates"][0]["drop15"])

    def test_bad_filter_rejected(self):
        for bad in (0, -1, True, 2.5):
            with self.assertRaises(ValueError):
                load_history("unused", max_bikes=bad)


if __name__ == "__main__":
    unittest.main()
