"""Geocoding tests with Photon and Open-Meteo replaced by fakes (no network)."""

import time
from unittest import mock

import requests
from django.core.cache import cache
from django.test import SimpleTestCase

from planner.serializers import PlaceField
from planner.services.geocoding import PHOTON_TIMEOUT_S, PHOTON_URL, search_places


class FakeResponse:
    def __init__(self, status_code, body):
        self.status_code, self.body, self.ok = status_code, body, status_code < 400

    def json(self):
        return self.body


def open_meteo(*cities):
    return FakeResponse(200, {"results": [
        {"name": name, "admin1": state, "country_code": country, "latitude": lat, "longitude": lon}
        for name, state, country, lat, lon in cities]})


SPRINGFIELDS = open_meteo(("Springfield", "Missouri", "US", 37.2, -93.3),
                          ("Springfield", "Illinois", "US", 39.8, -89.6),
                          ("Springfield", "Massachusetts", "US", 42.1, -72.6))


class GeocodingFallbackTests(SimpleTestCase):
    def setUp(self):
        cache.clear()

    def test_photon_timeout_falls_back_to_open_meteo(self):
        photon = mock.patch("planner.services.http.single_try_session.get", side_effect=requests.Timeout)
        fallback = mock.patch("planner.services.http.session.get",
                              return_value=open_meteo(("Denver", "Colorado", "US", 39.74, -104.98),
                                                      ("Denver", "Bavaria", "DE", 48.0, 11.0)))
        with photon as photon_get, fallback as fallback_get:
            response = self.client.get("/api/geocode", {"q": "Denver"})
            self.assertEqual(self.client.get("/api/geocode", {"q": "Denver"}).json(), response.json())  # cached
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), [{"label": "Denver, Colorado, US", "lat": 39.74, "lon": -104.98}])
        self.assertEqual(photon_get.call_args.args[0], PHOTON_URL)
        self.assertEqual(photon_get.call_args.kwargs["timeout"], PHOTON_TIMEOUT_S)
        self.assertEqual(fallback_get.call_args.kwargs["params"]["name"], "Denver")
        self.assertEqual(photon_get.call_count + fallback_get.call_count, 2)  # the second search came from the cache

    def test_fallback_prefers_the_state_after_the_comma(self):
        with mock.patch("planner.services.http.single_try_session.get", return_value=FakeResponse(503, {})), \
                mock.patch("planner.services.http.session.get", return_value=SPRINGFIELDS) as fallback_get:
            for typed, state in [("Springfield, IL", "Illinois"), ("springfield, massachusetts", "Massachusetts"),
                                 ("Springfield", "Missouri")]:
                with self.subTest(typed=typed):
                    cache.clear()
                    place = PlaceField().to_internal_value(typed)  # how the plan geocodes typed text
                    self.assertEqual(place.label, f"Springfield, {state}, US")
                    self.assertEqual(fallback_get.call_args.kwargs["params"]["name"], typed.split(",")[0])

    def test_friendly_error_only_when_both_fail(self):
        with mock.patch("planner.services.http.single_try_session.get", side_effect=requests.Timeout), \
                mock.patch("planner.services.http.session.get", side_effect=requests.ConnectionError):
            response = self.client.get("/api/geocode", {"q": "Chicago, IL"})
        self.assertEqual(response.status_code, 502)
        self.assertEqual(response.json(), {"error": "Could not reach the geocoding service."})


def photon(*cities, delay=0.0):
    """A fake Photon answer for `cities` ((name, state, lat, lon)), after `delay` seconds."""
    def get(*args, **kwargs):
        time.sleep(delay)
        return FakeResponse(200, {"features": [
            {"geometry": {"coordinates": [lon, lat]}, "properties": {"name": name, "state": state, "countrycode": "US"}}
            for name, state, lat, lon in cities]})
    return get


@mock.patch("planner.services.geocoding.PHOTON_PREFERRED_S", 0.2)
class GeocodingRaceTests(SimpleTestCase):
    """Photon and Open-Meteo are asked at once, so a slow Photon does not hold up the suggestions."""

    def setUp(self):
        cache.clear()

    def search(self, photon_get, open_meteo_answer):
        with mock.patch("planner.services.http.single_try_session.get", side_effect=photon_get), \
                mock.patch("planner.services.http.session.get", return_value=open_meteo_answer):
            started = time.monotonic()
            labels = [place.label for place in search_places("Denv")]
            return labels, time.monotonic() - started

    def test_a_quick_photon_answer_is_preferred(self):
        labels, _ = self.search(photon(("Denver", "Colorado", 39.7, -105.0), delay=0.05),
                                open_meteo(("Denver", "Pennsylvania", "US", 40.2, -76.1)))
        self.assertEqual(labels, ["Denver, Colorado, US"])

    def test_a_slow_photon_does_not_hold_up_the_answer(self):
        labels, took = self.search(photon(("Denver", "Colorado", 39.7, -105.0), delay=1.5),
                                   open_meteo(("Denver", "Colorado", "US", 39.74, -104.98)))
        self.assertEqual(labels, ["Denver, Colorado, US"])
        self.assertLess(took, 1.0)  # Open-Meteo's answer, without waiting out Photon

    def test_a_slow_photon_still_answers_when_open_meteo_finds_nothing(self):
        labels, _ = self.search(photon(("1600 Pennsylvania Ave", "District of Columbia", 38.9, -77.0), delay=0.4),
                                open_meteo())
        self.assertEqual(labels, ["1600 Pennsylvania Ave, District of Columbia, US"])
