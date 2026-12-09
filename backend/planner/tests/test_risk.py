from django.test import SimpleTestCase

from planner.domain.risk import RiskLevel as L
from planner.domain.risk import Weather, assess, classify, wind_level, RAIN_BANDS_IN_HR, SNOW_BANDS_IN_HR

LIGHT = 10_000  # lb, below both load thresholds


class WindTableTests(SimpleTestCase):
    def test_wind_bands_for_a_light_load(self):
        cases = [(0, L.LOW), (24.9, L.LOW), (25, L.MODERATE), (34.9, L.MODERATE), (35, L.HIGH),
                 (44.9, L.HIGH), (45, L.SEVERE), (54.9, L.SEVERE), (55, L.NO_TRAVEL), (80, L.NO_TRAVEL)]
        for mph, expected in cases:
            with self.subTest(mph=mph):
                self.assertEqual(wind_level(mph, LIGHT), (expected, False))


class LoadRuleTests(SimpleTestCase):
    def test_55_mph_is_no_travel_for_any_load(self):
        for load in (0, 30_000, 45_000):
            self.assertEqual(wind_level(55, load)[0], L.NO_TRAVEL)

    def test_45_to_54_mph_over_30000_lb_is_no_travel(self):
        self.assertEqual(wind_level(45, 30_001), (L.NO_TRAVEL, True))
        self.assertEqual(wind_level(54.9, 40_000), (L.NO_TRAVEL, True))

    def test_45_to_54_mph_at_exactly_30000_lb_stays_severe(self):
        self.assertEqual(wind_level(50, 30_000), (L.SEVERE, False))

    def test_35_to_44_mph_over_40000_lb_is_severe(self):
        self.assertEqual(wind_level(35, 40_001), (L.SEVERE, True))
        self.assertEqual(wind_level(44.9, 45_000), (L.SEVERE, True))

    def test_35_to_44_mph_at_or_below_40000_lb_stays_high(self):
        self.assertEqual(wind_level(40, 40_000), (L.HIGH, False))
        # Over 30,000 lb only matters in the 45-54 band.
        self.assertEqual(wind_level(40, 35_000), (L.HIGH, False))

    def test_load_rules_do_not_touch_lower_winds(self):
        self.assertEqual(wind_level(34.9, 80_000), (L.MODERATE, False))
        self.assertEqual(wind_level(10, 80_000), (L.LOW, False))


class PrecipitationTableTests(SimpleTestCase):
    def test_rain_bands(self):
        cases = [(0, L.LOW), (0.099, L.LOW), (0.10, L.MODERATE), (0.249, L.MODERATE), (0.25, L.HIGH),
                 (0.499, L.HIGH), (0.50, L.SEVERE), (1.00, L.SEVERE), (1.001, L.NO_TRAVEL)]
        for value, expected in cases:
            with self.subTest(rain=value):
                self.assertEqual(classify(value, RAIN_BANDS_IN_HR), expected)

    def test_snow_bands(self):
        cases = [(0, L.LOW), (0.49, L.LOW), (0.5, L.MODERATE), (0.99, L.MODERATE), (1.0, L.HIGH),
                 (1.99, L.HIGH), (2.0, L.SEVERE), (3.0, L.SEVERE), (3.01, L.NO_TRAVEL)]
        for value, expected in cases:
            with self.subTest(snow=value):
                self.assertEqual(classify(value, SNOW_BANDS_IN_HR), expected)


class AssessTests(SimpleTestCase):
    def test_overall_level_is_the_worst_condition(self):
        result = assess(Weather(wind_mph=30, rain_in_hr=0.3, snow_in_hr=0.0), LIGHT)
        self.assertEqual((result.wind, result.rain, result.snow), (L.MODERATE, L.HIGH, L.LOW))
        self.assertEqual(result.level, L.HIGH)

    def test_calm_weather_is_low_with_no_reasons(self):
        result = assess(Weather(5, 0, 0), LIGHT)
        self.assertEqual(result.level, L.LOW)
        self.assertEqual(result.reasons, ())

    def test_reasons_mention_the_load_rule(self):
        result = assess(Weather(wind_mph=40, rain_in_hr=0, snow_in_hr=0), 44_000)
        self.assertEqual(result.level, L.SEVERE)
        self.assertTrue(result.load_rule_applied)
        self.assertIn("load rule", result.reasons[0])

    def test_labels(self):
        self.assertEqual([lvl.label for lvl in L], ["Low", "Moderate", "High", "Severe", "No Travel"])
