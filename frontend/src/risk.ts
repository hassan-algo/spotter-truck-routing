import type { RiskLevel } from "./api";

export const RISK_LABELS = ["Low", "Moderate", "High", "Severe", "No Travel"] as const;

// A sequential scale (green -> yellow -> orange -> red -> dark plum) that stays
// readable on the light basemap and keeps its order in greyscale.
export const RISK_COLORS = ["#2a9d5c", "#e9b949", "#f08a24", "#d62f3c", "#5b1a4a"] as const;

export function riskLabel(level: RiskLevel): string {
  return RISK_LABELS[level];
}
