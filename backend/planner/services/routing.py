"""Route options from OSRM (public servers, OpenStreetMap data, free, no key).

OSRM's `alternatives` often returns fewer than three routes on long trips.
When that happens we build "via-point variants": we route through a point
pushed sideways off the middle of the main route, on each side, and keep a
variant only if it is genuinely different from the routes we already have and
not an absurd detour. If the road network still offers fewer than three
distinct routes, we return what we found and say so in the response.
Variants are skipped once VARIANT_BUDGET_S of the plan's time has passed, so
the weather lookups that follow still fit in the plan's time budget.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from django.core.cache import cache

from ..domain.geo import LatLon, bearing_deg, decode_polyline, haversine_mi, offset_point, sample_every
from .http import Deadline, UpstreamError, get_json

OSRM_SERVERS = (
    "https://router.project-osrm.org/route/v1/driving",
    "https://routing.openstreetmap.de/routed-car/route/v1/driving",
)
WANTED_ROUTES = 3
MAX_DETOUR_RATIO = 1.5  # a variant may take at most 50% longer than the fastest route
OVERLAP_SAMPLE_MI = 5.0  # compare routes at points this far apart
OVERLAP_RADIUS_MI = 1.0  # a sample point within this distance of another route "overlaps"
MAX_OVERLAP = 0.8  # a route sharing more than 80% of its length with another is a duplicate
CACHE_TTL_S = 6 * 3600
VARIANT_BUDGET_S = 20.0  # no new via-point variants after this many seconds of the plan


@dataclass(frozen=True)
class Route:
    coords: list[LatLon]
    segment_distances_m: list[float]
    segment_durations_s: list[float]
    source: str  # "osrm" or "via-variant"

    @property
    def distance_m(self) -> float:
        return sum(self.segment_distances_m)

    @property
    def duration_s(self) -> float:
        return sum(self.segment_durations_s)


def _fetch_osrm(waypoints: list[LatLon], alternatives: int, deadline: Deadline) -> list[dict]:
    path = ";".join(f"{lon:.5f},{lat:.5f}" for lat, lon in waypoints)
    key = f"osrm:{path}:{alternatives}"
    cached = cache.get(key)
    if cached is not None:
        return cached
    params = {"alternatives": alternatives, "overview": "full", "geometries": "polyline6",
              "annotations": "distance,duration", "steps": "false"}
    last_error = None
    for server in OSRM_SERVERS:
        try:
            data = get_json(f"{server}/{path}", params, service="Routing", deadline=deadline)
        except UpstreamError as exc:
            last_error = exc
            continue
        if data.get("code") == "Ok":
            cache.set(key, data["routes"], CACHE_TTL_S)
            return data["routes"]
        last_error = UpstreamError(f"Routing failed: {data.get('message') or data.get('code')}")
    raise last_error or UpstreamError("Routing failed")


def _to_route(raw: dict, source: str) -> Route:
    coords = decode_polyline(raw["geometry"], precision=6)
    distances = [d for leg in raw["legs"] for d in leg["annotation"]["distance"]]
    durations = [d for leg in raw["legs"] for d in leg["annotation"]["duration"]]
    if len(distances) != len(coords) - 1:
        # Defensive: rebuild per-segment values from the geometry, spreading the time evenly by distance.
        distances = [haversine_mi(a, b) * 1609.344 for a, b in zip(coords, coords[1:])]
        total = sum(distances) or 1.0
        durations = [raw["duration"] * d / total for d in distances]
    return Route(coords, distances, durations, source)


def overlap_ratio(candidate: Route, existing: Route) -> float:
    """Share of the candidate's sample points that lie on (near) the existing route."""
    points = sample_every(candidate.coords, OVERLAP_SAMPLE_MI)
    # Bucket the existing route's points into ~3.5 mile grid cells so each lookup
    # only checks the 3x3 cells around it instead of the whole route.
    cell = 0.05
    buckets: dict[tuple[int, int], list[LatLon]] = {}
    for q in sample_every(existing.coords, OVERLAP_RADIUS_MI / 2):
        buckets.setdefault((int(q[0] // cell), int(q[1] // cell)), []).append(q)

    def is_near(p: LatLon) -> bool:
        ci, cj = int(p[0] // cell), int(p[1] // cell)
        return any(
            haversine_mi(p, q) <= OVERLAP_RADIUS_MI
            for di in (-1, 0, 1) for dj in (-1, 0, 1)
            for q in buckets.get((ci + di, cj + dj), ())
        )

    return sum(1 for p in points if is_near(p)) / len(points)


def is_distinct(candidate: Route, chosen: list[Route]) -> bool:
    return all(overlap_ratio(candidate, other) <= MAX_OVERLAP for other in chosen)


def via_points(origin: LatLon, destination: LatLon) -> list[LatLon]:
    """Sideways points off the middle of the trip, nearest offsets first, alternating sides."""
    trip_mi = haversine_mi(origin, destination)
    heading = bearing_deg(origin, destination)
    points = []
    for fraction in (0.5, 0.33, 0.67):
        along = offset_point(origin, heading, trip_mi * fraction)
        offset_mi = min(max(trip_mi * 0.15, 15.0), 120.0)
        for side in (90, -90):
            points.append(offset_point(along, heading + side, offset_mi))
    return points


def find_routes(origin: LatLon, destination: LatLon, deadline: Deadline) -> list[Route]:
    """Up to three distinct routes, fastest first."""
    routes: list[Route] = []
    for raw in _fetch_osrm([origin, destination], alternatives=WANTED_ROUTES, deadline=deadline):
        route = _to_route(raw, "osrm")
        if is_distinct(route, routes):
            routes.append(route)
    if not routes:
        raise UpstreamError("No route found between these places")

    candidates = via_points(origin, destination)
    fastest = routes[0].duration_s

    def fetch_variant(via: LatLon) -> Route | None:
        try:
            raw = _fetch_osrm([origin, via, destination], alternatives=0, deadline=deadline)[0]
        except (UpstreamError, IndexError):
            return None
        return _to_route(raw, "via-variant")

    # Fetch two candidates at a time (light on the free public servers) until we have enough.
    with ThreadPoolExecutor(max_workers=2) as pool:
        for i in range(0, len(candidates), 2):
            if len(routes) >= WANTED_ROUTES or deadline.elapsed() > VARIANT_BUDGET_S:
                break
            for variant in pool.map(fetch_variant, candidates[i:i + 2]):
                if (variant and len(routes) < WANTED_ROUTES
                        and variant.duration_s <= fastest * MAX_DETOUR_RATIO
                        and is_distinct(variant, routes)):
                    routes.append(variant)

    return routes[:WANTED_ROUTES]
