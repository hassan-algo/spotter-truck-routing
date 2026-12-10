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

import math
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from django.core.cache import cache

from ..domain.geo import LatLon, bearing_deg, decode_polyline, haversine_mi, interpolate, offset_point, sample_every
from .http import Deadline, UpstreamError, get_json

OSRM_SERVERS = (
    "https://router.project-osrm.org/route/v1/driving",
    "https://routing.openstreetmap.de/routed-car/route/v1/driving",
)
WANTED_ROUTES = 3
# (max detour ratio, max overlap) tried in turn: a variant may take at most 1.5x the fastest time and share
# at most 80% of its length with a kept route; only if fewer than 3 routes pass are the limits relaxed.
LIMITS = ((1.5, 0.8), (1.8, 0.85), (2.2, 0.9))
OVERLAP_SAMPLE_MI = 5.0  # compare routes at points this far apart (less on short trips)
OVERLAP_RADIUS_MI = 1.0  # a sample point within this distance of another route "overlaps" (less on short trips)
VIA_FRACTIONS = (0.5, 0.33, 0.67)  # where along the trip the sideways points sit
VIA_OFFSETS = (0.12, 0.25, 0.4)  # how far sideways, as a share of the trip's straight-line length
VIA_OFFSET_MI = (3.0, 150.0)  # ... but at least / at most this many miles
VIA_BATCH = 3  # via requests in flight at once (light on the free public servers)
CACHE_TTL_S = 6 * 3600
VARIANT_BUDGET_S = 20.0  # no new via-point variants after this many seconds of the plan
RETRACE_MI = 0.05  # two points closer than this (about 80 m) are the same place on the road
RETRACE_WINDOW = 0.25  # look for a spur within this share of the route on each side of the via point


NO_ROAD = ("There is no road between these places (for example across the sea, or to an island "
           "with no road or ferry link). Choose two places a truck can drive between.")


class NoRouteError(UpstreamError):
    """No road connects the two places: a problem with the request, not with the routing service."""

    status_code = 422

    def __init__(self, message: str = NO_ROAD):
        super().__init__(message)


@dataclass(frozen=True)
class Route:
    coords: list[LatLon]
    segment_distances_m: list[float]
    segment_durations_s: list[float]
    source: str  # "osrm" or "via-variant"
    via_index: int | None = None  # index in coords of the via point, for via variants

    @property
    def distance_m(self) -> float:
        return sum(self.segment_distances_m)

    @property
    def duration_s(self) -> float:
        return sum(self.segment_durations_s)


def _osrm(waypoints: list[LatLon], params: dict, deadline: Deadline) -> dict:
    """OSRM's answer, from the first server that gives one. "NoRoute" / "NoSegment" (no road joins
    the points, or a point is nowhere near a road) is the same on every server, so it stops here."""
    path = ";".join(f"{lon:.5f},{lat:.5f}" for lat, lon in waypoints)
    last_error = None
    for server in OSRM_SERVERS:
        try:
            data = get_json(f"{server}/{path}", params, service="Routing", deadline=deadline, accept=(400,))
        except UpstreamError as exc:
            last_error = exc
            continue
        if data.get("code") == "Ok":
            return data
        if data.get("code") in ("NoRoute", "NoSegment"):
            raise NoRouteError()
        last_error = UpstreamError(f"Routing failed: {data.get('message') or data.get('code')}")
    raise last_error or UpstreamError("Routing failed")


def _fetch_osrm(waypoints: list[LatLon], alternatives: int, deadline: Deadline) -> list[dict]:
    key = "osrm:" + ";".join(f"{lon:.5f},{lat:.5f}" for lat, lon in waypoints) + f":{alternatives}"
    cached = cache.get(key)
    if cached is not None:
        return cached
    params = {"alternatives": alternatives, "overview": "full", "geometries": "polyline6",
              "annotations": "distance,duration", "steps": "false"}
    routes = _osrm(waypoints, params, deadline)["routes"]
    cache.set(key, routes, CACHE_TTL_S)
    return routes


def check_road(origin: LatLon, destination: LatLon, deadline: Deadline) -> None:
    """Raises NoRouteError when no road joins the two places. A light request (no geometry), so the
    app can ask it before it starts showing a trip on the map."""
    _osrm([origin, destination], {"overview": "false", "steps": "false"}, deadline)


def _to_route(raw: dict, source: str) -> Route:
    coords = decode_polyline(raw["geometry"], precision=6)
    distances = [d for leg in raw["legs"] for d in leg["annotation"]["distance"]]
    durations = [d for leg in raw["legs"] for d in leg["annotation"]["duration"]]
    if len(distances) != len(coords) - 1:
        # Defensive: rebuild per-segment values from the geometry, spreading the time evenly by distance.
        distances = [haversine_mi(a, b) * 1609.344 for a, b in zip(coords, coords[1:])]
        total = sum(distances) or 1.0
        durations = [raw["duration"] * d / total for d in distances]
    via_index = len(raw["legs"][0]["annotation"]["distance"]) if len(raw["legs"]) > 1 else None
    return Route(coords, distances, durations, source, via_index)


def overlap_ratio(candidate: Route, existing: Route, sample_mi: float = OVERLAP_SAMPLE_MI,
                  radius_mi: float = OVERLAP_RADIUS_MI) -> float:
    """Share of the candidate's sample points that lie on (near) the existing route."""
    points = sample_every(candidate.coords, sample_mi)
    # Bucket the existing route's points into ~3.5 mile grid cells so each lookup
    # only checks the 3x3 cells around it instead of the whole route.
    cell = 0.05
    buckets: dict[tuple[int, int], list[LatLon]] = {}
    for q in sample_every(existing.coords, radius_mi / 2):
        buckets.setdefault((int(q[0] // cell), int(q[1] // cell)), []).append(q)

    def is_near(p: LatLon) -> bool:
        ci, cj = int(p[0] // cell), int(p[1] // cell)
        return any(
            haversine_mi(p, q) <= radius_mi
            for di in (-1, 0, 1) for dj in (-1, 0, 1)
            for q in buckets.get((ci + di, cj + dj), ())
        )

    return sum(1 for p in points if is_near(p)) / len(points)


def is_distinct(candidate: Route, chosen: list[Route], max_overlap: float = LIMITS[0][1]) -> bool:
    # Short trips are compared at a finer scale: a 30-mile trip gets a sample every 0.75 mi, not every 5 mi.
    length_mi = (min((r.distance_m for r in chosen), default=candidate.distance_m)) / 1609.344
    sample_mi = min(OVERLAP_SAMPLE_MI, max(0.25, length_mi / 40))
    radius_mi = min(OVERLAP_RADIUS_MI, max(0.25, length_mi / 100))
    return all(overlap_ratio(candidate, other, sample_mi, radius_mi) <= max_overlap for other in chosen)


def trim_retrace(route: Route) -> Route:
    """Cut out a spur at the via point: road the route drives out on and then back along.

    OSRM must touch the via point, so when it snaps to a side road the route leaves the highway,
    reaches the point and comes back the same way. A point before the via point that the route
    passes again after it, heading the opposite way, is where the spur starts; the route is joined
    there, from the earliest such point (within RETRACE_WINDOW of the route around the via point).
    """
    v = route.via_index
    coords = route.coords
    if v is None or not 0 < v < len(coords) - 1:
        return route
    cum = [0.0]
    for a, b in zip(coords, coords[1:]):
        cum.append(cum[-1] + haversine_mi(a, b))
    window = cum[-1] * RETRACE_WINDOW

    # Points along the route after the via point, about every RETRACE_MI / 2, bucketed by ~0.1 mile cells.
    cell = 0.002
    after: dict[tuple[int, int], list[tuple[LatLon, int, float]]] = {}
    for j in range(v, len(coords) - 1):
        if cum[j] - cum[v] > window:
            break
        a, b = coords[j], coords[j + 1]
        if cum[j + 1] - cum[j] < 1e-4:
            continue
        heading = bearing_deg(a, b)
        steps = max(1, math.ceil((cum[j + 1] - cum[j]) / (RETRACE_MI / 2)))
        for step in range(steps):
            q = interpolate(a, b, step / steps)
            after.setdefault((int(q[0] // cell), int(q[1] // cell)), []).append((q, j + 1, heading))

    for i in range(v):
        if cum[v] - cum[i] > window or cum[i + 1] - cum[i] < 1e-4:
            continue
        p, heading = coords[i], bearing_deg(coords[i], coords[i + 1])
        ci, cj = int(p[0] // cell), int(p[1] // cell)
        matches = [j for di in (-1, 0, 1) for dj in (-1, 0, 1)
                   for q, j, h in after.get((ci + di, cj + dj), ())
                   if haversine_mi(p, q) <= RETRACE_MI and abs((h - heading + 180) % 360 - 180) > 135]
        if matches:
            j = max(matches)
            gap_m = haversine_mi(p, coords[j]) * 1609.344
            if gap_m < 1.0:  # the route comes back to this very point: join it there
                return Route(coords[:i] + coords[j:], route.segment_distances_m[:i] + route.segment_distances_m[j:],
                             route.segment_durations_s[:i] + route.segment_durations_s[j:], route.source)
            return Route(  # otherwise bridge the few metres between the two carriageways
                coords[:i + 1] + coords[j:],
                route.segment_distances_m[:i] + [gap_m] + route.segment_distances_m[j:],
                route.segment_durations_s[:i] + [gap_m / 25.0] + route.segment_durations_s[j:],
                route.source,
            )
    return route


def via_points(origin: LatLon, destination: LatLon) -> list[LatLon]:
    """Sideways points off the trip, on both sides, nearest offsets first (scaled to the trip's length)."""
    trip_mi = haversine_mi(origin, destination)
    heading = bearing_deg(origin, destination)
    low, high = VIA_OFFSET_MI
    points = []
    for share in VIA_OFFSETS:
        offset_mi = min(max(trip_mi * share, low), high)
        for fraction in VIA_FRACTIONS:
            along = offset_point(origin, heading, trip_mi * fraction)
            for side in (90, -90):
                points.append(offset_point(along, heading + side, offset_mi))
    return points


def _select(routes: list[Route], pool: list[Route], max_ratio: float, max_overlap: float) -> list[Route]:
    """The OSRM routes plus the fastest pooled variants that pass these limits, up to WANTED_ROUTES."""
    chosen = list(routes)
    fastest = routes[0].duration_s
    for variant in sorted(pool, key=lambda r: r.duration_s):
        if len(chosen) >= WANTED_ROUTES:
            break
        if variant.duration_s <= fastest * max_ratio and is_distinct(variant, chosen, max_overlap):
            chosen.append(variant)
    return chosen


def find_routes(origin: LatLon, destination: LatLon, deadline: Deadline) -> list[Route]:
    """Up to three distinct routes, OSRM's own first (fastest first), then via-point variants."""
    routes: list[Route] = []
    for raw in _fetch_osrm([origin, destination], alternatives=WANTED_ROUTES, deadline=deadline):
        route = _to_route(raw, "osrm")
        if is_distinct(route, routes):
            routes.append(route)
    if not routes:
        raise NoRouteError()
    if len(routes) >= WANTED_ROUTES:
        return routes[:WANTED_ROUTES]

    def fetch_variant(via: LatLon) -> Route | None:
        try:
            raw = _fetch_osrm([origin, via, destination], alternatives=0, deadline=deadline)[0]
        except (UpstreamError, IndexError):
            return None
        return trim_retrace(_to_route(raw, "via-variant"))

    # Fetch a few candidates at a time until the strict limits give enough routes (or time runs out).
    candidates = via_points(origin, destination)
    pool: list[Route] = []
    with ThreadPoolExecutor(max_workers=VIA_BATCH) as pool_exec:
        for i in range(0, len(candidates), VIA_BATCH):
            if deadline.elapsed() > VARIANT_BUDGET_S:
                break
            pool += [v for v in pool_exec.map(fetch_variant, candidates[i:i + VIA_BATCH]) if v]
            if len(_select(routes, pool, *LIMITS[0])) >= WANTED_ROUTES:
                break

    # Relax the limits step by step only while fewer than three routes pass.
    for limits in LIMITS:
        chosen = _select(routes, pool, *limits)
        if len(chosen) >= WANTED_ROUTES:
            break
    return chosen[:WANTED_ROUTES]
