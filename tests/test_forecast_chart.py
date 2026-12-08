from statistics import linear_regression
import unittest

from anki_deck_preset_manager import forecast_chart


class TrendFitTest(unittest.TestCase):
    def assert_fit(self, actual, centers, counts):
        expected = linear_regression(centers, counts)
        for coefficient, reference in zip(actual, expected, strict=True):
            self.assertAlmostEqual(coefficient, reference)

    def test_daily_fits_use_day_centers_and_separate_no_new_counts(self):
        days = ((0, 0, 0), (4, 0, 0), (0, 1, 0), (0, 0, 8))
        zero_new = (2, 4, 0, 0)
        baseline, total = forecast_chart._trend_coefficients(days, zero_new, bucket_width=1)
        centers = (0.5, 1.5, 2.5, 3.5)
        self.assert_fit(baseline, centers, zero_new)
        self.assert_fit(total, centers, (0, 4, 1, 8))

    def test_grouped_fits_use_average_counts_at_bucket_centers(self):
        days = ((0, 1, 0), (2, 0, 1), (0, 0, 0), (0, 0, 1), (6, 0, 2), (0, 1, 0))
        zero_new = (0, 5, 0, 0, 2, 1)
        baseline, total = forecast_chart._trend_coefficients(days, zero_new, bucket_width=2)
        self.assert_fit(baseline, (1, 3, 5), (2.5, 0, 1.5))
        self.assert_fit(total, (1, 3, 5), (2, 0.5, 4.5))

    def test_moving_spike_inside_same_group_does_not_change_fit(self):
        first = (100,) + (0,) * 14
        fifth = (0,) * 4 + (100,) + (0,) * 10
        fits = []
        for counts in (first, fifth):
            days = tuple((count, 0, 0) for count in counts)
            baseline, total = forecast_chart._trend_coefficients(days, counts, bucket_width=5)
            self.assertEqual(baseline, total)
            self.assert_fit(total, (2.5, 7.5, 12.5), (20, 0, 0))
            fits.append(total)
        self.assertEqual(*fits)
