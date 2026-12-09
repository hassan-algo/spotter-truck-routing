"""Putting it together: routes -> checkpoints -> weather -> risk -> recommendation (+ heatmap).

This is the only module that combines the third-party services with the pure
domain logic. It returns plain dicts ready to be sent as JSON.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from .domain.checkpoints import Checkpoint, place_checkpoints, truck_durations
from .domain.geo import METERS_PER_MILE, simplify
from .domain.heatmap import HEATMAP_HOURS, corridor_grid
from .domain.recommendation import recommend, summarize_route
from .domain.risk import RiskLevel, Weather, assess
from .services.geocoding import Place
from .services.http import Deadline, UpstreamError
from .services.routing import find_routes
from .services.weather import get_forecasts, nearest_hour, snap

ROUTE_NAMES = "ABC"
PLAN_BUDGET_S = 40.0  # the whole plan must finish well inside the 60 s serverless limit


@dataclass(frozen=True)
class TripRequest:
    origin: Place
    destination: Place
    departure: datetime  # timezone-aware
    load_lb: float
    interval_mi: int


def _weather_at(forecasts, position, moment: datetime) -> Weather:
    weather = forecasts.get(snap(position), {}).get(nearest_hour(moment))
    if weather is None:
        raise UpstreamError("Weather forecast is not available for part of this trip")
    return weather


def _checkpoint_json(cp: Checkpoint, weather: Weather, load_lb: float) -> dict:
    risk = assess(weather, load_lb)
    return {
        "mile": round(cp.mile, 1),
        "lat": round(cp.position[0], 5),
        "lon": round(cp.position[1], 5),
        "eta": cp.eta.isoformat(),
        "wind_mph": round(weather.wind_mph, 1),
        "rain_in_hr": round(weather.rain_in_hr, 3),
        "snow_in_hr": round(weather.snow_in_hr, 3),
        "level": int(risk.level),
        "wind_level": int(risk.wind),
        "rain_level": int(risk.rain),
        "snow_level": int(risk.snow),
        "load_rule_applied": risk.load_rule_applied,
        "reasons": list(risk.reasons),
    }


def _heatmap(grid, forecasts, start: datetime, load_lb: float, lat_step: float, lon_step: float) -> dict:
    """For every grid point, 49 hourly frames (departure hour +0h .. +48h) of risk and raw weather."""
    hours = [start + timedelta(hours=h) for h in range(HEATMAP_HOURS + 1)]
    cells = []
    for point in grid:
        series = [_weather_at(forecasts, point, hour) for hour in hours]
        cells.append({
            "lat": point[0],
            "lon": point[1],
            "risk": [int(assess(w, load_lb).level) for w in series],
            "wind": [round(w.wind_mph) for w in series],
            "rain": [round(w.rain_in_hr, 2) for w in series],
            "snow": [round(w.snow_in_hr, 2) for w in series],
        })
    return {"start": start.isoformat(), "hours": HEATMAP_HOURS, "lat_step": lat_step, "lon_step": lon_step,
            "cells": cells}


def plan_trip(request: TripRequest) -> dict:
    origin = (request.origin.lat, request.origin.lon)
    destination = (request.destination.lat, request.destination.lon)
    deadline = Deadline(PLAN_BUDGET_S)
    routes = find_routes(origin, destination, deadline)

    all_checkpoints = []
    for route in routes:
        durations = truck_durations(route.segment_distances_m, route.segment_durations_s)
        all_checkpoints.append(place_checkpoints(
            route.coords, route.segment_distances_m, durations, request.interval_mi, request.departure))

    lat_step, lon_step, grid = corridor_grid([r.coords for r in routes])
    heat_start = nearest_hour(request.departure)
    last_arrival = max(cps[-1].eta for cps in all_checkpoints)

    # One batched forecast lookup for every checkpoint and every heatmap point. Snapping to the
    # 0.1 degree weather grid and using a set means each grid cell is fetched once, however many
    # checkpoints (of any route) or heatmap points fall in it.
    cells = {snap(cp.position) for cps in all_checkpoints for cp in cps} | {snap(p) for p in grid}
    forecasts = get_forecasts(cells, heat_start, max(last_arrival, heat_start + timedelta(hours=HEATMAP_HOURS)),
                              deadline)

    routes_json, summaries = [], []
    for name, route, checkpoints in zip(ROUTE_NAMES, routes, all_checkpoints):
        points = [_checkpoint_json(cp, _weather_at(forecasts, cp.position, cp.eta), request.load_lb)
                  for cp in checkpoints]
        distance_mi = route.distance_m / METERS_PER_MILE
        duration_s = checkpoints[-1].driving_s
        summary = summarize_route(name, distance_mi, duration_s,
                                  [(p["mile"], RiskLevel(p["level"])) for p in points])
        summaries.append(summary)
        routes_json.append({
            "id": name,
            "source": route.source,
            "distance_mi": round(distance_mi, 1),
            "duration_s": round(duration_s),
            "rest_stops": checkpoints[-1].rests,
            "arrival": checkpoints[-1].eta.isoformat(),
            "geometry": [[round(lon, 5), round(lat, 5)] for lat, lon in simplify(route.coords)],
            "checkpoints": points,
            "summary": {
                "miles_by_level": [round(summary.miles_by_level[level], 1) for level in RiskLevel],
                "average_risk": round(summary.average_risk, 2),
            },
        })

    recommendation = recommend(summaries)
    notes = []
    if len(routes) < 3:
        notes.append(f"Only {len(routes)} distinct route(s) exist between these places; "
                     "no reasonable third option was found.")
    if any(r.source == "via-variant" for r in routes):
        notes.append("The routing API returned fewer than 3 alternatives, so extra options were built "
                     "by routing through a point to the side of the main route.")

    return {
        "origin": vars(request.origin),
        "destination": vars(request.destination),
        "departure": request.departure.isoformat(),
        "load_lb": request.load_lb,
        "interval_mi": request.interval_mi,
        "levels": [level.label for level in RiskLevel],
        "routes": routes_json,
        "recommendation": {
            "route_id": recommendation.best_route_id,
            "ranking": recommendation.ranking,
            "reasons": recommendation.reasons,
        },
        "warning": recommendation.warning,
        "heatmap": _heatmap(grid, forecasts, heat_start, request.load_lb, lat_step, lon_step),
        "notes": notes,
    }
