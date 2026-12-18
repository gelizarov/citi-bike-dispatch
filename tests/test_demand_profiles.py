import json
import unittest
from io import BytesIO
from zipfile import ZipFile

from citibike.demand_profiles import DASHBOARD, profile, read_events, station_codes


def archive(rows):
    data = BytesIO()
    header = "started_at,start_station_id,ended_at,end_station_id\n"
    with ZipFile(data, "w") as z:
        for i, block in enumerate(rows):
            z.writestr(f"202611-citibike-tripdata-part{i}.csv", header + block)
    data.seek(0)
    return data


class DemandProfilesTests(unittest.TestCase):
    def test_exact_unambiguous_station_codes_even_outside_study_area(self):
        rows = [dict(station_id=sid, short_name=code, lat=40.7, lon=-74)
                for sid, code in [("a", "1234.10"), ("a", "1234.10"), ("b", "4567.09"), ("x", "4567.09")]]
        codes, locations = station_codes(rows, {"a", "b"})
        self.assertEqual(codes, {"1234.10": "a"})
        self.assertEqual(set(locations), {"a", "b"})

    def test_peak_uses_event_order_and_includes_silent_periods(self):
        # Same final balance, different required stock. Events span two CSV files.
        data = archive([
            "2026-11-02 09:22:11.231,b,2026-11-02 09:25:00,a\n"
            "2026-11-02 09:08:00,a,2026-11-02 09:25:00,b\n",
            "2026-11-04 09:30:00,a,2026-11-04 10:00:00,b\n"
            "2026-11-02 09:01:00,a,2026-11-02 09:02:00,b\n",
        ])
        events, trips = read_events(data, {"a": "A", "b": "B"})
        self.assertEqual(trips, 4)
        a, b = profile(events["A"]), profile(events["B"])
        self.assertEqual(a[18], [3, 2, 1, [2, 0, 1]])
        self.assertEqual(b[18], [3, 1, 2, [3]])
        self.assertEqual(a[19], [3, 1, 0, [2, 1]])
        self.assertEqual(b[20], [3, 0, 1, [3]])
        self.assertEqual(a[0], [3, 0, 0, [3]])
        self.assertIsNone(a[48])
        self.assertEqual(profile({}), [None] * 96)

    def test_weekends_dst_ties_month_boundary_and_missing_station(self):
        data = archive([
            "2026-11-01 01:45:00,a,2026-11-01 02:15:00,a\n"
            "2026-11-01 02:15:00,a,2026-11-01 02:45:00,\n"
            "2026-11-30 23:59:55,a,2026-12-01 00:01:00,a\n",
        ])
        events, _ = read_events(data, {"a": "A"})
        slots = profile(events["A"])
        self.assertEqual(slots[48 + 3], [8, 0, 0, [8]])  # Ambiguous hour on Nov 1.
        self.assertEqual(slots[48 + 4], [9, 1, 1, [9]])
        self.assertEqual(slots[47], [21, 1, 0, [20, 1]])
        self.assertEqual(slots[48], [9, 0, 0, [9]])

    def test_unrelated_archive_is_rejected(self):
        with self.assertRaises(ValueError):
            read_events(archive(["2026-10-12 08:15:01,a,2026-10-12 09:00:00,a\n"]), {"a": "A"})

    def test_bundled_profiles_align_with_dashboard_stations(self):
        def read(name):
            script = (DASHBOARD / name).read_text(encoding="utf-8")
            return json.loads(script.split(" = ", 1)[1].strip().removesuffix(";"))

        models = read("history-data.js")["models"]
        expected = {sid for model in models.values() for sid in model["stations"]}
        data = read("demand-data.js")
        self.assertEqual(data["month"], "2026-11")
        self.assertEqual(set(data["stations"]), expected)
        stations = data["stations"]
        self.assertEqual(sum(any(s["slots"]) for s in stations.values()), 446)
        # 48 St & Broadway, weekdays 18:30–19:00, November 2026.
        self.assertEqual(stations["cd5e7c3e-c618-416a-ae99-b509bd56e1b2"]["slots"][37],
                         [21, 70, 38, [3, 5, 5, 2, 4, 0, 1, 1]])
        for station in stations.values():
            lat, lon = station["location"]
            self.assertTrue(40.4 < lat < 41 and -74.3 < lon < -73.65)
            self.assertEqual(len(station["slots"]), 96)
            for i, slot in enumerate(station["slots"]):
                if slot is None:
                    continue
                days, starts, ends, histogram = slot
                self.assertTrue(0 < days <= (21 if i < 48 else 9))
                self.assertEqual(days, sum(histogram))
                self.assertGreater(histogram[-1], 0)
                self.assertLessEqual(sum(peak * count for peak, count in enumerate(histogram)), starts)
                self.assertGreaterEqual(ends, 0)


if __name__ == "__main__":
    unittest.main()
