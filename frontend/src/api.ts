// Types for the Django API and the two calls the app makes.

export type RiskLevel = 0 | 1 | 2 | 3 | 4; // Low, Moderate, High, Severe, No Travel

export interface Place {
  label: string;
  lat: number;
  lon: number;
}

export interface Checkpoint {
  mile: number;
  lat: number;
  lon: number;
  eta: string; // includes the hours-of-service stops before it
  driving_s: number; // driving time from the start, without the stops
  wind_mph: number;
  rain_in_hr: number;
  snow_in_hr: number;
  level: RiskLevel;
  load_rule_applied: boolean;
  reasons: string[];
}

/** An hours-of-service stop: a 30 min break after 8 h of a shift's driving, a 10 h rest after 11 h. */
export interface RestStop {
  kind: "break" | "rest";
  mile: number;
  lat: number;
  lon: number;
  arrival: string;
  duration_s: number;
}

export interface Route {
  id: string;
  source: "osrm" | "via-variant";
  distance_mi: number;
  duration_s: number; // driving time
  rest_stops: number; // 10 h rests (hours of service) included in the arrival time
  arrival: string;
  geometry: [number, number][]; // [lon, lat]
  checkpoints: Checkpoint[];
  stops: RestStop[];
  summary: {
    miles_by_level: number[]; // index = risk level
    average_risk: number;
  };
}

export interface HeatmapCell {
  lat: number;
  lon: number;
  risk: RiskLevel[]; // one value per hour, 0..48
  wind: number[];
  rain: number[];
  snow: number[];
}

export interface Heatmap {
  start: string;
  hours: number;
  lat_step: number;
  lon_step: number;
  cells: HeatmapCell[];
}

export interface SuggestedDeparture {
  time: string | null; // the earliest later departure with a safe route; null when none was found
  route_id: string | null;
  reason: string;
}

export interface Plan {
  origin: Place;
  destination: Place;
  departure: string;
  load_lb: number;
  interval_mi: number;
  routes: Route[];
  recommendation: {
    route_id: string;
    ranking: string[];
    reasons: Record<string, string>;
    fastest_route_id: string;
    extra_driving_s: number; // how much longer the recommended route drives than the fastest (0 if it is the fastest)
  };
  warning: string | null; // set when even the best route crosses Severe or No Travel weather
  suggested_departure: SuggestedDeparture | null; // only set together with `warning`
  heatmap: Heatmap;
  notes: string[];
}

export interface PlanRequest {
  origin: Place | string;
  destination: Place | string;
  departure: string; // ISO 8601 with offset
  load_lb: number;
  interval_mi: 10 | 25 | 50;
}

/** Turns a DRF error body ({field: [messages]} or {error}) into one readable line. */
function errorMessage(body: unknown, status: number): string {
  if (body && typeof body === "object") {
    const messages = Object.entries(body as Record<string, unknown>).map(([field, value]) => {
      const text = Array.isArray(value) ? value.join(" ") : String(value);
      const isGeneral = field === "error" || field === "non_field_errors" || field === "detail";
      return isGeneral ? text : `${field.replace("_", " ")}: ${text}`;
    });
    if (messages.length) return messages.join(" ");
  }
  return `The server answered with an error (${status}).`;
}

// Advice for the statuses that mean "a free provider failed, is busy or is slow". Our API
// sends its own readable message; the advice covers answers without one (e.g. the
// hosting platform's own timeout page instead of our JSON).
const BUSY_ADVICE: Record<number, string> = {
  502: "A routing, place or weather service did not answer properly. Try again in a moment.",
  503: "The free weather service is rate-limited. Wait a minute, or use a 25 or 50 mile interval.",
  504: "Planning took too long. Try again in a minute (forecasts already read are cached), or use a 25 or 50 mile interval.",
};

function hasError(body: unknown): body is { error: string } {
  return !!body && typeof body === "object" && typeof (body as { error?: unknown }).error === "string";
}

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(url, init);
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") throw err;
    throw new Error("Could not reach the server. Check your connection and try again.");
  }
  const body = await response.json().catch(() => null);
  if (!response.ok) {
    const advice = BUSY_ADVICE[response.status];
    if (advice) throw new Error(hasError(body) ? body.error : advice);
    throw new Error(errorMessage(body, response.status));
  }
  return body as T;
}

export function searchPlaces(query: string, signal?: AbortSignal): Promise<Place[]> {
  return request<Place[]>(`/api/geocode?q=${encodeURIComponent(query)}`, { signal });
}

export function planTrip(body: PlanRequest, signal?: AbortSignal): Promise<Plan> {
  return request<Plan>("/api/plan", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    signal,
  });
}

/** Resolves once a road joins the two places; rejects with the API's message (422) when none does. */
export async function checkRoad(body: PlanRequest): Promise<void> {
  await request<{ ok: true }>("/api/route-check", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}
