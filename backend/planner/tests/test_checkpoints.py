from datetime import datetime, timedelta, timezone

from django.test import SimpleTestCase

from planner.domain.checkpoints import (
    MAX_TRUCK_SPEED_MPH, place_checkpoints, place_rest_stops, truck_durations, with_rest_stops,
)
from planner.domain.geo import METERS_PER_MILE, decode_polyline, haversine_mi, simplify

DEPARTURE = datetime(2026, 12, 10, 8, 0, tzinfo=timezone.utc)
MILE = METERS_PER_MILE


class CheckpointTests(SimpleTestCase):
    def setUp(self):
        # A straight 60-mile road in three 20-mile segments, 30 minutes each.
        self.coords = [(40.0, -100.0), (40.0, -99.6), (40.0, -99.2), (40.0, -98.8)]
        self.distances = [20 * MILE] * 3
        self.durations = [1800.0] * 3

    def test_checkpoints_every_interval_plus_destination(self):
        cps = place_checkpoints(self.coords, self.distances, self.durations, 25, DEPARTURE)
        self.assertEqual([round(c.mile, 3) for c in cps], [0, 25, 50, 60])

    def test_eta_is_departure_plus_interpolated_driving_time(self):
        cps = place_checkpoints(self.coords, self.distances, self.durations, 10, DEPARTURE)
        # Mile 10 is half way through the first 30-minute segment.
        self.assertEqual(cps[1].eta, DEPARTURE + timedelta(minutes=15))
        self.assertEqual(cps[-1].eta, DEPARTURE + timedelta(minutes=90))

    def test_position_is_interpolated_along_the_road(self):
        cps = place_checkpoints(self.coords, self.distances, self.durations, 10, DEPARTURE)
        self.assertAlmostEqual(cps[1].position[1], -99.8, places=6)

    def test_exact_multiple_has_no_duplicate_destination(self):
        cps = place_checkpoints(self.coords, self.distances, self.durations, 50, DEPARTURE)
        self.assertEqual([round(c.mile) for c in cps], [0, 50, 60])
        cps = place_checkpoints(self.coords[:2], self.distances[:1], self.durations[:1], 10, DEPARTURE)
        self.assertEqual([round(c.mile) for c in cps], [0, 10, 20])

    def test_rejects_mismatched_segments(self):
        with self.assertRaises(ValueError):
            place_checkpoints(self.coords, self.distances[:2], self.durations, 10, DEPARTURE)


class HoursOfServiceTests(SimpleTestCase):
    def test_breaks_and_rests_by_driving_time(self):
        h = 3600
        cases = [  # driving hours -> (clock hours, 10 h rests)
            (0, (0, 0)),
            (8, (8, 0)),  # the break is only needed to drive on past 8 h
            (9, (9.5, 0)),  # + 30 min break
            (11, (11.5, 0)),  # end of the shift: arrives before resting
            (12, (22.5, 1)),  # + break + 10 h rest
            (20, (31, 1)),  # second shift past 8 h: a second break
            (23, (44, 2)),  # 2 rests, 3 breaks
        ]
        for driving_h, (clock_h, rests) in cases:
            with self.subTest(driving_h=driving_h):
                clock, n = with_rest_stops(driving_h * h)
                self.assertAlmostEqual(clock / h, clock_h)
                self.assertEqual(n, rests)

    def test_checkpoint_etas_include_the_rest_stops(self):
        # 900 miles at 60 mph = 15 h of driving: one break, one 10 h rest.
        coords = [(40.0, -100.0 + i * 1.13) for i in range(16)]
        cps = place_checkpoints(coords, [60 * MILE] * 15, [3600.0] * 15, 50, DEPARTURE)
        self.assertEqual(cps[-1].driving_s, 15 * 3600)
        self.assertEqual(cps[-1].eta, DEPARTURE + timedelta(hours=25.5))
        self.assertEqual(cps[-1].rests, 1)
        mile_500 = cps[10]  # 8 h 20 min of driving: after the break, before the rest
        self.assertEqual(mile_500.eta, DEPARTURE + timedelta(hours=8, minutes=50))

    def test_rest_stops_are_placed_where_the_driving_time_runs_out(self):
        # The same 900 miles at 60 mph: the break at mile 480 (8 h), the rest at mile 660 (11 h).
        coords = [(40.0, -100.0 + i * 1.13) for i in range(16)]
        stops = place_rest_stops(coords, [60 * MILE] * 15, [3600.0] * 15, DEPARTURE)
        self.assertEqual([(s.kind, round(s.mile, 6), s.duration_s) for s in stops],
                         [("break", 480, 1800), ("rest", 660, 36000)])
        self.assertEqual(stops[0].arrival, DEPARTURE + timedelta(hours=8))
        self.assertEqual(stops[1].arrival, DEPARTURE + timedelta(hours=11, minutes=30))
        self.assertAlmostEqual(stops[0].position[1], -100.0 + 8 * 1.13)
        # No stop is taken at the destination: exactly 11 h of driving needs only the break.
        self.assertEqual([s.kind for s in place_rest_stops(coords[:12], [60 * MILE] * 11, [3600.0] * 11, DEPARTURE)],
                         ["break"])


class TruckSpeedTests(SimpleTestCase):
    def test_segments_faster_than_the_truck_limit_are_slowed_down(self):
        # 75 miles in 1 hour (75 mph) becomes 75 / 65 hours; a slow segment is unchanged.
        capped, slow = truck_durations([75 * MILE, 10 * MILE], [3600, 1200])
        self.assertAlmostEqual(capped, 75 / MAX_TRUCK_SPEED_MPH * 3600)
        self.assertEqual(slow, 1200)


class GeoTests(SimpleTestCase):
    def test_decode_polyline(self):
        # The reference example from Google's encoded polyline documentation (precision 5).
        self.assertEqual(decode_polyline("_p~iF~ps|U_ulLnnqC_mqNvxq`@", precision=5),
                         [(38.5, -120.2), (40.7, -120.95), (43.252, -126.453)])

    def test_haversine_chicago_to_denver(self):
        self.assertAlmostEqual(haversine_mi((41.8781, -87.6298), (39.7392, -104.9903)), 920, delta=5)

    def test_simplify_keeps_ends_and_drops_collinear_points(self):
        line = [(0, 0), (0, 1), (0, 2), (1, 3)]
        self.assertEqual(simplify(line), [(0, 0), (0, 2), (1, 3)])
