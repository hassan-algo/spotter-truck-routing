import { useEffect, useMemo, useRef, useState } from "react";
import maplibregl, { type GeoJSONSource, type LngLatBoundsLike } from "maplibre-gl";
import type { Point } from "geojson";
import type { Plan } from "../api";
import { escapeHtml, formatTime } from "../format";
import {
  EMPTY, checkpointsGeoJson, endpointsGeoJson, heatCellsGeoJson, routeLabelsGeoJson, routesGeoJson, routeTracks,
  trucksGeoJson,
} from "../map/geojson";
import { RISK_COLORS, RISK_LABELS } from "../risk";

const BASEMAP = "https://tiles.openfreemap.org/styles/positron";
const FONT = ["Noto Sans Bold"];
const BRAND = "#0b4f63";
const ALT_ROUTE = "#7b8794";
const HOUR_MS = 3_600_000;

// Paint expression: pick a colour by risk level (0-4) read from `value`.
const byLevel = (value: maplibregl.ExpressionSpecification) =>
  ["match", value, 0, RISK_COLORS[0], 1, RISK_COLORS[1], 2, RISK_COLORS[2], 3, RISK_COLORS[3], RISK_COLORS[4]] as
    maplibregl.ExpressionSpecification;

interface Props {
  plan: Plan | null;
  selectedId: string;
  hour: number;
  onSelectRoute: (routeId: string) => void;
}

function addLayers(map: maplibregl.Map) {
  for (const id of ["heat", "routes", "route-labels", "checkpoints", "endpoints", "trucks"]) {
    map.addSource(id, { type: "geojson", data: EMPTY });
  }
  // The heatmap sits under the basemap's place names so they stay readable.
  const firstLabel = map.getStyle().layers.find((layer) => layer.type === "symbol")?.id;
  const heatRisk: maplibregl.ExpressionSpecification = ["coalesce", ["feature-state", "risk"], 0];
  map.addLayer({
    id: "heat",
    type: "fill",
    source: "heat",
    paint: {
      "fill-color": byLevel(heatRisk),
      // Low cells are fully transparent, so only weather that matters shows on the map.
      "fill-opacity": ["match", heatRisk, 0, 0, 1, 0.38, 2, 0.46, 3, 0.54, 0.6],
      "fill-antialias": false,
    },
  }, firstLabel);

  const selected: maplibregl.ExpressionSpecification = ["get", "selected"];
  map.addLayer({
    id: "route-casing",
    type: "line",
    source: "routes",
    layout: { "line-join": "round", "line-cap": "round", "line-sort-key": ["case", selected, 1, 0] },
    paint: { "line-color": "#ffffff", "line-width": ["case", selected, 9, 6] },
  });
  map.addLayer({
    id: "route-line",
    type: "line",
    source: "routes",
    layout: { "line-join": "round", "line-cap": "round", "line-sort-key": ["case", selected, 1, 0] },
    paint: {
      "line-color": ["case", ["get", "best"], BRAND, ALT_ROUTE],
      "line-width": ["case", selected, 5, 3],
      "line-opacity": ["case", selected, 1, 0.8],
    },
  });
  map.addLayer({
    id: "route-label",
    type: "symbol",
    source: "route-labels",
    layout: {
      "text-field": ["get", "label"],
      "text-font": FONT,
      "text-size": 12,
      "text-offset": [0, -1.3],
      "text-allow-overlap": true,
    },
    paint: {
      "text-color": ["case", ["get", "best"], BRAND, "#4a5563"],
      "text-halo-color": "#ffffff",
      "text-halo-width": 2,
    },
  });
  map.addLayer({
    id: "checkpoints",
    type: "circle",
    source: "checkpoints",
    layout: { "circle-sort-key": ["case", selected, 1, 0] },
    paint: {
      "circle-color": byLevel(["get", "level"]),
      // Smaller dots when zoomed out, so a 10-mile interval does not bury the routes.
      "circle-radius": ["interpolate", ["linear"], ["zoom"], 4, ["case", selected, 3.5, 2], 8, ["case", selected, 7, 4]],
      "circle-stroke-color": "#ffffff",
      "circle-stroke-width": ["case", selected, 2, 1],
      "circle-opacity": ["case", selected, 1, 0.7],
    },
  });
  // Each route's truck at the slider's hour.
  map.addLayer({
    id: "trucks",
    type: "circle",
    source: "trucks",
    paint: {
      "circle-color": ["case", ["get", "best"], BRAND, ALT_ROUTE],
      "circle-radius": 9,
      "circle-stroke-color": "#ffffff",
      "circle-stroke-width": 2.5,
    },
  });
  map.addLayer({
    id: "truck-label",
    type: "symbol",
    source: "trucks",
    layout: { "text-field": ["get", "id"], "text-font": FONT, "text-size": 11, "text-allow-overlap": true },
    paint: { "text-color": "#ffffff" },
  });
  map.addLayer({
    id: "endpoints",
    type: "circle",
    source: "endpoints",
    paint: { "circle-color": "#1f2933", "circle-radius": 7, "circle-stroke-color": "#ffffff", "circle-stroke-width": 3 },
  });
  map.addLayer({
    id: "endpoint-label",
    type: "symbol",
    source: "endpoints",
    layout: { "text-field": ["get", "name"], "text-font": FONT, "text-size": 13, "text-offset": [0, -1.4] },
    paint: { "text-color": "#1f2933", "text-halo-color": "#ffffff", "text-halo-width": 2 },
  });
}

function checkpointPopupHtml(plan: Plan, routeId: string, index: number): string {
  const route = plan.routes.find((r) => r.id === routeId)!;
  const cp = route.checkpoints[index];
  const reasons = cp.reasons.length
    ? `<ul>${cp.reasons.map((r) => `<li>${escapeHtml(r)}</li>`).join("")}</ul>`
    : `<p class="muted">Wind, rain and snow are all within Low limits.</p>`;
  return `
    <div class="popup">
      <div class="popup-head">
        <span>Route ${escapeHtml(route.id)} · mile ${Math.round(cp.mile)}</span>
        <span class="pill" style="background:${RISK_COLORS[cp.level]}">${RISK_LABELS[cp.level]}</span>
      </div>
      <p class="popup-eta">ETA <strong>${escapeHtml(formatTime(cp.eta))}</strong></p>
      <dl>
        <div><dt>Wind</dt><dd>${cp.wind_mph.toFixed(0)} mph</dd></div>
        <div><dt>Rain</dt><dd>${cp.rain_in_hr.toFixed(2)} in/hr</dd></div>
        <div><dt>Snow</dt><dd>${cp.snow_in_hr.toFixed(2)} in/hr</dd></div>
      </dl>
      ${reasons}
    </div>`;
}

function heatTooltipHtml(plan: Plan, cellIndex: number, hour: number): string {
  const cell = plan.heatmap.cells[cellIndex];
  const level = cell.risk[hour];
  const time = new Date(Date.parse(plan.heatmap.start) + hour * HOUR_MS).toISOString();
  return `
    <div class="popup">
      <div class="popup-head">
        <span>${escapeHtml(formatTime(time))}</span>
        <span class="pill" style="background:${RISK_COLORS[level]}">${RISK_LABELS[level]}</span>
      </div>
      <dl>
        <div><dt>Wind</dt><dd>${cell.wind[hour]} mph</dd></div>
        <div><dt>Rain</dt><dd>${cell.rain[hour].toFixed(2)} in/hr</dd></div>
        <div><dt>Snow</dt><dd>${cell.snow[hour].toFixed(2)} in/hr</dd></div>
      </dl>
    </div>`;
}

function planBounds(plan: Plan): LngLatBoundsLike {
  const bounds = new maplibregl.LngLatBounds();
  for (const route of plan.routes) for (const point of route.geometry) bounds.extend(point);
  return bounds;
}

export default function MapView({ plan, selectedId, hour, onSelectRoute }: Props) {
  const container = useRef<HTMLDivElement>(null);
  const mapRef = useRef<maplibregl.Map | null>(null);
  const planRef = useRef(plan);
  const hourRef = useRef(hour);
  const onSelectRef = useRef(onSelectRoute);
  const heatTooltip = useRef<{ popup: maplibregl.Popup; cell: number | null } | null>(null);
  const [ready, setReady] = useState(false);
  planRef.current = plan;
  hourRef.current = hour;
  onSelectRef.current = onSelectRoute;
  const tracks = useMemo(() => (plan ? routeTracks(plan) : []), [plan]);

  // Create the map once.
  useEffect(() => {
    const map = new maplibregl.Map({
      container: container.current!,
      style: BASEMAP,
      center: [-96, 39],
      zoom: 3.3,
      attributionControl: { compact: true },
    });
    map.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-right");
    mapRef.current = map;

    map.on("load", () => {
      addLayers(map);
      setReady(true);
    });

    const popup = new maplibregl.Popup({ maxWidth: "280px", offset: 10 });
    map.on("click", "checkpoints", (event) => {
      const feature = event.features?.[0];
      const current = planRef.current;
      if (!feature || !current) return;
      const { route, index } = feature.properties as { route: string; index: number };
      const [lon, lat] = (feature.geometry as Point).coordinates;
      popup.setLngLat([lon, lat]).setHTML(checkpointPopupHtml(current, route, index)).addTo(map);
    });
    map.on("click", "route-line", (event) => {
      // A checkpoint on top of the line gets its own popup; do not also switch routes.
      if (map.queryRenderedFeatures(event.point, { layers: ["checkpoints"] }).length) return;
      const id = event.features?.[0]?.properties?.id;
      if (id) onSelectRef.current(id);
    });
    // Hovering a heatmap cell shows its forecast for the slider's hour, from data the map already has.
    const tooltip = {
      popup: new maplibregl.Popup({ closeButton: false, closeOnClick: false, className: "heat-tooltip", offset: 12 }),
      cell: null as number | null,
    };
    heatTooltip.current = tooltip;
    map.on("mousemove", "heat", (event) => {
      const current = planRef.current;
      const id = event.features?.[0]?.id;
      if (!current || typeof id !== "number") return;
      if (id !== tooltip.cell) {
        tooltip.cell = id;
        tooltip.popup.setHTML(heatTooltipHtml(current, id, hourRef.current));
      }
      tooltip.popup.setLngLat(event.lngLat).addTo(map);
    });
    map.on("mouseleave", "heat", () => {
      tooltip.cell = null;
      tooltip.popup.remove();
    });

    for (const layer of ["checkpoints", "route-line"]) {
      map.on("mouseenter", layer, () => (map.getCanvas().style.cursor = "pointer"));
      map.on("mouseleave", layer, () => (map.getCanvas().style.cursor = ""));
    }

    return () => {
      map.remove();
      mapRef.current = null;
      setReady(false);
    };
  }, []);

  // A new plan: load the heatmap cells and endpoints, and fit the map to the routes.
  useEffect(() => {
    const map = mapRef.current;
    if (!ready || !map) return;
    (map.getSource("heat") as GeoJSONSource).setData(plan ? heatCellsGeoJson(plan) : EMPTY);
    (map.getSource("endpoints") as GeoJSONSource).setData(plan ? endpointsGeoJson(plan) : EMPTY);
    (map.getSource("route-labels") as GeoJSONSource).setData(plan ? routeLabelsGeoJson(plan) : EMPTY);
    if (heatTooltip.current) {
      heatTooltip.current.cell = null; // its index belonged to the old plan's cells
      heatTooltip.current.popup.remove();
    }
    if (plan) {
      const narrow = map.getContainer().clientWidth < 600;
      map.fitBounds(planBounds(plan), {
        padding: narrow ? { top: 30, bottom: 150, left: 20, right: 20 } : { top: 60, bottom: 170, left: 60, right: 60 },
        duration: 800,
      });
    }
  }, [ready, plan]);

  // Routes and checkpoints: redrawn when the plan or the selected route changes.
  useEffect(() => {
    const map = mapRef.current;
    if (!ready || !map) return;
    (map.getSource("routes") as GeoJSONSource).setData(plan ? routesGeoJson(plan, selectedId) : EMPTY);
    (map.getSource("checkpoints") as GeoJSONSource).setData(plan ? checkpointsGeoJson(plan, selectedId) : EMPTY);
  }, [ready, plan, selectedId]);

  // The slider: recolour each heatmap cell in place and move the three trucks (one small
  // GeoJSON source of 3 points). No new request, and the map itself is never rebuilt.
  useEffect(() => {
    const map = mapRef.current;
    if (!ready || !map) return;
    if (!plan) {
      (map.getSource("trucks") as GeoJSONSource).setData(EMPTY);
      return;
    }
    plan.heatmap.cells.forEach((cell, id) => {
      map.setFeatureState({ source: "heat", id }, { risk: cell.risk[hour] });
    });
    const time = Date.parse(plan.heatmap.start) + hour * HOUR_MS;
    (map.getSource("trucks") as GeoJSONSource).setData(trucksGeoJson(tracks, time));
    const tooltip = heatTooltip.current;
    if (tooltip?.cell != null) tooltip.popup.setHTML(heatTooltipHtml(plan, tooltip.cell, hour));
  }, [ready, plan, tracks, hour]);

  return <div ref={container} className="map" aria-label="Map of the route options" role="region" />;
}
