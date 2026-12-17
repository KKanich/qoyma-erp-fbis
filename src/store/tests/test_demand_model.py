from datetime import date, timedelta
from decimal import Decimal

from django.test import SimpleTestCase

from store.reporting.demand_model import (
    HORIZON, WINDOW, absolute_error, comparisons, features, predict_sales, training_set,
)
from store.reporting.forecast import _observations


class SalesModelTests(SimpleTestCase):
    def series(self, values):
        return tuple((date(2026, 1, 1) + timedelta(days=i), Decimal(x)) for i, x in enumerate(values))

    def test_training_features_come_before_label(self):
        history = self.series(range(16))
        x, y = training_set(history)
        self.assertEqual(len(x), 2)
        self.assertEqual(y, [14, 15])
        self.assertEqual(x[0][:7], [0, 0, 0, 1, 0, 0, 0])
        self.assertEqual(x[0][7:], [7, 8, 9, 10, 11, 12, 13, 10, 7])
        self.assertEqual(x[1][7:], [8, 9, 10, 11, 12, 13, 14, 11, 7])
        with self.assertRaises(ValueError):
            features(history[0][0], [0] * (WINDOW - 1))

    def test_non_weekly_pattern_is_learned_from_lags(self):
        data = self.series(([2, 0, 0, 0, 0] * 14))
        methods = comparisons(data[:-HORIZON])
        actuals = [units for _, units in data[-HORIZON:]]
        self.assertEqual(absolute_error(actuals, methods['model']), 0)
        self.assertGreater(absolute_error(actuals, methods['weekday']), 0)
        self.assertGreater(absolute_error(actuals, methods['baseline']), 0)

    def test_cache_keys_include_values_and_date(self):
        data = self.series([2] * 56)
        self.assertEqual(predict_sales(data), (Decimal(2),) * HORIZON)
        self.assertEqual(predict_sales(self.series(['0.25'] * 56)), (Decimal('0.25'),) * HORIZON)
        previous = predict_sales.cache_info().misses
        later = tuple((day + timedelta(days=1), units) for day, units in data)
        predict_sales(later)
        self.assertEqual(predict_sales.cache_info().misses, previous + 1)
        self.assertEqual(predict_sales(self.series([0] * 42)), (Decimal(0),) * HORIZON)

    def test_empty_sales_days_are_zero_after_first_observation(self):
        today = date(2026, 3, 1)
        self.assertFalse(_observations({today - timedelta(days=41): 4}, today))
        data = _observations({today - timedelta(days=42): 4}, today)
        self.assertEqual(len(data), 42)
        self.assertEqual(data[-1], (today - timedelta(days=1), 0))
