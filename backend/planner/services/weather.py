"""Hourly forecasts from Open-Meteo (free, no key).

Locations are snapped to a 0.1 degree grid (about 7 miles). Nearby
checkpoints and heatmap cells then share one forecast, which keeps the
number of API calls down and makes the cache effective. Many locations go in
one request (Open-Meteo accepts comma-separated coordinates), and each
location's forecast is cached per UTC day for 30 minutes.

Open-Meteo's free tier allows 600 locations a minute. So that one plan never
needs more than MAX_LOCATIONS of them, a long trip uses a coarser grid
(0.2, 0.3 ... degrees): neighbouring checkpoints then share one forecast,
while the checkpoints themselves stay where the user asked. If the provider
still says "too many requests" (e.g. several plans in one minute), the answer
is a clear "rate-limited" error, and every chunk that did arrive stays cached.

Units: wind_speed_10m in mph; rain, showers and snowfall in inches for the
hour (so in/hr). Rain risk uses rain + showers (liquid precipitation); snow
risk uses snowfall depth.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

from django.core.cache import cache

from ..domain.geo import LatLon
from ..domain.risk import Weather
from .http import Deadline, RateLimitedError, get_json

OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
CELL_DEG = 0.1
GRID_SIZES_DEG = (0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.8, 1.0)  # multiples of 0.1, so cache keys stay exact
MAX_LOCATIONS = 280  # per plan: two plans in one minute ("Use this time" re-plans at once) fit under the free tier's 600 a minute
LOCATIONS_PER_REQUEST = 100
CACHE_TTL_S = 30 * 60
RATE_LIMITED = "Weather provider is rate-limited; wait a minute or use 25/50 mi."

Cell = tuple[float, float]
DaySeries = list[Weather]  # 24 entries, one per UTC hour


def snap(point: LatLon, size: float = CELL_DEG) -> Cell:
    """The centre of the grid cell (of `size` degrees) that holds `point`."""
    return (round(round(point[0] / size) * size, 1), round(round(point[1] / size) * size, 1))


def grid_size(points: list[LatLon]) -> float:
    """The finest grid on which these points need at most MAX_LOCATIONS forecasts."""
    for size in GRID_SIZES_DEG:
        if len({snap(p, size) for p in points}) <= MAX_LOCATIONS:
            return size
    return GRID_SIZES_DEG[-1]


@dataclass(frozen=True)
class ForecastGrid:
    """Hourly forecasts for every cell of a grid of `cell_deg` degrees."""

    cell_deg: float
    by_cell: dict[Cell, dict[datetime, Weather]]

    def at(self, point: LatLon, moment: datetime) -> Weather | None:
        return self.by_cell.get(snap(point, self.cell_deg), {}).get(nearest_hour(moment))


def nearest_hour(moment: datetime) -> datetime:
    moment = moment.astimezone(timezone.utc)
    return (moment + timedelta(minutes=30)).replace(minute=0, second=0, microsecond=0)


def _cache_key(cell: Cell, day: date) -> str:
    return f"wx:{cell[0]:.1f}:{cell[1]:.1f}:{day.isoformat()}"


def _days(start: date, end: date) -> list[date]:
    return [start + timedelta(days=i) for i in range((end - start).days + 1)]


def _parse(location: dict, days: list[date]) -> dict[date, DaySeries]:
    hourly = location["hourly"]

    def value(name: str, i: int) -> float:
        v = hourly[name][i]
        return float(v) if v is not None else 0.0  # occasional gaps in the model output

    by_day: dict[date, DaySeries] = {day: [] for day in days}
    for i, stamp in enumerate(hourly["time"]):
        by_day[date.fromisoformat(stamp[:10])].append(Weather(
            wind_mph=value("wind_speed_10m", i),
            rain_in_hr=value("rain", i) + value("showers", i),
            snow_in_hr=value("snowfall", i),
        ))
    return by_day


def _fetch_chunk(cells: list[Cell], days: list[date], deadline: Deadline) -> dict[Cell, dict[date, DaySeries]]:
    params = {
        "latitude": ",".join(f"{c[0]:.1f}" for c in cells),
        "longitude": ",".join(f"{c[1]:.1f}" for c in cells),
        "hourly": "wind_speed_10m,rain,showers,snowfall",
        "wind_speed_unit": "mph",
        "precipitation_unit": "inch",
        "timezone": "GMT",
        "start_date": days[0].isoformat(),
        "end_date": days[-1].isoformat(),
    }
    try:
        data = get_json(OPEN_METEO_URL, params, service="Weather", deadline=deadline)
    except RateLimitedError as exc:
        raise RateLimitedError(RATE_LIMITED) from exc
    locations = data if isinstance(data, list) else [data]
    return {cell: _parse(location, days) for cell, location in zip(cells, locations)}


def get_forecasts(cells: set[Cell], start: datetime, end: datetime,
                  deadline: Deadline) -> dict[Cell, dict[datetime, Weather]]:
    """Hourly weather for every cell between `start` and `end` (inclusive, UTC hours)."""
    start, end = nearest_hour(start), nearest_hour(end)
    days = _days(start.date(), end.date())

    series: dict[Cell, dict[date, DaySeries]] = {}
    missing = []
    for cell in cells:
        cached = cache.get_many([_cache_key(cell, d) for d in days])
        if len(cached) == len(days):
            series[cell] = {d: cached[_cache_key(cell, d)] for d in days}
        else:
            missing.append(cell)

    chunks = [missing[i:i + LOCATIONS_PER_REQUEST] for i in range(0, len(missing), LOCATIONS_PER_REQUEST)]
    error = None
    with ThreadPoolExecutor(max_workers=3) as pool:
        futures = [pool.submit(_fetch_chunk, chunk, days, deadline) for chunk in chunks]
        for future in as_completed(futures):
            try:
                fetched = future.result()
            except Exception as exc:  # keep caching the chunks that did arrive, then report the first error
                error = error or exc
                continue
            for cell, by_day in fetched.items():
                series[cell] = by_day
                cache.set_many({_cache_key(cell, d): s for d, s in by_day.items()}, CACHE_TTL_S)
    if error:
        raise error

    result = {}
    for cell, by_day in series.items():
        hours = {}
        for day, day_series in by_day.items():
            for hour, weather in enumerate(day_series):
                moment = datetime(day.year, day.month, day.day, hour, tzinfo=timezone.utc)
                if start <= moment <= end:
                    hours[moment] = weather
        result[cell] = hours
    return result


def get_forecast_grid(points: list[LatLon], start: datetime, end: datetime, deadline: Deadline) -> ForecastGrid:
    """Forecasts for all `points` (checkpoints and heatmap points), each cell fetched once."""
    size = grid_size(points)
    return ForecastGrid(size, get_forecasts({snap(p, size) for p in points}, start, end, deadline))
