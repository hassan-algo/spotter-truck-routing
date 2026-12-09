import { memo } from "react";
import type { Plan, Route } from "../api";
import { formatDuration, formatMiles, formatTime } from "../format";
import { RISK_COLORS, RISK_LABELS } from "../risk";
import RiskBar from "./RiskBar";

interface Props {
  plan: Plan;
  selectedId: string;
  loading: boolean;
  onSelect: (routeId: string) => void;
  onUseDeparture: (iso: string) => void;
}

/** The no-safe-route warning, with the earliest safe later departure (or why there is none). */
function WarningBanner({ plan, noTravel, loading, onUseDeparture }: {
  plan: Plan;
  noTravel: boolean;
  loading: boolean;
  onUseDeparture: (iso: string) => void;
}) {
  const suggestion = plan.suggested_departure;
  const time = suggestion?.time;
  return (
    <div className={`warning-banner${noTravel ? " no-travel" : ""}`} role="alert">
      <p>{plan.warning}</p>
      {suggestion && (
        <div className="suggestion">
          {time ? (
            <>
              <span>
                No safe route at {formatTime(plan.departure)}. Leave
                at <strong>{formatTime(time)}</strong> instead: Route {suggestion.route_id}.
              </span>
              <button type="button" disabled={loading} onClick={() => onUseDeparture(time)}>Use this time</button>
            </>
          ) : (
            <span>{suggestion.reason}</span>
          )}
        </div>
      )}
    </div>
  );
}

function RouteCard({ route, plan, selected, onSelect }: {
  route: Route;
  plan: Plan;
  selected: boolean;
  onSelect: (routeId: string) => void;
}) {
  const { route_id: bestId, reasons, fastest_route_id: fastestId, extra_driving_s: extraS } = plan.recommendation;
  const isBest = route.id === bestId;
  const miles = route.summary.miles_by_level;

  return (
    <li>
      <button type="button" className={`route-card${selected ? " selected" : ""}${isBest ? " best" : ""}`}
              aria-pressed={selected} onClick={() => onSelect(route.id)}>
        <span className="route-card-head">
          <span className="route-name">Route {route.id}</span>
          {/* When every option crosses Severe or No Travel weather, the best one is only the least bad. */}
          {isBest && <span className={`badge${plan.warning ? " warn" : ""}`}>{plan.warning ? "Least risky" : "Recommended"}</span>}
        </span>
        <span className="route-stats">
          <span><strong>{formatMiles(route.distance_mi)}</strong>distance</span>
          <span><strong>{formatDuration(route.duration_s)}</strong>driving</span>
          <span>
            <strong>{formatTime(route.arrival)}</strong>
            {route.rest_stops > 0 ? `arrival, incl. ${route.rest_stops} × 10 h rest` : "arrival"}
          </span>
        </span>
        {/* Its own line: in the narrow driving column it wrapped over three lines. */}
        {isBest && extraS > 0 && (
          <span className="time-cost">+{formatDuration(extraS)} driving vs Route {fastestId}, the fastest</span>
        )}
        <RiskBar milesByLevel={miles} />
        <span className="risk-breakdown">
          {miles.map((m, level) => m > 0 && (
            <span key={level}>
              <i style={{ background: RISK_COLORS[level] }} />
              {RISK_LABELS[level]} {Math.round(m)} mi
            </span>
          ))}
          <span className="muted">avg risk {route.summary.average_risk.toFixed(2)} / 4</span>
        </span>
        <span className="route-reason">
          {isBest
            ? plan.recommendation.ranking.length > 1
              ? plan.recommendation.ranking.slice(1).map((id) => (
                  <span key={id}>vs Route {id}: {reasons[id]}</span>
                ))
              : <span>The only route found.</span>
            : <span>Route {bestId} is preferred: {reasons[route.id]}</span>}
        </span>
      </button>
    </li>
  );
}

function RouteCards({ plan, selectedId, loading, onSelect, onUseDeparture }: Props) {
  // Show the routes in recommendation order, best first.
  const byId = new Map(plan.routes.map((r) => [r.id, r]));
  const ordered = plan.recommendation.ranking.map((id) => byId.get(id)!);
  const bestCrossesNoTravel = byId.get(plan.recommendation.route_id)!.summary.miles_by_level[4] > 0;

  return (
    <section className="results" aria-label="Route options">
      {plan.warning && (
        <WarningBanner plan={plan} noTravel={bestCrossesNoTravel} loading={loading} onUseDeparture={onUseDeparture} />
      )}
      <h2>Route options</h2>
      <p className="hint">
        Ranked by fewest No Travel, Severe and High miles, then lowest average risk (within 0.1 counts as equal), then shortest time.
      </p>
      <ol className="route-list">
        {ordered.map((route) => (
          <RouteCard key={route.id} route={route} plan={plan} selected={route.id === selectedId} onSelect={onSelect} />
        ))}
      </ol>
      {plan.notes.map((note) => (
        <p key={note} className="note">{note}</p>
      ))}
    </section>
  );
}

// Skipped while the heatmap slider moves: its props do not change.
export default memo(RouteCards);
