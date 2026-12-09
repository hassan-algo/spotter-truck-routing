import { useCallback, useRef, useState } from "react";
import { planTrip, type Plan, type PlanRequest } from "./api";
import { nextHourLocalInput, toLocalInput } from "./format";
import HeatmapSlider from "./components/HeatmapSlider";
import MapView from "./components/MapView";
import RiskLegend from "./components/RiskLegend";
import RouteCards from "./components/RouteCards";
import TripForm from "./components/TripForm";

export default function App() {
  const [plan, setPlan] = useState<Plan | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState("");
  const [hour, setHour] = useState(0);
  const [departure, setDeparture] = useState(nextHourLocalInput);
  const lastRequest = useRef<PlanRequest | null>(null);
  const mapArea = useRef<HTMLElement>(null);

  // Resolves to true when the plan arrived.
  const submit = useCallback(async (request: PlanRequest): Promise<boolean> => {
    setLoading(true);
    setError(null);
    try {
      const result = await planTrip(request);
      setPlan(result);
      lastRequest.current = request; // only a plan that arrived is what "Use this time" re-plans
      setSelectedId(result.recommendation.route_id);
      setHour(0);
      // On a phone the map is below the form: bring it into view.
      if (window.matchMedia("(max-width: 860px)").matches) {
        mapArea.current?.scrollIntoView({ behavior: "smooth" });
      }
      return true;
    } catch (err) {
      setError(err instanceof Error ? err.message : "Something went wrong.");
      return false;
    } finally {
      setLoading(false);
    }
  }, []);

  // "Use this time" on a suggested departure: the same trip again, leaving later.
  // The Departure field changes only once the new plan is on screen, so the form and the map agree.
  const applyDeparture = useCallback(async (iso: string) => {
    if (!lastRequest.current) return;
    if (await submit({ ...lastRequest.current, departure: iso })) setDeparture(toLocalInput(new Date(iso)));
  }, [submit]);

  return (
    <div className="app">
      <section className="controls">
        <header className="brand">
          <span className="logo" aria-hidden />
          <div>
            <h1>Weather-Aware Truck Routing</h1>
            <p>Three routes, checked against the forecast at the truck's arrival time.</p>
          </div>
        </header>
        <TripForm loading={loading} departure={departure} onDepartureChange={setDeparture} onSubmit={submit} />
        {error && <div className="error" role="alert">{error}</div>}
      </section>

      <main className="map-area" ref={mapArea}>
        <MapView plan={plan} selectedId={selectedId} hour={hour} onSelectRoute={setSelectedId} />
        <div className="map-card">
          {plan && (
            <HeatmapSlider start={plan.heatmap.start} hours={plan.heatmap.hours} hour={hour} onChange={setHour} />
          )}
          <RiskLegend />
        </div>
        {loading && (
          <div className="map-loading" role="status">
            <span className="spinner" aria-hidden /> Finding routes and reading the forecast…
          </div>
        )}
      </main>

      <section className="results-area">
        {plan ? (
          <RouteCards plan={plan} selectedId={selectedId} loading={loading}
                      onSelect={setSelectedId} onUseDeparture={applyDeparture} />
        ) : (
          <div className="empty">
            <h2>How it works</h2>
            <ol>
              <li>Three route options come from OpenStreetMap routing.</li>
              <li>Weather is sampled every 10, 25 or 50 miles at the time the truck is expected there.</li>
              <li>Wind, rain and snow are rated with the risk table; heavy loads raise the wind risk.</li>
              <li>The recommended route has the fewest Severe and High miles, then the lowest average risk, then the shortest time.</li>
            </ol>
          </div>
        )}
      </section>
    </div>
  );
}
