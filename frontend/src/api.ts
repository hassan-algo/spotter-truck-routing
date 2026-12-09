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
  eta: string;
  wind_mph: number;
  rain_in_hr: number;
  snow_in_hr: number;
  level: RiskLevel;
  load_rule_applied: boolean;
  reasons: string[];
}

export interface Route {
  id: string;
  source: "osrm" | "via-variant";
  distance_mi: number;
  duration_s: number;
  arrival: string;
  geometry: [number, number][]; // [lon, lat]
  checkpoints: Checkpoint[];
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
  };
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

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(url, init);
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") throw err;
    throw new Error("Could not reach the server. Check your connection and try again.");
  }
  const body = await response.json().catch(() => null);
  if (!response.ok) throw new Error(errorMessage(body, response.status));
  return body as T;
}

export function searchPlaces(query: string, signal: AbortSignal): Promise<Place[]> {
  return request<Place[]>(`/api/geocode?q=${encodeURIComponent(query)}`, { signal });
}

export function planTrip(body: PlanRequest): Promise<Plan> {
  return request<Plan>("/api/plan", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}
