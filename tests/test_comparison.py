import unittest
from collections import Counter

from citibike.comparison import (
    PERIODS, check_rows, expected_days, interval, load_csv, paired_days, reverse_ties, totals,
)
from citibike.tune_dispatch import default_scenario


class ComparisonTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = load_csv()
        cls.days = [day for start, _ in PERIODS for day in expected_days(start)]

    def test_selects_policy_without_test_results(self):
        inactive = {'policy': {'rule': 'none'}, 'false_limit': 1}
        strict = {'policy': {'rule': 'bucket'}, 'false_limit': 2}
        loose = {'policy': {'rule': 'bucket'}, 'false_limit': 4}
        self.assertIs(default_scenario({'scenarios': [loose, inactive, strict]}), strict)
        self.assertIs(default_scenario({'scenarios': [inactive]}), inactive)

    def test_reverse_changes_only_station_id_ties(self):
        def item(name, drop, score=0.1):
            return score, {'id': name, 'bikes': 1, 'drop': drop}
        ranked = [(8, [item('a', 2), item('b', 1), item('c', 1), item('d', 0, 0.3)])]
        result = list(reverse_ties(ranked, 0.2, True))
        self.assertEqual([x['id'] for _, x in result[0][1]], ['a', 'c', 'b'])

    def test_matched_volumes_and_conservation(self):
        check_rows(self.rows, self.days)
        day = [r for r in self.rows if r['rule'] == 'risk' and r['hour'] == 8]
        self.assertEqual(Counter(row['issued'] for row in day), {10: 55, 6: 1})
        self.assertEqual(totals(self.rows, 'stock_day'), dict(
            issued=556, early=58, no_zero=336, short_or_uncertain=161, unknown=1))
        self.assertEqual(totals(self.rows, 'risk'), dict(
            issued=556, early=61, no_zero=335, short_or_uncertain=159, unknown=1))
        self.assertEqual(totals(self.rows, 'stock_day_reverse')['early'], 53)
        self.assertEqual(totals(self.rows, 'risk_reverse')['early'], 51)

    def test_missing_duplicate_and_unequal_shifts_rejected(self):
        for rows in [self.rows[1:], self.rows + [self.rows[0]]]:
            with self.assertRaises(ValueError):
                check_rows(rows, self.days)
        rows = [r.copy() for r in self.rows]
        row = next(r for r in rows if r['rule'] == 'risk' and r['no_zero'])
        row['issued'] -= 1
        row['no_zero'] -= 1
        with self.assertRaisesRegex(ValueError, 'различается'):
            check_rows(rows, self.days)

    def test_two_areas_sampled_together_on_every_date(self):
        for (start, _), expected in zip(PERIODS, [(2, (-6, 10)), (1, (-3, 5))], strict=True):
            days = expected_days(start)
            deltas = paired_days([r for r in self.rows if r['date'] in days], 'early')
            self.assertEqual(len(deltas), 14)
            self.assertEqual((sum(deltas), interval(deltas)), expected)


if __name__ == '__main__':
    unittest.main()
