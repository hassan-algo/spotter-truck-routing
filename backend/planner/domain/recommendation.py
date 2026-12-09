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
with no No Travel miles this is exactly the order in the brief.
"""

from __future__ import annotations

from dataclasses import dataclass

from .risk import RiskLevel

# Miles and averages are compared after rounding, so that float noise
# (e.g. 12.000001 vs 12.0 miles) does not decide a recommendation.
MILES_PRECISION = 1
AVERAGE_PRECISION = 2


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


@dataclass(frozen=True)
class Recommendation:
    best_route_id: str
    ranking: list[str]  # route ids, best first
    reasons: dict[str, str]  # other route id -> why the best route beat it
    warning: str | None  # set when even the best route crosses Severe or No Travel weather


def _format(value: float, unit: str) -> str:
    if unit == "s":
        hours, minutes = divmod(round(value / 60), 60)
        return f"{hours}h {minutes:02d}m"
    if unit == "mi":
        return f"{value:g} mi"
    return f"{value:g}"


def explain(best: RouteRiskSummary, other: RouteRiskSummary) -> str:
    """Name the first criterion on which `best` beats `other`."""
    for label, getter, unit in CRITERIA:
        a, b = getter(best), getter(other)
        if a != b:
            verb = {"mi": "fewer", "": "lower", "s": "shorter"}[unit]
            reason = f"{verb} {label} ({_format(a, unit)} vs {_format(b, unit)})"
            if label == "travel time":
                reason = "Same Severe/High miles and average risk; " + reason
            return reason
    return "same risk and travel time"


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
    # sorted() is stable, so full ties keep the routing API's own order.
    ordered = sorted(summaries, key=ranking_key)
    best = ordered[0]
    return Recommendation(
        best_route_id=best.route_id,
        ranking=[s.route_id for s in ordered],
        reasons={s.route_id: explain(best, s) for s in ordered[1:]},
        warning=departure_warning(best),
    )
