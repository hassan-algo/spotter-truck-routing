"""Turning checkpoint risk into route summaries, and choosing the best route.

Miles per risk level: each checkpoint stands for the stretch of road that is
closer to it than to any other checkpoint (half way to its neighbours on each
side). That way the miles of every route add up exactly to its length, and a
route is not penalised just because it has more checkpoints.

Ranking follows the assessment's order of preference:
  1. fewest Severe miles  2. fewest High miles
  3. lowest average risk  4. shortest travel time
with one precondition: a route that crosses any No Travel weather is ranked
behind every route that does not (fewest No Travel miles first). Among routes
with no No Travel miles this is the order in the brief, with one tolerance:
averages within AVERAGE_EPSILON of the lowest (among routes tied on the miles)
count as equal, so a much slower route cannot win on a sliver of average risk
(which its extra calm miles dilute); travel time then decides. When the best
route is slower than another, its reason says by how much ("+3h 36m driving").
"""

from __future__ import annotations

from dataclasses import dataclass

from .risk import RiskLevel

# Miles and averages are compared after rounding, so that float noise
# (e.g. 12.000001 vs 12.0 miles) does not decide a recommendation.
MILES_PRECISION = 1
AVERAGE_PRECISION = 2
# Averages this close (on the 0..4 scale) are "similar": 0.1 is e.g. a tenth of the route one level higher.
AVERAGE_EPSILON = 0.1


@dataclass(frozen=True)
class RouteRiskSummary:
    route_id: str
    distance_mi: float
    duration_s: float
    miles_by_level: dict[RiskLevel, float]
    average_risk: float  # distance-weighted mean of levels, 0 (Low) .. 4 (No Travel)

    @property
    def no_travel_miles(self) -> float:
        return self.miles_by_level.get(RiskLevel.NO_TRAVEL, 0.0)

    @property
    def severe_miles(self) -> float:
        return self.miles_by_level.get(RiskLevel.SEVERE, 0.0)

    @property
    def high_miles(self) -> float:
        return self.miles_by_level.get(RiskLevel.HIGH, 0.0)


def checkpoint_coverage(checkpoint_miles: list[float], total_mi: float) -> list[float]:
    """Miles of road each checkpoint stands for (nearest-checkpoint rule)."""
    n = len(checkpoint_miles)
    if n == 0:
        return []
    if n == 1:
        return [total_mi]
    coverage = []
    for i, mile in enumerate(checkpoint_miles):
        start = 0.0 if i == 0 else (checkpoint_miles[i - 1] + mile) / 2
        end = total_mi if i == n - 1 else (mile + checkpoint_miles[i + 1]) / 2
        coverage.append(end - start)
    return coverage


def summarize_route(
    route_id: str,
    distance_mi: float,
    duration_s: float,
    checkpoints: list[tuple[float, RiskLevel]],
) -> RouteRiskSummary:
    """Summarise a route from its checkpoints, given as (mile marker, level) in route order."""
    miles = [mile for mile, _ in checkpoints]
    coverage = checkpoint_coverage(miles, distance_mi)

    miles_by_level = {level: 0.0 for level in RiskLevel}
    weighted = 0.0
    for (_, level), covered in zip(checkpoints, coverage):
        miles_by_level[level] += covered
        weighted += int(level) * covered

    average = weighted / distance_mi if distance_mi > 0 else 0.0
    return RouteRiskSummary(route_id, distance_mi, duration_s, miles_by_level, average)


# (label, getter, unit) in ranking order. Lower is better for each.
CRITERIA = (
    ("No Travel miles", lambda s: round(s.no_travel_miles, MILES_PRECISION), "mi"),
    ("Severe miles", lambda s: round(s.severe_miles, MILES_PRECISION), "mi"),
    ("High miles", lambda s: round(s.high_miles, MILES_PRECISION), "mi"),
    ("average risk", lambda s: round(s.average_risk, AVERAGE_PRECISION), ""),
    ("travel time", lambda s: round(s.duration_s), "s"),
)


def ranking_key(summary: RouteRiskSummary) -> tuple:
    return tuple(getter(summary) for _, getter, _ in CRITERIA)


def ranking_keys(summaries: list[RouteRiskSummary]) -> dict[str, tuple]:
    """Each route's ranking key, with similar averages (within AVERAGE_EPSILON of the lowest among
    routes tied on No Travel, Severe and High miles) replaced by that lowest average."""
    keys = {s.route_id: ranking_key(s) for s in summaries}
    for route_id, key in keys.items():
        lowest = min(k[3] for k in keys.values() if k[:3] == key[:3])
        if key[3] - lowest <= AVERAGE_EPSILON + 1e-9:
            keys[route_id] = key[:3] + (lowest,) + key[4:]
    return keys


@dataclass(frozen=True)
class Recommendation:
    best_route_id: str
    ranking: list[str]  # route ids, best first
    reasons: dict[str, str]  # other route id -> why the best route beat it
    warning: str | None  # set when even the best route crosses Severe or No Travel weather
    fastest_route_id: str
    extra_driving_s: int  # how much longer the best route drives than the fastest (0 if it is the fastest)


def _format(value: float, unit: str) -> str:
    if unit == "s":
        hours, minutes = divmod(round(value / 60), 60)
        return f"{hours}h {minutes:02d}m"
    if unit == "mi":
        return f"{value:g} mi"
    return f"{value:g}"


def explain(best: RouteRiskSummary, other: RouteRiskSummary, keys: dict[str, tuple] | None = None) -> str:
    """Name the first criterion on which `best` beats `other`, and the driving time it costs, if any."""
    keys = keys or {s.route_id: ranking_key(s) for s in (best, other)}
    reason = "same risk and travel time"
    for index, (label, getter, unit) in enumerate(CRITERIA):
        if keys[best.route_id][index] != keys[other.route_id][index]:
            a, b = getter(best), getter(other)
            verb = {"mi": "fewer", "": "lower", "s": "shorter"}[unit]
            reason = f"{verb} {label} ({_format(a, unit)} vs {_format(b, unit)})"
            lowest = keys[best.route_id][index]
            if label == "average risk" and lowest != a:  # the best route's own average is "similar" to the lowest
                reason = (f"{verb} {label} ({_format(a, unit)} vs {_format(b, unit)}; the lowest is "
                          f"{_format(lowest, unit)} and {_format(b, unit)} is more than {AVERAGE_EPSILON:g} above it)")
            if label == "travel time":
                average = ranking_key(best)[3], ranking_key(other)[3]
                same = "average risk" if average[0] == average[1] else \
                    f"similar average risk ({_format(average[0], '')} vs {_format(average[1], '')})"
                reason = f"Same Severe/High miles and {same}; " + reason
            break
    extra_s = round(best.duration_s) - round(other.duration_s)
    if extra_s >= 60:
        reason += f"; +{_format(extra_s, 's')} driving"
    return reason


NO_TRAVEL_WARNING = "Every option crosses No Travel weather. Do not depart at this time."
SEVERE_WARNING = "Every option crosses Severe weather. Consider a later departure."


def departure_warning(best: RouteRiskSummary) -> str | None:
    """A warning when even the best route is not safe; None when it is."""
    if round(best.no_travel_miles, MILES_PRECISION) > 0:
        return NO_TRAVEL_WARNING
    if round(best.severe_miles, MILES_PRECISION) > 0:
        return SEVERE_WARNING
    return None


def recommend(summaries: list[RouteRiskSummary]) -> Recommendation:
    if not summaries:
        raise ValueError("recommend() needs at least one route")
    keys = ranking_keys(summaries)
    # sorted() is stable, so full ties keep the routing API's own order.
    ordered = sorted(summaries, key=lambda s: keys[s.route_id])
    best = ordered[0]
    fastest = min(summaries, key=lambda s: round(s.duration_s))
    return Recommendation(
        best_route_id=best.route_id,
        ranking=[s.route_id for s in ordered],
        reasons={s.route_id: explain(best, s, keys) for s in ordered[1:]},
        warning=departure_warning(best),
        fastest_route_id=fastest.route_id,
        extra_driving_s=max(0, round(best.duration_s) - round(fastest.duration_s)),
    )
