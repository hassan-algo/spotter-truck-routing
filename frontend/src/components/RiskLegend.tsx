import { RISK_COLORS, RISK_LABELS } from "../risk";

export default function RiskLegend() {
  return (
    <ul className="legend" aria-label="Risk levels">
      {RISK_LABELS.map((label, level) => (
        <li key={label}><i style={{ background: RISK_COLORS[level] }} />{label}</li>
      ))}
    </ul>
  );
}
