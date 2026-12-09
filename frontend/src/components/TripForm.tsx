import { memo, useState } from "react";
import type { PlanRequest } from "../api";
import { localInputToIso } from "../format";
import PlaceInput, { type PlaceValue } from "./PlaceInput";

const INTERVALS = [10, 25, 50] as const;
const MAX_LOAD_LB = 80_000;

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
  const [intervalMi, setIntervalMi] = useState<(typeof INTERVALS)[number]>(25);

  function submit(event: React.FormEvent) {
    event.preventDefault();
    onSubmit({
      origin: origin.place ?? origin.text.trim(),
      destination: destination.place ?? destination.text.trim(),
      departure: localInputToIso(departure),
      load_lb: Number(load),
      interval_mi: intervalMi,
    });
  }

  return (
    <form className="trip-form" onSubmit={submit}>
      <PlaceInput label="From" placeholder="City or address" value={origin} onChange={setOrigin} />
      <PlaceInput label="To" placeholder="City or address" value={destination} onChange={setDestination} />

      <div className="field-row">
        <div className="field">
          <label htmlFor="departure">Departure</label>
          <input id="departure" type="datetime-local" required value={departure}
                 onChange={(e) => onDepartureChange(e.target.value)} />
        </div>
        <div className="field">
          <label htmlFor="load">Load (lb)</label>
          <input id="load" type="number" inputMode="numeric" required min={0} max={MAX_LOAD_LB} step={500}
                 value={load} onChange={(e) => setLoad(e.target.value)} />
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

      <button type="submit" className="primary" disabled={loading || !origin.text.trim() || !destination.text.trim()}>
        {loading ? <><span className="spinner" aria-hidden /> Planning…</> : "Plan routes"}
      </button>
    </form>
  );
}

// The form does not depend on the heatmap hour, so it is skipped while the slider moves.
export default memo(TripForm);
