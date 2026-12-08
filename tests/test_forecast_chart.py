import unittest

from anki_deck_preset_manager import forecast_chart


class TrendFitTest(unittest.TestCase):
    def test_sparse_study_days_are_included_in_both_fits(self):
        days = ((0, 0, 0), (4, 0, 0), (0, 1, 0), (0, 0, 8))
        baseline, total = forecast_chart._trend_endpoints(days, tuple(day[0] for day in days))
        for actual, expected in zip((*baseline, *total), (1.6, 0.4, 0.1, 6.4)):
            self.assertAlmostEqual(actual, expected)

    def test_fit_can_extend_outside_the_bar_heights(self):
        days = ((0, 0, 0), (0, 0, 0), (8, 0, 0), (8, 0, 0))
        baseline, total = forecast_chart._trend_endpoints(days, tuple(day[0] for day in days))
        self.assertEqual(baseline, total)
        self.assertAlmostEqual(baseline[0], -0.8)
        self.assertAlmostEqual(baseline[1], 8.8)

    def test_zero_workload_has_a_flat_fit(self):
        self.assertEqual(forecast_chart._trend_endpoints(((0, 0, 0),) * 31, (0,) * 31), ((0, 0), (0, 0)))

    def test_zero_new_fit_uses_independent_study_counts(self):
        days = ((0, 1, 0), (1, 0, 1), (1, 0, 0))
        baseline, total = forecast_chart._trend_endpoints(days, (2, 0, 0))
        self.assertAlmostEqual(baseline[0], 5 / 3)
        self.assertAlmostEqual(baseline[1], -1 / 3)
        self.assertEqual(total, (4 / 3, 4 / 3))
