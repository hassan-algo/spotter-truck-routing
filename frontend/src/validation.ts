// Checks the trip form before anything is sent, with the same rules as the API
// (backend/planner/serializers.py), so bad input is caught at the field, not after the map has moved.
import type { Place } from "./api";

export const MAX_LOAD_LB = 80_000;
export const MAX_DAYS_AHEAD = 7; // the forecast must still cover the trip plus the 48 h heatmap
const DAY_MS = 86_400_000;

export interface TripInput {
  origin: { text: string; place: Place | null };
  destination: { text: string; place: Place | null };
  departure: string; // datetime-local value
  load: string;
}

export type TripErrors = Partial<Record<"origin" | "destination" | "departure" | "load", string>>;

/** Two places within about 100 m of each other (the API's own test). */
export function samePlace(a: Place, b: Place): boolean {
  return Math.abs(a.lat - b.lat) < 1e-3 && Math.abs(a.lon - b.lon) < 1e-3;
}

/** What is wrong with a datetime-local departure value, if anything. Earlier minutes are the past. */
export function departureError(value: string, now: number): string | undefined {
  const departure = value ? new Date(value).getTime() : NaN;
  if (Number.isNaN(departure)) return "Enter a departure date and time.";
  if (departure < now - (now % 60_000)) return "Departure is in the past.";
  if (departure > now + MAX_DAYS_AHEAD * DAY_MS) return `Departure must be within ${MAX_DAYS_AHEAD} days (forecast range).`;
}

/** One message per field that is wrong; an empty object when the trip can be planned. */
export function validateTrip(input: TripInput, now: number): TripErrors {
  const errors: TripErrors = {};
  const origin = input.origin.text.trim();
  const destination = input.destination.text.trim();
  if (!origin) errors.origin = "Enter where the trip starts.";
  if (!destination) errors.destination = "Enter where the trip ends.";
  if (origin && destination) {
    const { place: a } = input.origin;
    const { place: b } = input.destination;
    if (a && b ? samePlace(a, b) : origin.toLowerCase() === destination.toLowerCase()) {
      errors.destination = "Pick a destination different from the start.";
    }
  }

  const departure = departureError(input.departure, now);
  if (departure) errors.departure = departure;

  const load = input.load.trim() === "" ? NaN : Number(input.load);
  if (Number.isNaN(load)) {
    errors.load = "Enter the load in lb.";
  } else if (load < 0 || load > MAX_LOAD_LB) {
    errors.load = `0 to ${MAX_LOAD_LB.toLocaleString("en-US")} lb.`;
  }
  return errors;
}
