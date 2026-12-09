// Turns the API response into the GeoJSON the map layers draw.
import type { FeatureCollection, LineString, Point, Polygon } from "geojson";
import type { Place, Plan } from "../api";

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
 * One square per heatmap grid point. Built once per plan; the feature id is the
 * cell's index so the slider can recolour a cell with setFeatureState alone.
 */
export function heatCellsGeoJson(plan: Plan): FeatureCollection<Polygon> {
  const { cells, lat_step, lon_step } = plan.heatmap;
  const dLat = lat_step / 2;
  const dLon = lon_step / 2;
  return {
    type: "FeatureCollection",
    features: cells.map((cell, index) => ({
      type: "Feature",
      id: index,
      properties: {},
      geometry: {
        type: "Polygon",
        coordinates: [[
          [cell.lon - dLon, cell.lat - dLat],
          [cell.lon + dLon, cell.lat - dLat],
          [cell.lon + dLon, cell.lat + dLat],
          [cell.lon - dLon, cell.lat + dLat],
          [cell.lon - dLon, cell.lat - dLat],
        ]],
      },
    })),
  };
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

/** Built once per plan, so the slider and the playback do not parse dates or measure the road. */
export function routeTracks(plan: Plan): Track[] {
  return plan.routes.map((route) => buildTrack(
    route.id,
    route.id === plan.recommendation.route_id,
    route.checkpoints.map((cp) => Date.parse(cp.eta)),
    route.checkpoints.map((cp) => cp.mile),
    route.geometry,
  ));
}

/** The mile the truck has reached at `time`, linear in time between the checkpoints either side. */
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

export const EMPTY: FeatureCollection = { type: "FeatureCollection", features: [] };
