// Turns the API response into the GeoJSON the map layers draw.
import type { FeatureCollection, LineString, Point, Polygon } from "geojson";
import type { Plan } from "../api";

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
  return {
    type: "FeatureCollection",
    features: [plan.origin, plan.destination].map((place) => ({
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

export const EMPTY: FeatureCollection = { type: "FeatureCollection", features: [] };
