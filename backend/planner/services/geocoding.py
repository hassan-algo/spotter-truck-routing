"""Place search with Photon (OpenStreetMap data, free, no key, allows type-ahead)."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from django.core.cache import cache

from .http import get_json

PHOTON_URL = "https://photon.komoot.io/api/"
# Bias results to North America, where the truck use case lives.
NORTH_AMERICA_BBOX = "-170,14,-50,72"
CACHE_TTL_S = 24 * 3600


@dataclass(frozen=True)
class Place:
    label: str
    lat: float
    lon: float


def _label(props: dict) -> str:
    parts = [props.get("name"), props.get("city") if props.get("city") != props.get("name") else None,
             props.get("state"), props.get("countrycode")]
    return ", ".join(p for p in parts if p)


def search_places(query: str, limit: int = 5) -> list[Place]:
    query = query.strip()
    if len(query) < 2:
        return []
    key = "geocode:" + hashlib.sha1(f"{query.lower()}|{limit}".encode()).hexdigest()
    cached = cache.get(key)
    if cached is not None:
        return cached

    data = get_json(PHOTON_URL, {"q": query, "limit": limit, "lang": "en", "bbox": NORTH_AMERICA_BBOX},
                    service="Geocoding")
    places = []
    for feature in data.get("features", []):
        lon, lat = feature["geometry"]["coordinates"]
        places.append(Place(_label(feature.get("properties", {})), lat, lon))
    cache.set(key, places, CACHE_TTL_S)
    return places
