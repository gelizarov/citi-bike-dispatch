import unittest

from citibike.demand import metres, score


class DemandTests(unittest.TestCase):
    def test_two_bikes_can_be_more_urgent_than_none(self):
        # Ten comparable windows. The busy station needed five bikes each time.
        busy = [10, 60, 10, [0, 0, 0, 0, 0, 10]]
        quiet = [10, 1, 0, [9, 1]]
        self.assertEqual(score(2, busy, []), 3)
        self.assertAlmostEqual(score(0, quiet, [(100, 8)]), 1 / 30)
        self.assertEqual(score(0, quiet, []), 0.1)

    def test_capacity_is_finite_and_nearest_bikes_are_used_first(self):
        slot = [10, 30, 0, [0, 0, 0, 10]]
        alternatives = [(500, 10), (200, 1), (100, 1)]
        self.assertEqual(score(0, slot, alternatives), 2)
        self.assertAlmostEqual(score(2, slot, alternatives), 1 / 3)
        self.assertEqual(score(3, slot, alternatives), 0)
        self.assertEqual(score(0, slot, [(0, 1), (300, 10)]), 2)
        self.assertEqual(score(0, slot, [(150, 100)], radius=200), 2.25)

    def test_no_history_is_not_no_demand(self):
        self.assertIsNone(score(0, None, []))
        self.assertIsNone(score(0, [2, 0, 0, [2]], []))
        self.assertEqual(score(0, [10, 0, 0, [10]], []), 0)
        with self.assertRaises(ValueError):
            score(0, [10, 0, 0, [1]], [])
        self.assertEqual(metres([40.75, -74], [40.751, -74]), 111)
