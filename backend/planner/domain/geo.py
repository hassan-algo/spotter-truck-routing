"""Small geometry helpers (no external GIS dependency)."""

from __future__ import annotations

import math

EARTH_RADIUS_MI = 3958.8
METERS_PER_MILE = 1609.344

LatLon = tuple[float, float]


def haversine_mi(a: LatLon, b: LatLon) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 2 * EARTH_RADIUS_MI * math.asin(math.sqrt(h))


def interpolate(a: LatLon, b: LatLon, fraction: float) -> LatLon:
    """Linear interpolation; fine for the short segments of a road polyline."""
    return (a[0] + (b[0] - a[0]) * fraction, a[1] + (b[1] - a[1]) * fraction)


def offset_point(origin: LatLon, bearing_deg: float, distance_mi: float) -> LatLon:
    """Point `distance_mi` away from `origin` along `bearing_deg` (great circle)."""
    lat1, lon1 = math.radians(origin[0]), math.radians(origin[1])
    bearing = math.radians(bearing_deg)
    d = distance_mi / EARTH_RADIUS_MI
    lat2 = math.asin(math.sin(lat1) * math.cos(d) + math.cos(lat1) * math.sin(d) * math.cos(bearing))
    lon2 = lon1 + math.atan2(
        math.sin(bearing) * math.sin(d) * math.cos(lat1), math.cos(d) - math.sin(lat1) * math.sin(lat2)
    )
    return (math.degrees(lat2), (math.degrees(lon2) + 540) % 360 - 180)


def bearing_deg(a: LatLon, b: LatLon) -> float:
    lat1, lat2 = math.radians(a[0]), math.radians(b[0])
    dlon = math.radians(b[1] - a[1])
    y = math.sin(dlon) * math.cos(lat2)
    x = math.cos(lat1) * math.sin(lat2) - math.sin(lat1) * math.cos(lat2) * math.cos(dlon)
    return (math.degrees(math.atan2(y, x)) + 360) % 360


def decode_polyline(encoded: str, precision: int = 6) -> list[LatLon]:
    """Decode a Google-style encoded polyline (OSRM uses precision 6 with geometries=polyline6)."""
    coords, index, lat, lon = [], 0, 0, 0
    factor = 10**precision
    while index < len(encoded):
        for is_lon in (False, True):
            shift = result = 0
            while True:
                byte = ord(encoded[index]) - 63
                index += 1
                result |= (byte & 0x1F) << shift
                shift += 5
                if byte < 0x20:
                    break
            delta = ~(result >> 1) if result & 1 else result >> 1
            if is_lon:
                lon += delta
            else:
                lat += delta
        coords.append((lat / factor, lon / factor))
    return coords


def simplify(coords: list[LatLon], tolerance_deg: float = 0.0005) -> list[LatLon]:
    """Douglas-Peucker simplification (planar), used only to shrink the line sent to the map."""
    if len(coords) < 3:
        return list(coords)
    keep = [False] * len(coords)
    keep[0] = keep[-1] = True
    stack = [(0, len(coords) - 1)]
    while stack:
        start, end = stack.pop()
        (y1, x1), (y2, x2) = coords[start], coords[end]
        dx, dy = x2 - x1, y2 - y1
        length = math.hypot(dx, dy) or 1e-12
        worst, worst_i = 0.0, -1
        for i in range(start + 1, end):
            y0, x0 = coords[i]
            dist = abs(dy * x0 - dx * y0 + x2 * y1 - y2 * x1) / length
            if dist > worst:
                worst, worst_i = dist, i
        if worst > tolerance_deg:
            keep[worst_i] = True
            stack.extend(((start, worst_i), (worst_i, end)))
    return [c for c, k in zip(coords, keep) if k]


def sample_every(coords: list[LatLon], every_mi: float) -> list[LatLon]:
    """The first point, then a point roughly every `every_mi` along the line, then the last point."""
    samples, since_last = [coords[0]], 0.0
    for a, b in zip(coords, coords[1:]):
        since_last += haversine_mi(a, b)
        if since_last >= every_mi:
            samples.append(b)
            since_last = 0.0
    if samples[-1] != coords[-1]:
        samples.append(coords[-1])
    return samples
