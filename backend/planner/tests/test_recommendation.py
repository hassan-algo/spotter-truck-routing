from django.test import SimpleTestCase

from planner.domain.recommendation import (
    NO_TRAVEL_WARNING, SEVERE_WARNING, checkpoint_coverage, recommend, summarize_route,
)
from planner.domain.risk import RiskLevel as L

HOUR = 3600


def route(route_id, duration_h=10, no_travel=0.0, severe=0.0, high=0.0, moderate=0.0, low=100.0):
    """Build a route summary with the given miles at each level (checkpoints laid out in blocks)."""
    checkpoints, mile = [], 0.0
    for level, miles in ((L.LOW, low), (L.MODERATE, moderate), (L.HIGH, high), (L.SEVERE, severe),
                         (L.NO_TRAVEL, no_travel)):
        # One checkpoint per mile, centred in its mile, so each covers exactly one mile.
        for _ in range(int(miles)):
            checkpoints.append((mile + 0.5, level))
            mile += 1
    return summarize_route(route_id, mile, duration_h * HOUR, checkpoints)


class CoverageTests(SimpleTestCase):
    def test_each_checkpoint_covers_half_way_to_its_neighbours(self):
        # Checkpoints at 0, 25, 50 and the destination at 60.
        self.assertEqual(checkpoint_coverage([0, 25, 50, 60], 60), [12.5, 25.0, 17.5, 5.0])

    def test_coverage_adds_up_to_the_route_length(self):
        miles = [0, 10, 20, 30, 37.4]
        self.assertAlmostEqual(sum(checkpoint_coverage(miles, 37.4)), 37.4)

    def test_summary_miles_by_level_and_average(self):
        summary = summarize_route("A", 100, HOUR, [(0, L.LOW), (50, L.SEVERE), (100, L.LOW)])
        self.assertEqual(summary.severe_miles, 50)
        self.assertEqual(summary.miles_by_level[L.LOW], 50)
        self.assertAlmostEqual(summary.average_risk, 1.5)  # 50 mi at level 3 over 100 mi


class RankingTests(SimpleTestCase):
    def test_fewest_severe_miles_wins_first_even_if_slower(self):
        rec = recommend([route("A", duration_h=8, severe=10), route("B", duration_h=12, high=60)])
        self.assertEqual(rec.best_route_id, "B")
        self.assertIn("fewer Severe miles", rec.reasons["A"])

    def test_tie_on_severe_goes_to_fewest_high_miles(self):
        rec = recommend([route("A", severe=5, high=20), route("B", severe=5, high=10, moderate=30)])
        self.assertEqual(rec.best_route_id, "B")
        self.assertIn("fewer High miles", rec.reasons["A"])

    def test_tie_on_severe_and_high_goes_to_lowest_average_risk(self):
        rec = recommend([route("A", duration_h=8, moderate=40), route("B", duration_h=9, moderate=10)])
        self.assertEqual(rec.best_route_id, "B")
        self.assertIn("lower average risk", rec.reasons["A"])

    def test_similar_average_risk_goes_to_shortest_travel_time(self):
        # Cheyenne -> Salt Lake City on 9 Dec: B's extra calm miles dilute its average (0.11 vs 0.16),
        # but it drives 3h 36m longer. Averages within 0.1 count as equal, so time decides.
        a = route("A", duration_h=7.3, moderate=16, low=84)   # average 0.16
        b = route("B", duration_h=10.9, moderate=11, low=89)  # average 0.11
        rec = recommend([b, a])
        self.assertEqual(rec.ranking, ["A", "B"])
        self.assertEqual(rec.reasons["B"], "Same Severe/High miles and similar average risk (0.16 vs 0.11); "
                                           "shorter travel time (7h 18m vs 10h 54m)")
        self.assertEqual((rec.fastest_route_id, rec.extra_driving_s), ("A", 0))

    def test_a_clearly_lower_average_still_beats_a_faster_route(self):
        rec = recommend([route("A", duration_h=8, moderate=30, low=70), route("B", duration_h=9, moderate=15, low=85)])
        self.assertEqual(rec.best_route_id, "B")  # 0.15 vs 0.30: more than 0.1 apart
        self.assertEqual(rec.reasons["A"], "lower average risk (0.15 vs 0.3); +1h 00m driving")

    def test_similar_is_measured_from_the_lowest_average(self):
        # Cheyenne -> Salt Lake City, departing 13 Dec: A 0.62, B 0.54, C 0.51. B and C are within 0.1 of the
        # lowest (C) and B is faster, so B wins; A is more than 0.1 above the lowest, though only 0.08 above B.
        a = route("A", duration_h=7.3, moderate=62, low=38)
        b = route("B", duration_h=8.7, moderate=54, low=46)
        c = route("C", duration_h=9.9, moderate=51, low=49)
        rec = recommend([a, b, c])
        self.assertEqual(rec.ranking, ["B", "C", "A"])
        self.assertEqual(rec.reasons["A"], "lower average risk (0.54 vs 0.62; the lowest is 0.51 and 0.62 is "
                                           "more than 0.1 above it); +1h 24m driving")
        self.assertEqual((rec.fastest_route_id, rec.extra_driving_s), ("A", 84 * 60))

    def test_the_time_cost_of_a_slower_recommendation_is_shown(self):
        rec = recommend([route("A", duration_h=7.3, high=40), route("B", duration_h=10.9, moderate=40)])
        self.assertEqual(rec.best_route_id, "B")
        self.assertEqual(rec.reasons["A"], "fewer High miles (0 mi vs 40 mi); +3h 36m driving")
        self.assertEqual((rec.fastest_route_id, rec.extra_driving_s), ("A", 3 * HOUR + 36 * 60))

    def test_full_risk_tie_goes_to_shortest_travel_time(self):
        rec = recommend([route("A", duration_h=10), route("B", duration_h=9), route("C", duration_h=11)])
        self.assertEqual(rec.ranking, ["B", "A", "C"])
        self.assertEqual(rec.reasons["A"],
                         "Same Severe/High miles and average risk; shorter travel time (9h 00m vs 10h 00m)")

    def test_no_travel_miles_rank_behind_any_drivable_route(self):
        rec = recommend([route("A", no_travel=1), route("B", severe=50)])
        self.assertEqual(rec.best_route_id, "B")
        self.assertIn("fewer No Travel miles", rec.reasons["A"])

    def test_identical_routes_keep_the_routing_api_order(self):
        rec = recommend([route("A"), route("B")])
        self.assertEqual(rec.ranking, ["A", "B"])
        self.assertEqual(rec.reasons["B"], "same risk and travel time")

    def test_float_noise_does_not_decide(self):
        a = summarize_route("A", 100, 10 * HOUR, [(0, L.LOW), (100, L.LOW)])
        b = summarize_route("B", 100.00001, 9 * HOUR, [(0, L.LOW), (100.00001, L.LOW)])
        self.assertEqual(recommend([a, b]).best_route_id, "B")  # decided by time, not 0.00001 mi

    def test_no_warning_when_the_best_route_is_clear_of_severe_weather(self):
        self.assertIsNone(recommend([route("A", high=50), route("B", severe=5)]).warning)

    def test_warning_when_every_route_crosses_no_travel_weather(self):
        rec = recommend([route("A", no_travel=5), route("B", no_travel=10)])
        self.assertEqual(rec.warning, NO_TRAVEL_WARNING)

    def test_softer_warning_when_every_route_crosses_severe_weather(self):
        rec = recommend([route("A", severe=5), route("B", severe=10)])
        self.assertEqual(rec.warning, SEVERE_WARNING)

    def test_needs_at_least_one_route(self):
        with self.assertRaises(ValueError):
            recommend([])
