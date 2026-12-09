"""Placing weather checkpoints along a route and estimating the truck's arrival at each.

A route arrives from the routing API as a polyline plus, per segment, the
distance and the (car) travel time. Trucks are slower than the car profile of
the public routing servers on fast roads, so each segment is capped at
MAX_TRUCK_SPEED_MPH. The ETA at a checkpoint is the departure time plus the
capped driving time up to that point, plus the hours-of-service stops taken
before it (see with_rest_stops).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta

from .geo import METERS_PER_MILE, LatLon, interpolate

MAX_TRUCK_SPEED_MPH = 65.0
ALLOWED_INTERVALS_MI = (10, 25, 50)

# Simplified US hours-of-service rules (FMCSA, property-carrying drivers).
HOUR_S = 3600
BREAK_AFTER_S = 8 * HOUR_S  # a 30-minute break once 8 hours of driving are reached
BREAK_S = 30 * 60
SHIFT_DRIVING_S = 11 * HOUR_S  # a 10-hour rest once 11 hours of driving are reached
REST_S = 10 * HOUR_S


def with_rest_stops(driving_s: float) -> tuple[float, int]:
    """(clock time, number of 10 h rests) to reach a point `driving_s` of driving into the trip.

    Each shift is up to 11 h of driving with one 30 min break after the first
    8 h, then a 10 h rest. A rest is only counted once the truck drives on, so
    a point reached after exactly 11 h needs no rest yet. Not modelled: the
    14 h on-duty window and the 70 h / 8 day cycle.
    """
    rests = max(math.ceil(driving_s / SHIFT_DRIVING_S) - 1, 0)
    driving_this_shift = driving_s - rests * SHIFT_DRIVING_S
    breaks = rests + (1 if driving_this_shift > BREAK_AFTER_S else 0)
    return driving_s + rests * REST_S + breaks * BREAK_S, rests


def truck_durations(segment_distances_m: list[float], segment_durations_s: list[float]) -> list[float]:
    """Per-segment duration, never faster than MAX_TRUCK_SPEED_MPH."""
    max_speed_mps = MAX_TRUCK_SPEED_MPH * METERS_PER_MILE / 3600
    return [max(dur, dist / max_speed_mps) for dist, dur in zip(segment_distances_m, segment_durations_s)]


@dataclass(frozen=True)
class Checkpoint:
    mile: float
    position: LatLon
    driving_s: float  # driving time from the start
    elapsed_s: float  # clock time from the start, including breaks and rests
    rests: int  # 10 h rests taken before this point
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
    Position and driving time are interpolated linearly inside a segment.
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
        driving = seg_start_s + fraction * segment_durations_s[seg]
        elapsed, rests = with_rest_stops(driving)
        checkpoints.append(
            Checkpoint(
                mile=target / METERS_PER_MILE,
                position=interpolate(coords[seg], coords[seg + 1], fraction),
                driving_s=driving,
                elapsed_s=elapsed,
                rests=rests,
                eta=departure + timedelta(seconds=elapsed),
            )
        )
    return checkpoints


@dataclass(frozen=True)
class RestStop:
    kind: str  # "break" (30 min) or "rest" (10 h)
    mile: float
    position: LatLon
    duration_s: int
    arrival: datetime  # when the truck pulls in; it drives on `duration_s` later


def place_rest_stops(
    coords: list[LatLon],
    segment_distances_m: list[float],
    segment_durations_s: list[float],
    departure: datetime,
) -> list[RestStop]:
    """Where and when the truck takes each hours-of-service stop (the ones with_rest_stops counts).

    A stop is taken at the moment the shift's driving reaches 8 h (break) or 11 h (rest), and only
    if the truck still has driving to do, so none is taken at the destination.
    """
    total_s = sum(segment_durations_s)
    due = []  # (driving time, kind, duration)
    shift_start = 0.0
    while shift_start + BREAK_AFTER_S < total_s:
        due.append((shift_start + BREAK_AFTER_S, "break", BREAK_S))
        shift_start += SHIFT_DRIVING_S
        if shift_start >= total_s:
            break
        due.append((shift_start, "rest", REST_S))

    stops = []
    seg, seg_start_m, seg_start_s = 0, 0.0, 0.0
    for driving, kind, duration in due:
        while seg < len(segment_durations_s) - 1 and seg_start_s + segment_durations_s[seg] < driving:
            seg_start_m += segment_distances_m[seg]
            seg_start_s += segment_durations_s[seg]
            seg += 1
        length = segment_durations_s[seg]
        fraction = min(max((driving - seg_start_s) / length, 0.0), 1.0) if length > 0 else 0.0
        stops.append(
            RestStop(
                kind=kind,
                mile=(seg_start_m + fraction * segment_distances_m[seg]) / METERS_PER_MILE,
                position=interpolate(coords[seg], coords[seg + 1], fraction),
                duration_s=duration,
                arrival=departure + timedelta(seconds=with_rest_stops(driving)[0]),
            )
        )
    return stops
