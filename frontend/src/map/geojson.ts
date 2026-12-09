// Turns the API response into the GeoJSON the map layers draw.
import type { FeatureCollection, LineString, Point } from "geojson";
import type { Heatmap, Place, Plan, Route } from "../api";
import { RISK_COLORS } from "../risk";

export function routesGeoJson(plan: Plan, selectedId: string): FeatureCollection<LineString> {
  return {
    type: "FeatureCollection",
    features: plan.routes.map((route) => ({
      type: "Feature",
      properties: {
        id: route.id,
        best: route.id === plan.recommendation.route_id,
        selected: route.id === selectedId,
      },
      geometry: { type: "LineString", coordinates: route.geometry },
    })),
  };
}

/** "Route A" etc., placed at the middle checkpoint of each route. */
export function routeLabelsGeoJson(plan: Plan): FeatureCollection<Point> {
  return {
    type: "FeatureCollection",
    features: plan.routes.map((route) => {
      const middle = route.checkpoints[Math.floor(route.checkpoints.length / 2)];
      return {
        type: "Feature",
        properties: { label: `Route ${route.id}`, best: route.id === plan.recommendation.route_id },
        geometry: { type: "Point", coordinates: [middle.lon, middle.lat] },
      };
    }),
  };
}

export function checkpointsGeoJson(plan: Plan, selectedId: string): FeatureCollection<Point> {
  return {
    type: "FeatureCollection",
    features: plan.routes.flatMap((route) =>
      route.checkpoints.map((cp, index) => ({
        type: "Feature",
        properties: { route: route.id, index, level: cp.level, selected: route.id === selectedId },
        geometry: { type: "Point", coordinates: [cp.lon, cp.lat] },
      })),
    ),
  };
}

export const STOP_LABELS = { break: "30-min break", rest: "10-h rest" } as const;

/** Each route's hours-of-service stops, where its truck parks. */
export function stopsGeoJson(plan: Plan, selectedId: string): FeatureCollection<Point> {
  return {
    type: "FeatureCollection",
    features: plan.routes.flatMap((route) =>
      (route.stops ?? []).map((stop, index) => ({
        type: "Feature",
        properties: { route: route.id, index, label: STOP_LABELS[stop.kind], selected: route.id === selectedId },
        geometry: { type: "Point", coordinates: [stop.lon, stop.lat] },
      })),
    ),
  };
}

export function endpointsGeoJson(plan: Plan): FeatureCollection<Point> {
  return placesGeoJson([plan.origin, plan.destination]);
}

/** Origin and destination pins, labelled with the first part of the place name. */
export function placesGeoJson(places: Place[]): FeatureCollection<Point> {
  return {
    type: "FeatureCollection",
    features: places.map((place) => ({
      type: "Feature",
      properties: { name: place.label.split(",")[0] },
      geometry: { type: "Point", coordinates: [place.lon, place.lat] },
    })),
  };
}

/**
 * The weather heatmap as a tiny image: one pixel per grid cell, row 0 to the north. The map stretches
 * it over the corridor and its GPU blends neighbouring pixels (linear resampling), so the cells melt
 * into each other instead of showing as squares. Only colours are blended: every cell's own pixel
 * keeps its exact risk colour, and the tooltip always reports a real cell.
 * One transparent pixel of padding on every side lets the corridor's outer edge fade out softly too.
 */
export interface HeatGrid {
  cols: number;
  rows: number;
  cellPixel: Int32Array; // cell index -> pixel index (row * cols + col)
  pixelCell: Int32Array; // pixel index -> cell index, or -1 outside the corridor
  west: number;
  east: number;
  north: number;
  south: number;
  /** The image's corners for MapLibre, [lon, lat]: top left, top right, bottom right, bottom left. */
  coordinates: [[number, number], [number, number], [number, number], [number, number]];
}

/** How strongly each risk level tints the map. Low gets a faint tint, so the corridor always shows. */
export const HEAT_ALPHA = [0.16, 0.4, 0.48, 0.56, 0.62] as const;

// Each level's colour as premultiplied [r, g, b, a] (0-255), for blending.
const HEAT_RGBA = RISK_COLORS.map((hex, level) => {
  const n = parseInt(hex.slice(1), 16);
  const a = HEAT_ALPHA[level];
  return [(n >> 16) * a, ((n >> 8) & 255) * a, (n & 255) * a, 255 * a];
});

export function heatGrid({ cells, lat_step, lon_step }: Pick<Heatmap, "cells" | "lat_step" | "lon_step">): HeatGrid {
  // Grid points sit on whole multiples of the steps (the API rounds them to 0.1 degrees).
  const rowsOf = cells.map((cell) => Math.round(cell.lat / lat_step));
  const colsOf = cells.map((cell) => Math.round(cell.lon / lon_step));
  const iMax = cells.length ? Math.max(...rowsOf) : 0;
  const iMin = cells.length ? Math.min(...rowsOf) : 0;
  const jMax = cells.length ? Math.max(...colsOf) : 0;
  const jMin = cells.length ? Math.min(...colsOf) : 0;
  const cols = jMax - jMin + 3;
  const rows = iMax - iMin + 3;
  const pixelCell = new Int32Array(cols * rows).fill(-1);
  const cellPixel = new Int32Array(cells.length);
  cells.forEach((_, index) => {
    const pixel = (iMax - rowsOf[index] + 1) * cols + (colsOf[index] - jMin + 1);
    cellPixel[index] = pixel;
    pixelCell[pixel] = index;
  });
  const west = (jMin - 1.5) * lon_step;
  const east = (jMax + 1.5) * lon_step;
  const north = (iMax + 1.5) * lat_step;
  const south = (iMin - 1.5) * lat_step;
  return {
    cols, rows, cellPixel, pixelCell, west, east, north, south,
    coordinates: [[west, north], [east, north], [east, south], [west, south]],
  };
}

/**
 * The image's pixels (straight RGBA, as ImageData wants) at `hour`. A whole hour gives every cell
 * its level's exact colour. While the forecast plays the hour is fractional, and each cell
 * cross-fades from this hour's colour to the next one's, so playback glides instead of jumping.
 */
export function heatPixels(grid: HeatGrid, cells: Heatmap["cells"], hour: number, out?: Uint8ClampedArray): Uint8ClampedArray {
  const pixels = out ?? new Uint8ClampedArray(grid.cols * grid.rows * 4);
  pixels.fill(0);
  cells.forEach((cell, index) => {
    const last = cell.risk.length - 1;
    const h0 = Math.max(0, Math.min(Math.floor(hour), last));
    const h1 = Math.min(h0 + 1, last);
    const t = Math.min(Math.max(hour - h0, 0), 1);
    const from = HEAT_RGBA[cell.risk[h0]];
    const to = HEAT_RGBA[cell.risk[h1]];
    const alpha = from[3] + (to[3] - from[3]) * t;
    const offset = grid.cellPixel[index] * 4;
    for (let k = 0; k < 3; k++) pixels[offset + k] = Math.round(((from[k] + (to[k] - from[k]) * t) * 255) / alpha);
    pixels[offset + 3] = Math.round(alpha);
  });
  return pixels;
}

// Web Mercator's y for a latitude: the map stretches the image linearly in this, not in latitude.
const mercatorY = (lat: number) => Math.log(Math.tan(Math.PI / 4 + (lat * Math.PI) / 360));

/** The cell whose pixel is drawn at [lon, lat], or null outside the corridor. */
export function heatCellAt(grid: HeatGrid, lon: number, lat: number): number | null {
  const u = (lon - grid.west) / (grid.east - grid.west);
  const v = (mercatorY(grid.north) - mercatorY(lat)) / (mercatorY(grid.north) - mercatorY(grid.south));
  if (!(u >= 0 && u < 1 && v >= 0 && v < 1)) return null;
  const cell = grid.pixelCell[Math.floor(v * grid.rows) * grid.cols + Math.floor(u * grid.cols)];
  return cell >= 0 ? cell : null;
}

/**
 * A route's truck timetable, for placing its truck at any moment: the checkpoints' times (ms) and
 * miles, and the road itself with the mile at each vertex, so the truck follows the road between
 * checkpoints instead of cutting straight across.
 */
export interface Track {
  id: string;
  best: boolean;
  times: number[];
  miles: number[];
  path: [number, number][]; // [lon, lat]
  pathMiles: number[]; // one per path vertex, scaled so the last equals the last checkpoint's mile
}

const EARTH_RADIUS_MI = 3958.8;

function haversineMiles([lon0, lat0]: [number, number], [lon1, lat1]: [number, number]): number {
  const rad = Math.PI / 180;
  const a = Math.sin(((lat1 - lat0) * rad) / 2) ** 2 +
    Math.cos(lat0 * rad) * Math.cos(lat1 * rad) * Math.sin(((lon1 - lon0) * rad) / 2) ** 2;
  return 2 * EARTH_RADIUS_MI * Math.asin(Math.sqrt(a));
}

export function buildTrack(id: string, best: boolean, times: number[], miles: number[], path: [number, number][]): Track {
  const pathMiles = [0];
  for (let i = 1; i < path.length; i++) pathMiles.push(pathMiles[i - 1] + haversineMiles(path[i - 1], path[i]));
  // The API measures miles with the router's own segment lengths; scale ours to match its total.
  const scale = pathMiles[pathMiles.length - 1] > 0 ? miles[miles.length - 1] / pathMiles[pathMiles.length - 1] : 0;
  return { id, best, times, miles, path, pathMiles: pathMiles.map((mile) => mile * scale) };
}

/**
 * A route's timetable: its checkpoints plus, for every hours-of-service stop, the moment the truck
 * parks and the moment it drives on, both at the stop's mile. Between two entries the truck moves at
 * an even pace, so it stands still for the stop and drives the rest of the gap at driving speed
 * (the checkpoint ETAs include the stops, so without these entries it would crawl through the gap).
 */
function timetable(route: Route): { times: number[]; miles: number[] } {
  const entries = route.checkpoints.map((cp) => [Date.parse(cp.eta), cp.mile]);
  for (const stop of route.stops ?? []) {
    const parked = Date.parse(stop.arrival);
    entries.push([parked, stop.mile], [parked + stop.duration_s * 1000, stop.mile]);
  }
  entries.sort((a, b) => a[0] - b[0]);
  return { times: entries.map(([time]) => time), miles: entries.map(([, mile]) => mile) };
}

/** Built once per plan, so the slider and the playback do not parse dates or measure the road. */
export function routeTracks(plan: Plan): Track[] {
  return plan.routes.map((route) => {
    const { times, miles } = timetable(route);
    return buildTrack(route.id, route.id === plan.recommendation.route_id, times, miles, route.geometry);
  });
}

/** The mile the truck has reached at `time`, linear in time between the timetable entries either side. */
export function mileAt(track: Track, time: number): number {
  const { times, miles } = track;
  if (time <= times[0]) return miles[0];
  for (let i = 1; i < times.length; i++) {
    if (time <= times[i]) {
      const fraction = (time - times[i - 1]) / (times[i] - times[i - 1] || 1);
      return miles[i - 1] + (miles[i] - miles[i - 1]) * fraction;
    }
  }
  return miles[miles.length - 1];
}

/** The point `mile` miles along the track's road. */
export function pointAlong(track: Track, mile: number): [number, number] {
  const { path, pathMiles } = track;
  if (mile <= pathMiles[0]) return path[0];
  if (mile >= pathMiles[pathMiles.length - 1]) return path[path.length - 1];
  let lo = 0;
  let hi = pathMiles.length - 1; // pathMiles[lo] < mile <= pathMiles[hi]
  while (hi - lo > 1) {
    const mid = (lo + hi) >> 1;
    if (pathMiles[mid] < mile) lo = mid;
    else hi = mid;
  }
  const fraction = (mile - pathMiles[lo]) / (pathMiles[hi] - pathMiles[lo] || 1);
  const [lon0, lat0] = path[lo];
  const [lon1, lat1] = path[hi];
  return [lon0 + (lon1 - lon0) * fraction, lat0 + (lat1 - lat0) * fraction];
}

/**
 * Where the truck is at `time` (ms, may fall between whole hours): at the start before departure,
 * at the end after arrival, and in between on the road at the mile its checkpoint ETAs give.
 */
export function positionAt(track: Track, time: number): [number, number] {
  return pointAlong(track, mileAt(track, time));
}

/** One point per route: its truck at `time`. */
export function trucksGeoJson(tracks: Track[], time: number): FeatureCollection<Point> {
  return {
    type: "FeatureCollection",
    features: tracks.map((track) => ({
      type: "Feature",
      properties: { id: track.id, best: track.best },
      geometry: { type: "Point", coordinates: positionAt(track, time) },
    })),
  };
}

/**
 * A gentle arc from `from` to `to` ([lon, lat]): a quadratic Bézier whose control point sits off the
 * middle of the straight line by `bow` times its length, on the north side (east for a north-south
 * trip). `steps` + 1 points, starting at `from` and ending exactly at `to`.
 */
export function arcCoordinates(from: [number, number], to: [number, number], bow = 0.18, steps = 64): [number, number][] {
  const [x0, y0] = from;
  const [x2, y2] = to;
  let [nx, ny] = [-(y2 - y0), x2 - x0]; // perpendicular to the line, same length
  if (ny < 0 || (ny === 0 && nx < 0)) [nx, ny] = [-nx, -ny];
  const x1 = (x0 + x2) / 2 + nx * bow;
  const y1 = (y0 + y2) / 2 + ny * bow;
  const points: [number, number][] = [];
  for (let i = 0; i <= steps; i++) {
    const t = i / steps;
    const a = (1 - t) * (1 - t);
    const b = 2 * (1 - t) * t;
    const c = t * t;
    points.push([a * x0 + b * x1 + c * x2, a * y0 + b * y1 + c * y2]);
  }
  return points;
}

/**
 * Which of `lines` (each a polyline in screen pixels) passes closest to `point`, for picking the
 * route under a click when the wide hit area of more than one route covers it. Undefined when empty.
 */
export function nearestLine(point: [number, number], lines: { id: string; points: [number, number][] }[]): string | undefined {
  let best: string | undefined;
  let bestDistance = Infinity;
  for (const { id, points } of lines) {
    for (let i = 0; i < points.length; i++) {
      const d = distanceToSegment(point, points[i], points[Math.min(i + 1, points.length - 1)]);
      if (d < bestDistance) [best, bestDistance] = [id, d];
    }
  }
  return best;
}

function distanceToSegment([px, py]: [number, number], [ax, ay]: [number, number], [bx, by]: [number, number]): number {
  const [dx, dy] = [bx - ax, by - ay];
  const lengthSq = dx * dx + dy * dy;
  const t = lengthSq ? Math.max(0, Math.min(1, ((px - ax) * dx + (py - ay) * dy) / lengthSq)) : 0;
  return Math.hypot(px - (ax + t * dx), py - (ay + t * dy));
}

export const EMPTY: FeatureCollection = { type: "FeatureCollection", features: [] };
