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
from planner.services.http import Deadline, DeadlineExceededError, RateLimitedError, UpstreamError
from planner.services.routing import (
    NO_ROAD, VARIANT_BUDGET_S, NoRouteError, Route, find_routes, is_distinct, trim_retrace,
)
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
        # Driving time alone, without the stops: 3 h per 10-mile segment.
        self.assertEqual([cp["driving_s"] for cp in route["checkpoints"]], [i * 3 * 3600 for i in range(11)])
        # 8 h, 11 h, 19 h and 22 h of driving at 10 miles per 3 h.
        self.assertEqual([(s["kind"], s["mile"]) for s in route["stops"]],
                         [("break", 26.67), ("rest", 36.67), ("break", 63.33), ("rest", 73.33)])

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

    @mock.patch("planner.serializers.search_places", return_value=[])
    def test_rejects_a_blank_or_unknown_place_by_name(self, _):
        for text, message in (("  ", "Enter a place."), ("Nowhereville", "Could not find a place called 'Nowhereville'.")):
            with self.subTest(text=text):
                response = self.post({**self.body, "destination": text})
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json()["destination"], [message])

    def test_rejects_a_departure_too_far_ahead(self):
        response = self.post({**self.body, "departure": (datetime.now(timezone.utc) + timedelta(days=8)).isoformat()})
        self.assertEqual(response.status_code, 400)
        self.assertIn("within 7 days", response.json()["departure"][0])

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
    return [Route(slow.coords, slow.segment_distances_m, [1800.0] * 10, "osrm")]  # three times as slow


@mock.patch("planner.services.routing._to_route", side_effect=lambda raw, source: replace(raw, source=source))
@mock.patch("planner.services.routing._fetch_osrm", side_effect=fake_osrm)
class RoutingFallbackTests(SimpleTestCase):
    origin, destination = (40.0, -100.0), (40.0, -98.12)

    def test_variants_that_repeat_a_road_or_detour_too_far_are_rejected(self, *_):
        routes = find_routes(self.origin, self.destination, Deadline(40))
        # Only one north variant is kept (the others repeat it); every south variant is too slow,
        # even with the relaxed limits (at most 2.2x the fastest time).
        self.assertEqual([r.source for r in routes], ["osrm", "via-variant"])
        self.assertEqual(routes[1].coords[0][0], 40.5)

    def test_no_variants_once_the_time_budget_for_them_is_used(self, fetch_osrm, _):
        deadline = Deadline(40)
        deadline.started -= VARIANT_BUDGET_S + 1  # pretend 21 s have passed
        routes = find_routes(self.origin, self.destination, deadline)
        self.assertEqual(len(routes), 1)
        self.assertEqual(fetch_osrm.call_count, 1)


def polyline_route(points, duration_s, source="osrm", via_index=None) -> Route:
    """A route through `points`, its time spread over the segments by length."""
    from planner.domain.geo import haversine_mi
    distances = [haversine_mi(a, b) * METERS_PER_MILE for a, b in zip(points, points[1:])]
    total = sum(distances)
    return Route(list(points), distances, [duration_s * d / total for d in distances], source, via_index)


def line(a, b, steps):
    return [(a[0] + (b[0] - a[0]) * k / steps, a[1] + (b[1] - a[1]) * k / steps) for k in range(steps + 1)]


def through(origin, via, destination, steps=20):
    """A road from the origin to the via point and on to the destination (straight legs)."""
    return line(origin, via, steps) + line(via, destination, steps)[1:]


class ThreeRoutesTests(SimpleTestCase):
    """OSRM finds a single route; the via-point variants must still give three."""

    def find(self, origin, destination, variant):
        def fetch(waypoints, alternatives, deadline):
            if len(waypoints) == 2:
                return [polyline_route(line(origin, destination, 40), 3600.0)]
            return [variant(waypoints[1])]

        with mock.patch("planner.services.routing._fetch_osrm", side_effect=fetch), \
                mock.patch("planner.services.routing._to_route",
                           side_effect=lambda raw, source: replace(raw, source=source)):
            return find_routes(origin, destination, Deadline(40))

    def test_a_short_trip_gets_three_routes(self):
        # A 20-mile trip. Parallel roads exist only within 8 miles of it; anything farther is a 3x detour.
        # (The old fixed 15-mile sideways offset only ever reached the detours.)
        origin, destination = (40.0, -100.0), (40.0, -99.62)

        def variant(via):
            off_mi = abs(via[0] - 40.0) * 69
            return polyline_route(through(origin, via, destination), 3600.0 * (1.2 if off_mi <= 8 else 3.0))

        routes = self.find(origin, destination, variant)
        self.assertEqual([r.source for r in routes], ["osrm", "via-variant", "via-variant"])
        self.assertTrue(all(abs(r.coords[20][0] - 40.0) * 69 <= 8.1 for r in routes))

    def test_a_single_corridor_trip_gets_three_routes_with_relaxed_limits(self):
        # One fast highway; every other road takes 1.7x as long, over the strict 1.5x limit.
        origin, destination = (40.0, -100.0), (40.0, -98.12)

        def variant(via):
            return polyline_route(through(origin, via, destination), 3600.0 * 1.7)

        routes = self.find(origin, destination, variant)
        self.assertEqual(len(routes), 3)
        self.assertTrue(all(r.duration_s <= 3600.0 * 1.8 for r in routes))


class SpurTests(SimpleTestCase):
    """A via point on a side road: the route leaves the highway, touches it and comes back."""

    origin, destination = (40.0, -100.0), (40.0, -98.12)
    highway = line(origin, destination, 40)
    # Out 5 miles north from the middle of the highway to the via point, then back the same way.
    spur = line(highway[20], (40.0725, highway[20][1]), 10)
    with_spur = highway[:20] + spur + spur[-2::-1] + highway[21:]

    def test_the_spur_is_cut_out(self):
        route = polyline_route(self.with_spur, 6000.0, "via-variant", via_index=30)
        trimmed = trim_retrace(route)
        self.assertEqual(trimmed.coords, self.highway)
        self.assertAlmostEqual((route.distance_m - trimmed.distance_m) / METERS_PER_MILE, 10.0, places=1)
        self.assertLess(trimmed.duration_s, route.duration_s)

    def test_a_route_without_a_spur_is_unchanged(self):
        route = polyline_route(through(self.origin, (40.3, -99.06), self.destination), 6000.0, "via-variant", 20)
        self.assertIs(trim_retrace(route), route)

    @mock.patch("planner.services.routing._to_route", side_effect=lambda raw, source: replace(raw, source=source))
    def test_variants_are_kept_without_their_spur_or_rejected(self, _):
        # Every via point gives a real road 20 miles north (with a 5-mile spur at the via point),
        # or the highway itself with a spur, which is no new route once the spur is cut out.
        north = through(self.origin, (40.3, -99.06), self.destination)
        tip = (40.3725, -99.06)
        spur = line(north[20], tip, 10)
        north_with_spur = north[:20] + spur + spur[-2::-1] + north[21:]

        def fetch(waypoints, alternatives, deadline):
            if len(waypoints) == 2:
                return [polyline_route(self.highway, 6000.0)]
            if waypoints[1][0] > 40.0:
                return [polyline_route(north_with_spur, 7000.0, via_index=30)]
            return [polyline_route(self.with_spur, 6600.0, via_index=30)]

        with mock.patch("planner.services.routing._fetch_osrm", side_effect=fetch):
            routes = find_routes(self.origin, self.destination, Deadline(40))
        self.assertEqual([r.source for r in routes], ["osrm", "via-variant"])
        self.assertEqual(routes[1].coords, north)  # the north road, without the spur
        self.assertNotIn(tip, routes[1].coords)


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


NO_ROUTE = FakeResponse(400, {"code": "NoRoute", "message": "Impossible route between points"})


class NoRoadTests(SimpleTestCase):
    """Two places no road joins (Los Angeles to Honolulu): a clear 422 before any plan work starts."""

    def setUp(self):
        cache.clear()
        self.body = {
            "origin": {"label": "Los Angeles", "lat": 34.05, "lon": -118.24},
            "destination": {"label": "Honolulu", "lat": 21.31, "lon": -157.86},
            "departure": (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat(),
            "load_lb": 35_000,
            "interval_mi": 25,
        }

    def post(self, url, body):
        return self.client.post(url, json.dumps(body), content_type="application/json", HTTP_HOST="localhost")

    def test_route_check_says_there_is_no_road(self):
        with mock.patch("planner.services.http.session.get", return_value=NO_ROUTE) as get:
            response = self.post("/api/route-check", self.body)
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json(), {"error": NO_ROAD})
        self.assertEqual(get.call_count, 1)  # the answer is the same on every server: no fallback asked
        self.assertEqual(get.call_args.kwargs["params"]["overview"], "false")  # the light request

    def test_route_check_passes_when_a_road_exists(self):
        with mock.patch("planner.services.http.session.get", return_value=FakeResponse(200, {"code": "Ok", "routes": []})):
            response = self.post("/api/route-check", self.body)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"ok": True})

    def test_route_check_validates_like_plan(self):
        with mock.patch("planner.services.http.session.get") as get:
            response = self.post("/api/route-check", {**self.body, "load_lb": -1})
        self.assertEqual(response.status_code, 400)
        self.assertIn("load_lb", response.json())
        get.assert_not_called()

    @mock.patch("planner.trip_planner.get_forecast_grid")
    def test_plan_fails_fast_with_422_and_no_weather_lookup(self, get_forecast_grid):
        with mock.patch("planner.services.http.session.get", return_value=NO_ROUTE):
            response = self.post("/api/plan", self.body)
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["error"], NO_ROAD)
        get_forecast_grid.assert_not_called()

    def test_point_far_from_any_road_is_the_same_422(self):
        no_segment = FakeResponse(400, {"code": "NoSegment", "message": "Could not find a matching segment"})
        with mock.patch("planner.services.http.session.get", return_value=no_segment):
            with self.assertRaises(NoRouteError):
                find_routes((34.05, -118.24), (30.0, -140.0), Deadline(30))

    def test_other_osrm_400_still_tries_the_fallback_server(self):
        bad = FakeResponse(400, {"code": "InvalidQuery", "message": "Query string malformed"})
        with mock.patch("planner.services.http.session.get", return_value=bad) as get:
            with self.assertRaises(UpstreamError) as caught:
                find_routes((34.05, -118.24), (36.17, -115.14), Deadline(30))
        self.assertNotIsInstance(caught.exception, NoRouteError)
        self.assertEqual(get.call_count, 2)
