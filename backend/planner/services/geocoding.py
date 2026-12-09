"""Place search: Photon (OpenStreetMap data, free, no key, allows type-ahead) and Open-Meteo's
geocoder, asked at the same time. Photon's answer is preferred when it comes within
PHOTON_PREFERRED_S; otherwise the first useful answer wins, so a slow Photon never holds up
the suggestions. Both are free and keyless."""

from __future__ import annotations

import hashlib
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass

from django.core.cache import cache

from .http import get_json

PHOTON_URL = "https://photon.komoot.io/api/"
PHOTON_TIMEOUT_S = 4  # Photon is sometimes very slow; past this only Open-Meteo can answer
PHOTON_PREFERRED_S = 1.0  # how long Photon's (better) answer is waited for before taking the first one
# Bias results to North America, where the truck use case lives.
NORTH_AMERICA_BBOX = "-170,14,-50,72"
CACHE_TTL_S = 24 * 3600

OPEN_METEO_GEOCODING_URL = "https://geocoding-api.open-meteo.com/v1/search"
OPEN_METEO_TIMEOUT_S = 5
NORTH_AMERICA = {"US", "CA", "MX"}
# Open-Meteo names the state in full ("Illinois"), so "Chicago, IL" needs the code mapped.
STATE_CODES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California", "CO": "Colorado",
    "CT": "Connecticut", "DE": "Delaware", "DC": "District of Columbia", "FL": "Florida", "GA": "Georgia",
    "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois", "IN": "Indiana", "IA": "Iowa", "KS": "Kansas",
    "KY": "Kentucky", "LA": "Louisiana", "ME": "Maine", "MD": "Maryland", "MA": "Massachusetts",
    "MI": "Michigan", "MN": "Minnesota", "MS": "Mississippi", "MO": "Missouri", "MT": "Montana",
    "NE": "Nebraska", "NV": "Nevada", "NH": "New Hampshire", "NJ": "New Jersey", "NM": "New Mexico",
    "NY": "New York", "NC": "North Carolina", "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma",
    "OR": "Oregon", "PA": "Pennsylvania", "RI": "Rhode Island", "SC": "South Carolina", "SD": "South Dakota",
    "TN": "Tennessee", "TX": "Texas", "UT": "Utah", "VT": "Vermont", "VA": "Virginia", "WA": "Washington",
    "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming",
}


@dataclass(frozen=True)
class Place:
    label: str
    lat: float
    lon: float


def _label(props: dict) -> str:
    parts = [props.get("name"), props.get("city") if props.get("city") != props.get("name") else None,
             props.get("state"), props.get("countrycode")]
    return ", ".join(p for p in parts if p)


def _photon(query: str, limit: int) -> list[Place]:
    data = get_json(PHOTON_URL, {"q": query, "limit": limit, "lang": "en", "bbox": NORTH_AMERICA_BBOX},
                    service="Geocoding", timeout=PHOTON_TIMEOUT_S, retry=False)
    places = []
    for feature in data.get("features", []):
        lon, lat = feature["geometry"]["coordinates"]
        places.append(Place(_label(feature.get("properties", {})), lat, lon))
    return places


def _matches(result: dict, qualifiers: list[str]) -> bool:
    """True when "IL", "Illinois", "US" or "United States" after the comma names this result's state or country."""
    names = {(result.get(k) or "").lower() for k in ("admin1", "country_code", "country")} - {""}
    wanted = {q.lower() for q in qualifiers} | {STATE_CODES[q.upper()].lower() for q in qualifiers
                                                if q.upper() in STATE_CODES}
    return bool(names & wanted)


def _open_meteo(query: str, limit: int) -> list[Place]:
    """Open-Meteo searches by name only, so "Chicago, IL" searches "Chicago" and puts Illinois first."""
    name, *qualifiers = [part.strip() for part in query.split(",")]
    qualifiers = [q for q in qualifiers if q]
    data = get_json(OPEN_METEO_GEOCODING_URL, {"name": name, "count": 20, "language": "en", "format": "json"},
                    service="Geocoding", timeout=OPEN_METEO_TIMEOUT_S)
    results = [r for r in data.get("results", []) if r.get("country_code") in NORTH_AMERICA]
    results.sort(key=lambda r: not _matches(r, qualifiers))  # stable: keeps Open-Meteo's ranking otherwise
    return [Place(", ".join(p for p in (r.get("name"), r.get("admin1"), r.get("country_code")) if p),
                  r["latitude"], r["longitude"]) for r in results[:limit]]


# Shared by all searches. Not shut down per call: a Photon search that lost the race finishes
# (or times out) in the background instead of holding up the answer.
_pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="geocode")


def _race(query: str, limit: int) -> list[Place]:
    """Both providers at once: Photon if it answers within PHOTON_PREFERRED_S, else the first
    non-empty answer, else an empty list. Raises Open-Meteo's (friendly) error if both fail."""
    photon = _pool.submit(_photon, query, limit)
    fallback = _pool.submit(_open_meteo, query, limit)
    wait([photon], timeout=PHOTON_PREFERRED_S)
    pending: set[Future] = {photon, fallback}
    while True:
        for future in (photon, fallback):  # Photon first when both are done
            if future in pending and future.done():
                pending.discard(future)
                if future.exception() is None and future.result():
                    return future.result()
        if not pending:
            break
        wait(pending, return_when=FIRST_COMPLETED)
    for future in (fallback, photon):
        if future.exception() is None:
            return []  # one of them answered, with nothing found
    raise fallback.exception()


def search_places(query: str, limit: int = 5) -> list[Place]:
    query = query.strip()
    if len(query) < 2:
        return []
    key = "geocode:" + hashlib.sha1(f"{query.lower()}|{limit}".encode()).hexdigest()
    cached = cache.get(key)
    if cached is not None:
        return cached

    places = _race(query, limit)
    cache.set(key, places, CACHE_TTL_S)
    return places
