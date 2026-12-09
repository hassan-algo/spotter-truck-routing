import { RISK_COLORS, RISK_LABELS } from "../risk";

/** A stacked bar of a route's miles at each risk level. */
export default function RiskBar({ milesByLevel }: { milesByLevel: number[] }) {
  const total = milesByLevel.reduce((sum, miles) => sum + miles, 0) || 1;
  const description = milesByLevel
    .map((miles, level) => (miles > 0 ? `${RISK_LABELS[level]} ${Math.round(miles)} mi` : null))
    .filter(Boolean)
    .join(", ");

  return (
    <div className="risk-bar" role="img" aria-label={`Miles by risk: ${description}`}>
      {milesByLevel.map((miles, level) =>
        miles > 0 ? (
          <span key={level} title={`${RISK_LABELS[level]}: ${Math.round(miles)} mi`}
                style={{ width: `${(miles / total) * 100}%`, background: RISK_COLORS[level] }} />
        ) : null,
      )}
    </div>
  );
}
