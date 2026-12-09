"""API tests with the third-party services replaced by fakes (no network)."""

import json
from datetime import datetime, timedelta, timezone
from unittest import mock

from django.test import SimpleTestCase

from planner.domain.geo import METERS_PER_MILE
from planner.domain.heatmap import corridor_grid, MAX_CELLS
from planner.domain.risk import Weather
from planner.services.routing import Route, is_distinct


def straight_route(lat: float, source="osrm") -> Route:
    """A 100-mile east-west road at the given latitude, 10 segments of 10 miles, 10 minutes each."""
    coords = [(lat, -100.0 + i * 0.188) for i in range(11)]
    return Route(coords, [10 * METERS_PER_MILE] * 10, [600.0] * 10, source)


def fake_forecasts(windy_lat: float):
    """Calm weather everywhere except 50 mph wind on the row of cells at `windy_lat`."""
    def get_forecasts(cells, start, end):
        hours = int((end - start).total_seconds() // 3600) + 2
        result = {}
        for cell in cells:
            wind = 50.0 if abs(cell[0] - windy_lat) < 0.05 else 5.0
            result[cell] = {start + timedelta(hours=h): Weather(wind, 0.0, 0.0) for h in range(-1, hours)}
        return result
    return get_forecasts


class PlanEndpointTests(SimpleTestCase):
    def setUp(self):
        self.body = {
            "origin": {"label": "West", "lat": 40.0, "lon": -100.0},
            "destination": {"label": "East", "lat": 40.0, "lon": -98.12},
            "departure": (datetime.now(timezone.utc) + timedelta(hours=2)).replace(minute=0, second=0,
                                                                                microsecond=0).isoformat(),
            "load_lb": 35_000,
            "interval_mi": 10,
        }

    def post(self, body):
        return self.client.post("/api/plan", json.dumps(body), content_type="application/json",
                                HTTP_HOST="localhost")

    @mock.patch("planner.trip_planner.get_forecasts", side_effect=fake_forecasts(windy_lat=40.0))
    @mock.patch("planner.trip_planner.find_routes")
    def test_recommends_the_route_that_avoids_the_wind(self, find_routes, _):
        # Route A is the direct road through 50 mph wind (No Travel above 30,000 lb).
        find_routes.return_value = [straight_route(40.0), straight_route(41.0, "via-variant")]
        response = self.post(self.body)
        self.assertEqual(response.status_code, 200)
        data = response.json()

        self.assertEqual(data["recommendation"]["route_id"], "B")
        route_a = data["routes"][0]
        self.assertEqual(len(route_a["checkpoints"]), 11)  # mile 0..100 every 10 miles
        self.assertEqual(route_a["checkpoints"][3]["level"], 4)
        self.assertTrue(route_a["checkpoints"][3]["load_rule_applied"])
        self.assertAlmostEqual(route_a["summary"]["miles_by_level"][4], 100.0, places=0)
        self.assertEqual(len(data["heatmap"]["cells"][0]["risk"]), 49)  # +0 .. +48 h
        self.assertEqual(len(data["notes"]), 2)  # fewer than 3 routes, and a via variant

    def test_rejects_bad_input(self):
        cases = {
            "interval_mi": 15,
            "load_lb": -1,
            "departure": (datetime.now(timezone.utc) - timedelta(days=1)).isoformat(),
        }
        for field, value in cases.items():
            with self.subTest(field=field):
                response = self.post({**self.body, field: value})
                self.assertEqual(response.status_code, 400)
                self.assertIn(field, response.json())

    def test_rejects_same_origin_and_destination(self):
        response = self.post({**self.body, "destination": self.body["origin"]})
        self.assertEqual(response.status_code, 400)


class RouteDistinctnessTests(SimpleTestCase):
    def test_same_road_is_not_distinct_and_a_parallel_road_is(self):
        self.assertFalse(is_distinct(straight_route(40.0), [straight_route(40.0)]))
        self.assertTrue(is_distinct(straight_route(40.5), [straight_route(40.0)]))


class HeatmapGridTests(SimpleTestCase):
    def test_grid_is_capped_and_on_the_weather_grid(self):
        long_route = [(40.0, -120.0 + i * 0.5) for i in range(80)]  # ~2,000 miles
        _, _, points = corridor_grid([long_route])
        self.assertLessEqual(len(points), MAX_CELLS)
        self.assertGreater(len(points), 20)
        for lat, lon in points:
            self.assertEqual(round(lat, 1), lat)
            self.assertEqual(round(lon, 1), lon)
