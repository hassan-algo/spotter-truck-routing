"""Putting it together: routes -> checkpoints -> weather -> risk -> recommendation (+ heatmap).

This is the only module that combines the third-party services with the pure
domain logic. It returns plain dicts ready to be sent as JSON.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from .domain.checkpoints import Checkpoint, place_checkpoints, place_rest_stops, truck_durations
from .domain.geo import METERS_PER_MILE, simplify
from .domain.heatmap import corridor_grid, heatmap_hours
from .domain.recommendation import RouteRiskSummary, recommend, summarize_route
from .domain.risk import RiskLevel, Weather, assess
from .serializers import MAX_DAYS_AHEAD
from .services.geocoding import Place
from .services.http import Deadline, UpstreamError
from .services.routing import find_routes
from .services.weather import ForecastGrid, get_forecast_grid, nearest_hour

ROUTE_NAMES = "ABC"
PLAN_BUDGET_S = 40.0  # the whole plan must finish well inside the 60 s serverless limit
SUGGESTION_WINDOW_H = 48  # how far ahead to look for a safer departure


@dataclass(frozen=True)
class TripRequest:
    origin: Place
    destination: Place
    departure: datetime  # timezone-aware
    load_lb: float
    interval_mi: int


def _weather_at(forecasts: ForecastGrid, position, moment: datetime) -> Weather:
    weather = forecasts.at(position, moment)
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
        "driving_s": round(cp.driving_s),  # driving time only; eta also counts the breaks and rests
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


def _heatmap(grid, forecasts, start: datetime, span_h: int, load_lb: float, lat_step: float, lon_step: float) -> dict:
    """For every grid point, hourly frames (departure hour +0h .. +span_h) of risk and raw weather."""
    hours = [start + timedelta(hours=h) for h in range(span_h + 1)]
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
    return {"start": start.isoformat(), "hours": span_h, "lat_step": lat_step, "lon_step": lon_step,
            "cells": cells}


def _score(routes, all_checkpoints, forecasts, load_lb: float, shift: timedelta) -> list[RouteRiskSummary]:
    """Route summaries if the truck left `shift` later. The rest stops depend only on driving
    time, so every ETA simply moves by `shift`; positions and driving times stay the same."""
    summaries = []
    for name, route, checkpoints in zip(ROUTE_NAMES, routes, all_checkpoints):
        levels = [(cp.mile, assess(_weather_at(forecasts, cp.position, cp.eta + shift), load_lb).level)
                  for cp in checkpoints]
        summaries.append(summarize_route(name, route.distance_m / METERS_PER_MILE, checkpoints[-1].driving_s, levels))
    return summaries


def _suggest_departure(score, departure: datetime, best_now: str) -> dict:
    """The earliest later departure (in whole hours) at which the recommended route has no
    Severe or No Travel miles. `score(shift)` gives the route summaries for that delay."""
    latest = datetime.now(timezone.utc) + timedelta(days=MAX_DAYS_AHEAD)  # what the API accepts
    checked = 0
    for hours in range(1, SUGGESTION_WINDOW_H + 1):
        shift = timedelta(hours=hours)
        if departure + shift > latest:
            break
        try:
            recommendation = recommend(score(shift))
        except UpstreamError:  # past the end of the fetched forecast
            break
        checked = hours
        if recommendation.warning is None:
            return {"time": (departure + shift).isoformat(), "route_id": recommendation.best_route_id,
                    "reason": f"Route {recommendation.best_route_id} has no Severe or No Travel miles "
                              f"if you leave {hours} h later."}
    if checked == 0:  # the departure is already at the end of the 7-day forecast range
        reason = f"Route {best_now} is the least risky; later departures are past the 7-day forecast range."
    else:
        reason = f"No safe window in the next {checked} h; Route {best_now} is the least risky now."
    return {"time": None, "route_id": None, "reason": reason}


def plan_trip(request: TripRequest) -> dict:
    origin = (request.origin.lat, request.origin.lon)
    destination = (request.destination.lat, request.destination.lon)
    deadline = Deadline(PLAN_BUDGET_S)
    routes = find_routes(origin, destination, deadline)

    all_checkpoints, all_stops = [], []
    for route in routes:
        durations = truck_durations(route.segment_distances_m, route.segment_durations_s)
        all_checkpoints.append(place_checkpoints(
            route.coords, route.segment_distances_m, durations, request.interval_mi, request.departure))
        all_stops.append(place_rest_stops(route.coords, route.segment_distances_m, durations, request.departure))

    lat_step, lon_step, grid = corridor_grid([r.coords for r in routes])
    heat_start = nearest_hour(request.departure)
    last_arrival = max(cps[-1].eta for cps in all_checkpoints)
    heat_hours = heatmap_hours(heat_start, last_arrival)

    # One batched forecast lookup for every checkpoint (of every route) and every heatmap point;
    # points in the same weather grid cell share one forecast. The hours run on past the arrival
    # so that later departures can be checked too (more hours per location, not more locations).
    points = [cp.position for cps in all_checkpoints for cp in cps] + grid
    forecast_end = max(last_arrival + timedelta(hours=SUGGESTION_WINDOW_H), heat_start + timedelta(hours=heat_hours))
    forecasts = get_forecast_grid(points, heat_start, forecast_end, deadline)

    routes_json, summaries = [], []
    for name, route, checkpoints, stops in zip(ROUTE_NAMES, routes, all_checkpoints, all_stops):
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
            "stops": [{"kind": stop.kind, "mile": round(stop.mile, 2), "lat": round(stop.position[0], 5),
                       "lon": round(stop.position[1], 5), "arrival": stop.arrival.isoformat(),
                       "duration_s": stop.duration_s} for stop in stops],
            "summary": {
                "miles_by_level": [round(summary.miles_by_level[level], 1) for level in RiskLevel],
                "average_risk": round(summary.average_risk, 2),
            },
        })

    recommendation = recommend(summaries)
    suggestion = None
    if recommendation.warning:
        suggestion = _suggest_departure(
            lambda shift: _score(routes, all_checkpoints, forecasts, request.load_lb, shift),
            request.departure, recommendation.best_route_id)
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
            "fastest_route_id": recommendation.fastest_route_id,
            "extra_driving_s": recommendation.extra_driving_s,
        },
        "warning": recommendation.warning,
        "suggested_departure": suggestion,
        "heatmap": _heatmap(grid, forecasts, heat_start, heat_hours, request.load_lb, lat_step, lon_step),
        "notes": notes,
    }
