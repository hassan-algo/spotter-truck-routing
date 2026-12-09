"""API tests with the third-party services replaced by fakes (no network)."""

import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from unittest import mock

from django.core.cache import cache
from django.test import SimpleTestCase

from planner.domain.geo import METERS_PER_MILE
from planner.domain.heatmap import corridor_grid, MAX_CELLS
from planner.domain.risk import Weather
from planner.services.http import Deadline, DeadlineExceededError, RateLimitedError
from planner.services.routing import VARIANT_BUDGET_S, Route, find_routes, is_distinct
from planner.services.weather import (
    CELL_DEG, MAX_LOCATIONS, RATE_LIMITED, ForecastGrid, get_forecasts, grid_size, snap,
)


def straight_route(lat: float, source="osrm") -> Route:
    """A 100-mile east-west road at the given latitude, 10 segments of 10 miles, 10 minutes each."""
    coords = [(lat, -100.0 + i * 0.188) for i in range(11)]
    return Route(coords, [10 * METERS_PER_MILE] * 10, [600.0] * 10, source)


def fake_forecasts(windy_lat: float):
    """Calm weather everywhere except 50 mph wind on the row of cells at `windy_lat`."""
    def get_forecast_grid(points, start, end, deadline):
        hours = int((end - start).total_seconds() // 3600) + 2
        result = {}
        for cell in {snap(p) for p in points}:
            wind = 50.0 if abs(cell[0] - windy_lat) < 0.05 else 5.0
            result[cell] = {start + timedelta(hours=h): Weather(wind, 0.0, 0.0) for h in range(-1, hours)}
        return ForecastGrid(CELL_DEG, result)
    return get_forecast_grid


class FakeResponse:
    """Stands in for a requests.Response."""

    def __init__(self, status_code, body):
        self.status_code, self.body = status_code, body
        self.ok = status_code < 400

    def json(self):
        return self.body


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

    @mock.patch("planner.trip_planner.get_forecast_grid", side_effect=fake_forecasts(windy_lat=40.0))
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
        self.assertIsNone(data["warning"])  # route B is calm
        self.assertIsNone(data["suggested_departure"])  # safe now: nothing to suggest

    @mock.patch("planner.trip_planner.get_forecast_grid", side_effect=fake_forecasts(windy_lat=40.0))
    @mock.patch("planner.trip_planner.find_routes")
    def test_warns_when_every_route_crosses_no_travel_weather(self, find_routes, _):
        find_routes.return_value = [straight_route(40.0)]
        data = self.post(self.body).json()
        self.assertIn("Do not depart", data["warning"])
        # The wind never stops, so no later departure helps either.
        self.assertEqual(data["suggested_departure"], {
            "time": None, "route_id": None, "reason": "No safe window in the next 48 h; Route A is the least risky now."})

    @mock.patch("planner.trip_planner.get_forecast_grid", side_effect=fake_forecasts(windy_lat=40.0))
    @mock.patch("planner.trip_planner.find_routes")
    def test_no_suggestion_window_at_the_end_of_the_forecast_range(self, find_routes, _):
        find_routes.return_value = [straight_route(40.0)]
        # 30 minutes before the 7-day limit: not even a departure 1 h later is accepted.
        body = {**self.body, "departure": (datetime.now(timezone.utc) + timedelta(days=7, minutes=-30)).isoformat()}
        data = self.post(body).json()
        self.assertEqual(data["suggested_departure"], {
            "time": None, "route_id": None,
            "reason": "Route A is the least risky; later departures are past the 7-day forecast range."})

    @mock.patch("planner.trip_planner.find_routes")
    def test_suggests_the_first_departure_after_a_storm(self, find_routes):
        # A storm everywhere until departure + 3 h, calm afterwards. The trip takes 100 minutes.
        departure = datetime.fromisoformat(self.body["departure"])
        storm_ends = departure + timedelta(hours=3)

        def get_forecast_grid(points, start, end, deadline):
            hours = [start + timedelta(hours=h) for h in range(60)]
            return ForecastGrid(CELL_DEG, {snap(p): {h: Weather(50.0 if h < storm_ends else 5.0, 0, 0) for h in hours}
                                           for p in points})

        find_routes.return_value = [straight_route(40.0), straight_route(41.0, "via-variant")]
        with mock.patch("planner.trip_planner.get_forecast_grid", side_effect=get_forecast_grid):
            data = self.post(self.body).json()
        self.assertIsNotNone(data["warning"])
        suggestion = data["suggested_departure"]
        # Leaving 1 or 2 h later still meets the storm at the start; 3 h later misses it.
        self.assertEqual(datetime.fromisoformat(suggestion["time"]), storm_ends)
        self.assertEqual(suggestion["route_id"], "A")

    @mock.patch("planner.trip_planner.get_forecast_grid", side_effect=fake_forecasts(windy_lat=40.0))
    @mock.patch("planner.trip_planner.find_routes")
    def test_heatmap_has_49_hourly_frames(self, find_routes, _):
        find_routes.return_value = [straight_route(41.0)]
        heatmap = self.post(self.body).json()["heatmap"]
        self.assertEqual(heatmap["hours"], 48)
        for cell in heatmap["cells"]:
            for series in ("risk", "wind", "rain", "snow"):
                self.assertEqual(len(cell[series]), 49)

    @mock.patch("planner.trip_planner.get_forecast_grid", side_effect=fake_forecasts(windy_lat=40.0))
    @mock.patch("planner.trip_planner.find_routes")
    def test_heatmap_runs_on_to_an_arrival_past_48_hours(self, find_routes, _):
        # 30 h of driving (plus two 10 h rests and two 30 min breaks): the truck arrives 51 h after leaving.
        slow = straight_route(41.0)
        find_routes.return_value = [replace(slow, segment_durations_s=[3 * 3600.0] * 10)]
        data = self.post(self.body).json()
        heatmap, route = data["heatmap"], data["routes"][0]
        arrival = datetime.fromisoformat(route["arrival"])
        last_frame = datetime.fromisoformat(heatmap["start"]) + timedelta(hours=heatmap["hours"])
        self.assertEqual(arrival - datetime.fromisoformat(self.body["departure"]), timedelta(hours=51))
        self.assertEqual(heatmap["hours"], 51)  # the slider's end is the arrival hour, not +48 h
        self.assertGreaterEqual(last_frame, arrival)
        self.assertEqual(len(heatmap["cells"][0]["risk"]), 52)
        self.assertEqual(route["checkpoints"][-1]["eta"], route["arrival"])  # the last checkpoint is the destination

    @mock.patch("planner.trip_planner.find_routes")
    def test_checkpoint_uses_the_forecast_hour_nearest_its_own_eta(self, find_routes):
        # 50 mph wind (No Travel for 35,000 lb) everywhere, but only in the hour departure + 1 h.
        departure = datetime.fromisoformat(self.body["departure"])
        windy_hour = departure + timedelta(hours=1)

        def get_forecast_grid(points, start, end, deadline):
            hours = [start + timedelta(hours=h) for h in range(60)]
            return ForecastGrid(CELL_DEG, {snap(p): {h: Weather(50.0 if h == windy_hour else 5.0, 0, 0) for h in hours}
                                           for p in points})

        find_routes.return_value = [straight_route(40.0)]
        with mock.patch("planner.trip_planner.get_forecast_grid", side_effect=get_forecast_grid):
            checkpoints = self.post(self.body).json()["routes"][0]["checkpoints"]
        # A checkpoint every 10 miles = every 10 minutes. ETAs from +30 min to +80 min round to +1 h.
        levels = {round(cp["mile"]): cp["level"] for cp in checkpoints}
        self.assertEqual(levels, {0: 0, 10: 0, 20: 0, 30: 4, 40: 4, 50: 4, 60: 4, 70: 4, 80: 4, 90: 0, 100: 0})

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

    @mock.patch("planner.services.http.session.get", return_value=FakeResponse(429, {"reason": "limit"}))
    @mock.patch("planner.trip_planner.find_routes")
    def test_weather_rate_limit_becomes_a_clear_503(self, find_routes, _):
        cache.clear()
        find_routes.return_value = [straight_route(40.0)]
        response = self.post(self.body)
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["error"], RATE_LIMITED)


class WeatherParsingTests(SimpleTestCase):
    def setUp(self):
        cache.clear()

    def test_two_locations_are_parsed_per_hour(self):
        times = [f"2026-12-10T{h:02d}:00" for h in range(24)]

        def location(wind, rain, showers, snow):
            return {"hourly": {"time": times, "wind_speed_10m": [wind] * 24, "rain": [rain] * 24,
                               "showers": [showers] * 24, "snowfall": [snow] * 24}}

        by_lat = {"40.0": location(12.0, 0.1, 0.05, 0.0), "41.0": location(30.0, None, 0.0, 1.5)}  # None: a gap

        def fake_get(url, params, timeout):  # answers in the order the locations were asked for
            return FakeResponse(200, [by_lat[lat] for lat in params["latitude"].split(",")])

        start = datetime(2026, 12, 10, 6, tzinfo=timezone.utc)
        with mock.patch("planner.services.http.session.get", side_effect=fake_get) as get:
            result = get_forecasts({(40.0, -100.0), (41.0, -100.0)}, start, start + timedelta(hours=2),
                                   Deadline(10))
        self.assertEqual(get.call_count, 1)  # both locations in one request
        first, second = sorted(result)
        self.assertEqual(sorted(result[first]), [start + timedelta(hours=h) for h in range(3)])
        weather = result[first][start]
        self.assertAlmostEqual(weather.rain_in_hr, 0.15)  # rain + showers
        self.assertEqual(result[second][start], Weather(30.0, 0.0, 1.5))

    def test_rate_limit_raises_the_friendly_error(self):
        start = datetime(2026, 12, 10, 6, tzinfo=timezone.utc)
        with mock.patch("planner.services.http.session.get", return_value=FakeResponse(429, {})):
            with self.assertRaisesMessage(RateLimitedError, RATE_LIMITED):
                get_forecasts({(40.0, -100.0)}, start, start, Deadline(10))

    def test_long_trips_use_a_coarser_grid_to_stay_under_the_location_cap(self):
        short = [(40.0, -100.0 + i * 0.15) for i in range(100)]  # ~800 miles of checkpoints
        self.assertEqual(grid_size(short), 0.1)
        long = [(lat, -120.0 + i * 0.15) for i in range(330) for lat in (35.0, 36.0)]  # two 2,600-mile routes
        size = grid_size(long)
        self.assertGreater(size, 0.1)
        self.assertLessEqual(len({snap(p, size) for p in long}), MAX_LOCATIONS)
        self.assertEqual(snap((40.04, -100.26), 0.3), (39.9, -100.2))  # cells stay on 0.1 multiples

    def test_no_request_is_started_after_the_deadline(self):
        start = datetime(2026, 12, 10, 6, tzinfo=timezone.utc)
        with mock.patch("planner.services.http.session.get") as get:
            with self.assertRaises(DeadlineExceededError):
                get_forecasts({(40.0, -100.0)}, start, start, Deadline(0))
        get.assert_not_called()


def fake_osrm(waypoints, alternatives, deadline):
    """OSRM stand-in: one route for the direct trip. Via points north of the road give a real
    parallel road; via points south of it give a detour that is far too slow."""
    if len(waypoints) == 2:
        return [straight_route(40.0)]
    if waypoints[1][0] > 40.0:
        return [straight_route(40.5)]
    slow = straight_route(39.5)
    return [Route(slow.coords, slow.segment_distances_m, [1200.0] * 10, "osrm")]  # twice as slow


@mock.patch("planner.services.routing._to_route", side_effect=lambda raw, source: replace(raw, source=source))
@mock.patch("planner.services.routing._fetch_osrm", side_effect=fake_osrm)
class RoutingFallbackTests(SimpleTestCase):
    origin, destination = (40.0, -100.0), (40.0, -98.12)

    def test_variants_that_repeat_a_road_or_detour_too_far_are_rejected(self, *_):
        routes = find_routes(self.origin, self.destination, Deadline(40))
        # Only one north variant is kept (the others repeat it); every south variant is too slow.
        self.assertEqual([r.source for r in routes], ["osrm", "via-variant"])
        self.assertEqual(routes[1].coords[0][0], 40.5)

    def test_no_variants_once_the_time_budget_for_them_is_used(self, fetch_osrm, _):
        deadline = Deadline(40)
        deadline.started -= VARIANT_BUDGET_S + 1  # pretend 21 s have passed
        routes = find_routes(self.origin, self.destination, deadline)
        self.assertEqual(len(routes), 1)
        self.assertEqual(fetch_osrm.call_count, 1)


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
