import type { Place } from "./api";

export const INTERVALS = [10, 25, 50] as const;
export type Interval = (typeof INTERVALS)[number];

export interface Example {
  slug: string; // ?trip=<slug> plans it on load
  name: string;
  origin: Place;
  destination: Place;
  load: number;
  interval: Interval;
}

const place = (label: string, lat: number, lon: number): Place => ({ label, lat, lon });

// One-click trips through corridors where wind often matters for a heavy load (I-80 across
// Wyoming; Wyoming and Montana on I-25/I-90), and one coast to coast, whose forecast runs past 48 h.
export const EXAMPLES: Example[] = [
  { slug: "cheyenne-slc", name: "Cheyenne → Salt Lake City", origin: place("Cheyenne, Wyoming, US", 41.14, -104.8202),
    destination: place("Salt Lake City, Utah, US", 40.7596, -111.8868), load: 44_000, interval: 25 },
  { slug: "denver-billings", name: "Denver → Billings", origin: place("Denver, Colorado, US", 39.7392, -104.9849),
    destination: place("Billings, Montana, US", 45.7833, -108.5007), load: 44_000, interval: 25 },
  { slug: "ny-la", name: "New York → Los Angeles", origin: place("New York, New York, US", 40.7128, -74.006),
    destination: place("Los Angeles, California, US", 34.0537, -118.2428), load: 44_000, interval: 50 },
];

const DEFAULT_SLUG = "denver-billings";

// The example to plan when the page opens: ?trip=<slug> picks one, a page without ?trip= gets
// Denver → Billings, and any other trip (e.g. ?trip=none) opens on an empty map.
export function exampleOnLoad(search: string): Example | null {
  const slug = new URLSearchParams(search).get("trip")?.trim().toLowerCase() ?? DEFAULT_SLUG;
  return EXAMPLES.find((example) => example.slug === slug) ?? null;
}
