import { useCallback, useMemo, useRef, useState } from "react";
import { planTrip, searchPlaces, type Place, type Plan, type PlanRequest } from "./api";
import { nextHourLocalInput, toLocalInput } from "./format";
import HeatmapSlider from "./components/HeatmapSlider";
import MapView, { type PendingTrip } from "./components/MapView";
import RiskLegend from "./components/RiskLegend";
import RouteCards from "./components/RouteCards";
import TripForm from "./components/TripForm";
import { usePlayback } from "./playback";

const HOUR_MS = 3_600_000;

export default function App() {
  const [plan, setPlan] = useState<Plan | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState("");
  const [hour, setHour] = useState(0);
  const [departure, setDeparture] = useState(nextHourLocalInput);
  const [pendingTrip, setPendingTrip] = useState<PendingTrip | null>(null);
  const lastRequest = useRef<PlanRequest | null>(null);
  const tripCount = useRef(0);
  const mapArea = useRef<HTMLElement>(null);
  // Playback stops once every truck has arrived (the slider may run on past that to 48 h).
  const playEnd = useMemo(() => {
    if (!plan) return 0;
    const lastArrival = Math.max(...plan.routes.map((route) => Date.parse(route.arrival)));
    return Math.min(Math.ceil((lastArrival - Date.parse(plan.heatmap.start)) / HOUR_MS), plan.heatmap.hours);
  }, [plan]);
  const playback = usePlayback(hour, playEnd, setHour);
  const { stop: stopPlayback } = playback;
  // Dragging the slider takes over from playback.
  const dragHour = useCallback((value: number) => {
    stopPlayback();
    setHour(Math.round(value));
  }, [stopPlayback]);

  // Resolves to true when the plan arrived. A new trip also tells the map where it goes, so the
  // map can fly there while the plan loads; a re-plan of the same trip (sameTrip) does not.
  const submit = useCallback(async (request: PlanRequest, sameTrip = false): Promise<boolean> => {
    setLoading(true);
    setError(null);
    stopPlayback();
    const lookups = new AbortController();
    if (!sameTrip) {
      const id = ++tripCount.current;
      const known = (end: Place | string) => (typeof end === "string" ? null : end);
      setPendingTrip({ id, origin: known(request.origin), destination: known(request.destination) });
      // Typed text (no suggestion picked): look the place up alongside the plan, not before it.
      // It is the same cached place search as the suggestions; no weather is read.
      for (const key of ["origin", "destination"] as const) {
        const end = request[key];
        if (typeof end !== "string") continue;
        searchPlaces(end, lookups.signal)
          .then(([place]) => {
            if (place) setPendingTrip((trip) => (trip?.id === id ? { ...trip, [key]: place } : trip));
          })
          .catch(() => {}); // only the preview needs it; the plan geocodes the text itself
      }
    }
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
      lookups.abort();
      setPendingTrip(null);
      setLoading(false);
    }
  }, [stopPlayback]);

  // "Use this time" on a suggested departure: the same trip again, leaving later.
  // The Departure field changes only once the new plan is on screen, so the form and the map agree.
  const applyDeparture = useCallback(async (iso: string) => {
    if (!lastRequest.current) return;
    if (await submit({ ...lastRequest.current, departure: iso }, true)) setDeparture(toLocalInput(new Date(iso)));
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
        <MapView plan={plan} pendingTrip={pendingTrip} selectedId={selectedId} hour={hour} onSelectRoute={setSelectedId} />
        <div className="map-card">
          {plan && (
            <HeatmapSlider start={plan.heatmap.start} hours={plan.heatmap.hours} hour={hour}
                           route={plan.routes.find((r) => r.id === selectedId)} onChange={dragHour}
                           playing={playback.playing} onPlay={playback.play} onPause={playback.pause} />
          )}
          <RiskLegend />
        </div>
        {loading && (
          <div className="map-loading" role="status">
            <span className="spinner" aria-hidden /> Checking routes and weather…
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
