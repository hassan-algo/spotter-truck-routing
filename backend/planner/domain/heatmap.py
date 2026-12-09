"""The grid of points that makes up the weather heatmap along the trip corridor.

The corridor is every grid point within CORRIDOR_RADIUS_MI of any route. The
grid starts fine and is made coarser until it has at most MAX_CELLS points,
so a long trip costs the same number of forecast lookups as a short one.
Grid points sit on multiples of 0.1 degrees, the same grid the weather
service snaps to, so they share its cache.
"""

from __future__ import annotations

import math
from datetime import datetime

from .geo import LatLon, haversine_mi, sample_every

CORRIDOR_RADIUS_MI = 40.0
MAX_CELLS = 120
SPACINGS_DEG = (0.2, 0.3, 0.4, 0.5, 0.6, 0.8, 1.0, 1.5, 2.0)
HEATMAP_HOURS = 48  # at least this many hours; more when a trip arrives later


def heatmap_hours(start: datetime, last_arrival: datetime) -> int:
    """How many hours the heatmap (and so the forecast slider) spans from `start`: HEATMAP_HOURS, or
    on to the hour after the last arrival, so at the slider's end every truck is at its destination."""
    return max(HEATMAP_HOURS, math.ceil((last_arrival - start).total_seconds() / 3600))


def _grid(routes: list[list[LatLon]], lat_step: float, lon_step: float) -> list[LatLon]:
    radius_lat = CORRIDOR_RADIUS_MI / 69.0
    cells: set[tuple[int, int]] = set()
    for coords in routes:
        for lat, lon in sample_every(coords, every_mi=min(lat_step * 69 / 2, 20.0)):
            radius_lon = radius_lat / max(math.cos(math.radians(lat)), 0.2)
            for i in range(math.floor((lat - radius_lat) / lat_step), math.ceil((lat + radius_lat) / lat_step) + 1):
                for j in range(math.floor((lon - radius_lon) / lon_step), math.ceil((lon + radius_lon) / lon_step) + 1):
                    if (i, j) not in cells and haversine_mi((lat, lon), (i * lat_step, j * lon_step)) <= CORRIDOR_RADIUS_MI:
                        cells.add((i, j))
    return sorted((round(i * lat_step, 1), round(j * lon_step, 1)) for i, j in cells)


def corridor_grid(routes: list[list[LatLon]]) -> tuple[float, float, list[LatLon]]:
    """(lat_step, lon_step, grid points) covering the corridor with at most MAX_CELLS points."""
    mean_lat = sum(c[0] for r in routes for c in r) / sum(len(r) for r in routes)
    points: list[LatLon] = []
    lat_step = lon_step = SPACINGS_DEG[0]
    for lat_step in SPACINGS_DEG:
        # Keep cells roughly square on the ground: a degree of longitude shrinks with latitude.
        lon_step = max(round(lat_step / math.cos(math.radians(mean_lat)), 1), 0.1)
        points = _grid(routes, lat_step, lon_step)
        if len(points) <= MAX_CELLS:
            break
    return lat_step, lon_step, points
