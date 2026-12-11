import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime
from pathlib import Path

from citibike.analytics import BBOX, local_date
from citibike.ingest import SCHEMA
from citibike.study import partition_history


class StudyMartTests(unittest.TestCase):
    start = int(datetime.fromisoformat('2024-03-19T13:00:00+00:00').timestamp())
    times = list(range(start, start + 8 * 300, 300))

    def history(self, with_depletion):
        with tempfile.TemporaryDirectory() as workdir:
            path = Path(workdir) / 'test.sqlite'
            with closing(sqlite3.connect(path)) as db, db:
                db.executescript(SCHEMA)
                db.executemany('INSERT INTO stations VALUES (?, ?, ?, ?, ?)', [
                    ('a', 'Central', 40.725, -73.990, 20),
                    ('b', 'Nearby', 40.726, -73.990, 20),
                ])
                for i, t in enumerate(self.times):
                    bikes = 0 if with_depletion and i >= 4 else 3
                    db.executemany('INSERT INTO snapshots VALUES (?, ?, ?, ?, ?, ?)', [
                        (t, 'a', bikes, 1, 1, t - 60),
                        (t, 'b', 8, 1, 1, t),
                    ])
            return partition_history(path, self.times, [local_date(self.start)], BBOX, 'test')

    def test_future_updates_outcome_without_changing_decision_features(self):
        _, frames, episodes, _ = self.history(with_depletion=True)
        _, alternative, _, _ = self.history(with_depletion=False)
        signal = frames[0]['candidates'][0]
        counterfactual = alternative[0]['candidates'][0]
        self.assertEqual(signal['id'], 'a')
        self.assertEqual(signal['event_ts'], self.times[4])
        self.assertTrue(signal['hit'])
        self.assertFalse(counterfactual['hit'])
        self.assertIsNone(counterfactual['event_ts'])
        for field in ('id', 'bikes', 'drop', 'alternatives', 'unknown_neighbors'):
            self.assertEqual(signal[field], counterfactual[field])
        self.assertEqual(len(episodes), 1)
        self.assertEqual(episodes[0]['previous_ts'], self.times[3] - 60)

    def test_incomplete_future_window_is_unknown_instead_of_no_depletion(self):
        _, frames, _, incomplete = self.history(with_depletion=False)
        self.assertGreater(incomplete, 0)
        self.assertTrue(all(call['hit'] is None for call in frames[-1]['candidates']))


if __name__ == '__main__':
    unittest.main()
