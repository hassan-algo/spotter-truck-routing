"""Placing weather checkpoints along a route and estimating the truck's arrival at each.

A route arrives from the routing API as a polyline plus, per segment, the
distance and the (car) travel time. Trucks are slower than the car profile of
the public routing servers on fast roads, so each segment is capped at
MAX_TRUCK_SPEED_MPH. The ETA at a checkpoint is the departure time plus the
capped driving time up to that point.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from .geo import METERS_PER_MILE, LatLon, interpolate

MAX_TRUCK_SPEED_MPH = 65.0
ALLOWED_INTERVALS_MI = (10, 25, 50)


def truck_durations(segment_distances_m: list[float], segment_durations_s: list[float]) -> list[float]:
    """Per-segment duration, never faster than MAX_TRUCK_SPEED_MPH."""
    max_speed_mps = MAX_TRUCK_SPEED_MPH * METERS_PER_MILE / 3600
    return [max(dur, dist / max_speed_mps) for dist, dur in zip(segment_distances_m, segment_durations_s)]


@dataclass(frozen=True)
class Checkpoint:
    mile: float
    position: LatLon
    elapsed_s: float
    eta: datetime


def place_checkpoints(
    coords: list[LatLon],
    segment_distances_m: list[float],
    segment_durations_s: list[float],
    interval_mi: float,
    departure: datetime,
) -> list[Checkpoint]:
    """Checkpoints at mile 0, every `interval_mi`, and at the destination.

    `segment_*` lists have one entry per polyline segment (len(coords) - 1).
    Position and elapsed time are interpolated linearly inside a segment.
    """
    if len(coords) < 2 or len(segment_distances_m) != len(coords) - 1:
        raise ValueError("need a polyline and one distance per segment")
    if interval_mi <= 0:
        raise ValueError("interval must be positive")

    total_m = sum(segment_distances_m)
    interval_m = interval_mi * METERS_PER_MILE
    targets = [i * interval_m for i in range(int(total_m // interval_m) + 1)]
    if total_m - targets[-1] > 1e-6:
        targets.append(total_m)

    checkpoints = []
    seg, seg_start_m, seg_start_s = 0, 0.0, 0.0
    for target in targets:
        # Advance to the segment that contains this distance.
        while seg < len(segment_distances_m) - 1 and seg_start_m + segment_distances_m[seg] < target:
            seg_start_m += segment_distances_m[seg]
            seg_start_s += segment_durations_s[seg]
            seg += 1
        length = segment_distances_m[seg]
        fraction = min(max((target - seg_start_m) / length, 0.0), 1.0) if length > 0 else 0.0
        elapsed = seg_start_s + fraction * segment_durations_s[seg]
        checkpoints.append(
            Checkpoint(
                mile=target / METERS_PER_MILE,
                position=interpolate(coords[seg], coords[seg + 1], fraction),
                elapsed_s=elapsed,
                eta=departure + timedelta(seconds=elapsed),
            )
        )
    return checkpoints
