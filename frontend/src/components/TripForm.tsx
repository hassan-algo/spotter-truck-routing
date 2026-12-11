import { memo, useEffect, useRef, useState } from "react";
import { searchPlaces, type Place, type PlanRequest } from "../api";
import { EXAMPLES, INTERVALS, exampleOnLoad, type Example, type Interval } from "../examples";
import { focusOnOpen } from "../focus";
import { localInputToIso } from "../format";
import { MAX_LOAD_LB, departureError, samePlace, validateTrip, type TripErrors } from "../validation";
import PlaceInput, { type PlaceValue } from "./PlaceInput";

interface Props {
  loading: boolean;
  // The departure lives in App, so a suggested departure can be applied from the results.
  departure: string; // datetime-local value
  onDepartureChange: (value: string) => void;
  onSubmit: (request: PlanRequest) => void;
}

function TripForm({ loading, departure, onDepartureChange, onSubmit }: Props) {
  const [origin, setOrigin] = useState<PlaceValue>({
    text: "Chicago, Illinois, US",
    place: { label: "Chicago, Illinois, US", lat: 41.8755, lon: -87.6244 },
  });
  const [destination, setDestination] = useState<PlaceValue>({
    text: "Denver, Colorado, US",
    place: { label: "Denver, Colorado, US", lat: 39.7392, lon: -104.9849 },
  });
  const [load, setLoad] = useState("44000");
  const [intervalMi, setIntervalMi] = useState<Interval>(25);
  // The clock the departure is checked against: read again on every change and every submit.
  const [now, setNow] = useState(Date.now);
  // Typed places the place search could not find (cleared when that field changes).
  const [lookupErrors, setLookupErrors] = useState<TripErrors>({});
  const [resolving, setResolving] = useState(false);
  const errors: TripErrors = { ...lookupErrors, ...validateTrip({ origin, destination, departure, load }, now) };
  const busy = loading || resolving;

  function changeOrigin(value: PlaceValue) {
    setOrigin(value);
    setLookupErrors(({ origin: _, ...rest }) => rest);
  }
  function changeDestination(value: PlaceValue) {
    setDestination(value);
    setLookupErrors(({ destination: _, ...rest }) => rest);
  }

  // Nothing is sent and the map does not move until every field is valid and both places are
  // known: typed text (no suggestion picked) is looked up here first, and the form shows what was found.
  async function submit(event: React.FormEvent) {
    event.preventDefault();
    const checkedAt = Date.now();
    setNow(checkedAt);
    if (busy || Object.keys(validateTrip({ origin, destination, departure, load }, checkedAt)).length) return;
    setResolving(true);
    const missing: TripErrors = {};
    const [from, to] = await Promise.all(([["origin", origin], ["destination", destination]] as const).map(
      async ([key, value]): Promise<Place | null> => {
        if (value.place) return value.place;
        const text = value.text.trim();
        try {
          const [place] = await searchPlaces(text);
          if (place) return place;
          missing[key] = `Could not find "${text}". Check the spelling or pick a suggestion.`;
        } catch (err) {
          missing[key] = err instanceof Error ? err.message : "The place search failed. Try again.";
        }
        return null;
      },
    ));
    setResolving(false);
    setLookupErrors(missing);
    if (from && !origin.place) setOrigin({ text: from.label, place: from });
    if (to && !destination.place) setDestination({ text: to.label, place: to });
    // Two spellings of one place: the form now shows both, and its own check says so.
    if (!from || !to || samePlace(from, to)) return;
    onSubmit({
      origin: from,
      destination: to,
      departure: localInputToIso(departure),
      load_lb: Number(load),
      interval_mi: intervalMi,
    });
  }

  // An example fills the form, so what is planned is what the form shows, and plans it
  // (unless the departure, the one field it keeps, is no longer valid).
  function tryExample(example: Example) {
    changeOrigin({ text: example.origin.label, place: example.origin });
    changeDestination({ text: example.destination.label, place: example.destination });
    setLoad(String(example.load));
    setIntervalMi(example.interval);
    const checkedAt = Date.now();
    setNow(checkedAt);
    if (departureError(departure, checkedAt)) return;
    onSubmit({
      origin: example.origin,
      destination: example.destination,
      departure: localInputToIso(departure),
      load_lb: example.load,
      interval_mi: example.interval,
    });
  }

  // The page opens on a planned trip (?trip=<slug>, Denver → Billings by default), so the map is
  // not empty. Once only, also under StrictMode's double effects in development.
  const planned = useRef(false);
  useEffect(() => {
    if (planned.current) return;
    planned.current = true;
    const example = exampleOnLoad(window.location.search);
    if (example) tryExample(example);
  }, []);

  return (
    <form className="trip-form" noValidate onSubmit={submit}>
      <PlaceInput label="From" placeholder="City or address" value={origin} onChange={changeOrigin} error={errors.origin}
                  autoFocus={focusOnOpen()} />
      <PlaceInput label="To" placeholder="City or address" value={destination} onChange={changeDestination}
                  error={errors.destination} />

      <div className="field-row">
        <div className="field">
          <label htmlFor="departure">Departure</label>
          <input id="departure" type="datetime-local" required value={departure}
                 aria-invalid={!!errors.departure} aria-describedby={errors.departure ? "departure-error" : undefined}
                 onChange={(e) => {
                   setNow(Date.now());
                   onDepartureChange(e.target.value);
                 }} />
          {errors.departure && <p id="departure-error" className="field-error">{errors.departure}</p>}
        </div>
        <div className="field">
          <label htmlFor="load">Load (lb)</label>
          <input id="load" type="number" inputMode="numeric" required min={0} max={MAX_LOAD_LB} step={500}
                 value={load} onChange={(e) => setLoad(e.target.value)}
                 aria-invalid={!!errors.load} aria-describedby={errors.load ? "load-error" : undefined} />
          {errors.load && <p id="load-error" className="field-error">{errors.load}</p>}
        </div>
      </div>

      <fieldset className="field">
        <legend>Weather checkpoint every</legend>
        <div className="segmented">
          {INTERVALS.map((miles) => (
            <label key={miles} className={intervalMi === miles ? "selected" : ""}>
              <input type="radio" name="interval" value={miles} checked={intervalMi === miles}
                     onChange={() => setIntervalMi(miles)} />
              {miles} mi
            </label>
          ))}
        </div>
      </fieldset>

      <button type="submit" className="primary" disabled={busy || Object.keys(errors).length > 0}>
        {busy ? <><span className="spinner" aria-hidden /> Planning…</> : "Plan routes"}
      </button>

      <div className="examples">
        <span>Try:</span>
        {EXAMPLES.map((example) => (
          <button key={example.name} type="button" className="chip" disabled={busy} onClick={() => tryExample(example)}>
            {example.name}
          </button>
        ))}
      </div>
    </form>
  );
}

// The form does not depend on the heatmap hour, so it is skipped while the slider moves.
export default memo(TripForm);
