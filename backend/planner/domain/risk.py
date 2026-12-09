"""Weather risk classification.

This module is a direct translation of the assessment's risk table and load
rules. It has no I/O so every rule can be unit tested in isolation.

Band boundaries: the table writes ranges like "0.10-0.25" and "0.25-0.50",
which share their end points. We read every band as "from this value up to,
but not including, the next band" (so exactly 0.25 in/hr of rain is High),
except where the table uses a strict ">" for No Travel (rain > 1.00,
snow > 3.0), where the boundary value itself stays Severe.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum


class RiskLevel(IntEnum):
    LOW = 0
    MODERATE = 1
    HIGH = 2
    SEVERE = 3
    NO_TRAVEL = 4

    @property
    def label(self) -> str:
        return self.name.replace("_", " ").title()


@dataclass(frozen=True)
class Band:
    """A value at or above `min_value` (strictly above if not inclusive) reaches `level`."""

    level: RiskLevel
    min_value: float
    inclusive: bool = True

    def reached_by(self, value: float) -> bool:
        return value >= self.min_value if self.inclusive else value > self.min_value


WIND_BANDS_MPH = (
    Band(RiskLevel.MODERATE, 25),
    Band(RiskLevel.HIGH, 35),
    Band(RiskLevel.SEVERE, 45),
    Band(RiskLevel.NO_TRAVEL, 55),
)
RAIN_BANDS_IN_HR = (
    Band(RiskLevel.MODERATE, 0.10),
    Band(RiskLevel.HIGH, 0.25),
    Band(RiskLevel.SEVERE, 0.50),
    Band(RiskLevel.NO_TRAVEL, 1.00, inclusive=False),
)
SNOW_BANDS_IN_HR = (
    Band(RiskLevel.MODERATE, 0.5),
    Band(RiskLevel.HIGH, 1.0),
    Band(RiskLevel.SEVERE, 2.0),
    Band(RiskLevel.NO_TRAVEL, 3.0, inclusive=False),
)

# Load rules (wind speed band + load weight -> level).
HEAVY_LOAD_NO_TRAVEL_LB = 30_000  # 45-54 mph and load > 30,000 lb -> No Travel
HEAVY_LOAD_SEVERE_LB = 40_000  # 35-44 mph and load > 40,000 lb -> Severe


def classify(value: float, bands: tuple[Band, ...]) -> RiskLevel:
    """Return the highest band the value reaches (Low if it reaches none)."""
    level = RiskLevel.LOW
    for band in bands:
        if band.reached_by(value):
            level = band.level
    return level


def wind_level(wind_mph: float, load_lb: float) -> tuple[RiskLevel, bool]:
    """Wind level after the load rules. The flag says whether a load rule raised it."""
    base = classify(wind_mph, WIND_BANDS_MPH)
    # >= 55 mph is already No Travel for any load via the table.
    if base == RiskLevel.SEVERE and load_lb > HEAVY_LOAD_NO_TRAVEL_LB:
        return RiskLevel.NO_TRAVEL, True
    if base == RiskLevel.HIGH and load_lb > HEAVY_LOAD_SEVERE_LB:
        return RiskLevel.SEVERE, True
    return base, False


@dataclass(frozen=True)
class Weather:
    wind_mph: float
    rain_in_hr: float
    snow_in_hr: float


@dataclass(frozen=True)
class RiskAssessment:
    level: RiskLevel
    wind: RiskLevel
    rain: RiskLevel
    snow: RiskLevel
    load_rule_applied: bool
    reasons: tuple[str, ...]


def assess(weather: Weather, load_lb: float) -> RiskAssessment:
    """Classify one checkpoint. The overall level is the worst of wind, rain and snow."""
    wind, load_rule_applied = wind_level(weather.wind_mph, load_lb)
    rain = classify(weather.rain_in_hr, RAIN_BANDS_IN_HR)
    snow = classify(weather.snow_in_hr, SNOW_BANDS_IN_HR)

    reasons = []
    if wind > RiskLevel.LOW:
        note = f" with a {load_lb:,.0f} lb load (load rule)" if load_rule_applied else ""
        reasons.append(f"Wind {weather.wind_mph:.0f} mph{note}: {wind.label}")
    if rain > RiskLevel.LOW:
        reasons.append(f"Rain {weather.rain_in_hr:.2f} in/hr: {rain.label}")
    if snow > RiskLevel.LOW:
        reasons.append(f"Snow {weather.snow_in_hr:.2f} in/hr: {snow.label}")

    return RiskAssessment(
        level=max(wind, rain, snow),
        wind=wind,
        rain=rain,
        snow=snow,
        load_rule_applied=load_rule_applied,
        reasons=tuple(reasons),
    )
