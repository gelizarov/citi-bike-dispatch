import json
import sqlite3
import unittest
from contextlib import closing

from citibike.dispatch_sample import AFTER_AT, DASHBOARD, SAMPLE_AT, build_sample, snapshot
from citibike.ingest import SCHEMA


class DispatchSampleTests(unittest.TestCase):
    def test_only_one_snapshot_and_current_rentable_known_stations(self):
        ts = SAMPLE_AT
        readings = [
            (ts, "empty", 0, 1, 1, ts - 2700),
            (ts, "last", 1, 1, 1, ts + 120),
            (ts, "other", 12, 1, 1, ts),
            (ts, "closed", 2, 0, 1, ts),
            (ts, "removed", 1, 1, 0, ts),
            (ts, "stale", 0, 1, 1, ts - 2701),
            (ts, "future", 0, 1, 1, ts + 121),
            (ts, "missing", 0, 1, 1, None),
            (ts, "unknown", 1, 1, 1, ts),
            (ts - 300, "before", 1, 1, 1, ts - 300),
            (ts + 300, "last", 0, 1, 1, ts + 300),
        ]
        ids = {row[1] for row in readings}
        with closing(sqlite3.connect(":memory:")) as db:
            db.executescript(SCHEMA)
            db.executemany("INSERT INTO stations VALUES (?, 'Some station', 40.75, -73.9, 25)",
                           [(sid,) for sid in ids])
            db.executemany("INSERT INTO snapshots VALUES (?, ?, ?, ?, ?, ?)", readings)
            self.assertEqual(snapshot(db, ts, ids - {"unknown"}), {
                "timestamp": ts,
                "stations": {
                    "empty": [0, ts - 2700, 40.75, -73.9],
                    "last": [1, ts + 120, 40.75, -73.9],
                    "other": [12, ts, 40.75, -73.9],
                },
            })
            with self.assertRaises(ValueError):
                snapshot(db, ts + 1, ids)

    def test_follow_up_only_uses_new_reports_for_the_original_stations(self):
        ids = {"new", "cached", "closed", "later_only"}
        with closing(sqlite3.connect(":memory:")) as db:
            db.executescript(SCHEMA)
            db.executemany("INSERT INTO stations VALUES (?, 'Some station', 40.75, -73.9, 25)",
                           [(sid,) for sid in ids])
            db.executemany("INSERT INTO snapshots VALUES (?, ?, ?, ?, ?, ?)", [
                (SAMPLE_AT, sid, 1, 1, 1, SAMPLE_AT) for sid in ids - {"later_only"}
            ] + [
                (AFTER_AT, "new", 0, 1, 1, SAMPLE_AT + 1),
                (AFTER_AT, "cached", 1, 1, 1, SAMPLE_AT),
                (AFTER_AT, "closed", 0, 0, 1, AFTER_AT),
                (AFTER_AT, "later_only", 5, 1, 1, AFTER_AT),
            ])
            data = build_sample(db, ids)
            self.assertEqual(data["stations"], snapshot(db, SAMPLE_AT, ids)["stations"])
            self.assertEqual(data["after"], {"new": 0})

    def test_published_sample_counts_by_district(self):
        script = (DASHBOARD / "dispatch-sample.js").read_text(encoding="utf-8")
        sample = json.loads(script.removeprefix("window.CITI_DISPATCH_SAMPLE = ").strip().removesuffix(";"))
        source = (DASHBOARD / "history-data.js").read_text(encoding="utf-8")
        models = json.loads(source.removeprefix("window.CITI_STATIONS = ").strip().removesuffix(";"))["models"]
        self.assertEqual(sample["timestamp"], SAMPLE_AT)
        self.assertEqual(len(sample["stations"]), 440)
        self.assertEqual(sample["afterTimestamp"], AFTER_AT)
        self.assertEqual(AFTER_AT - SAMPLE_AT, 20 * 60)
        self.assertEqual(sample["after"].keys(), sample["stations"].keys())
        for name, result in [("34 Ave & 83 St", 0), ("35 St & 30 Ave", 2)]:
            sid, = (sid for sid, station in models["queens"]["stations"].items() if station["name"] == name)
            self.assertEqual((sample["stations"][sid][0], sample["after"][sid]), (1, result))
        for area, expected in [("manhattan", (235, 6, 7)), ("queens", (205, 29, 25))]:
            stock = [row[0] for sid, row in sample["stations"].items() if sid in models[area]["stations"]]
            self.assertEqual((len(stock), stock.count(0), stock.count(1)), expected)
        for bikes, reported, lat, lon in sample["stations"].values():
            self.assertGreaterEqual(bikes, 0)
            self.assertTrue(SAMPLE_AT - 2700 <= reported <= SAMPLE_AT)
            self.assertTrue(40.7 <= lat <= 40.78 and -74.02 <= lon <= -73.868)


if __name__ == "__main__":
    unittest.main()
