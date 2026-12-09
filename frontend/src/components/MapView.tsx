import { useEffect, useMemo, useRef, useState } from "react";
import maplibregl, { type CanvasSource, type GeoJSONSource, type LngLatBoundsLike } from "maplibre-gl";
import type { LineString, MultiLineString, Point } from "geojson";
import type { Place, Plan } from "../api";
import { escapeHtml, formatTime } from "../format";
import {
  EMPTY, type HeatGrid, arcCoordinates, checkpointsGeoJson, endpointsGeoJson, heatCellAt, heatGrid, heatPixels, nearestLine,
  placesGeoJson, routeLabelsGeoJson, routesGeoJson, routeTracks, STOP_LABELS, stopsGeoJson, trucksGeoJson,
} from "../map/geojson";
import { shouldFitPlan } from "../map/camera";
import { RISK_COLORS, RISK_LABELS } from "../risk";

const BASEMAP = "https://tiles.openfreemap.org/styles/positron";
const FONT = ["Noto Sans Bold"];
const BRAND = "#0b4f63";
const ALT_ROUTE = "#7b8794";
const HOUR_MS = 3_600_000;
const FLY_MS = 3800; // the fly-in to a new trip while its plan loads: slow enough to read as a camera move
const FLY_ARC_ZOOM = 0.7; // how far it pulls out (in zoom levels) at the top of its arc
const DRAW_MS = 1800; // the curved preview line drawing itself from origin to destination
const PREVIEW_OPACITY = 0.6;
const FIT_MS = 900; // the correction to the real routes once they arrive
const FADE_IN_MS = 600;
const FADE_OUT_MS = 250;
const MAX_ZOOM = 9;
const ROUTE_HIT_PX = 18; // the invisible width around each route line that takes its clicks

/** "#rrggbb" plus an alpha, as rgba(). */
function rgba(hex: string, alpha: number): string {
  const n = parseInt(hex.slice(1), 16);
  return `rgba(${n >> 16},${(n >> 8) & 255},${n & 255},${alpha})`;
}

// Paint expression: pick a colour by risk level (0-4) read from `value`, at an optional alpha.
const byLevel = (value: maplibregl.ExpressionSpecification, alpha = 1) =>
  ["match", value, ...[0, 1, 2, 3].flatMap((level) => [level, rgba(RISK_COLORS[level], alpha)]),
    rgba(RISK_COLORS[4], alpha)] as maplibregl.ExpressionSpecification;

// The per-feature transparency is baked into the colours, so each layer's own opacity stays a
// plain number. MapLibre animates plain numbers on the GPU (a "-transition"), which is how the
// routes and heatmap fade in and out without rebuilding any data.
const FADED: [layer: string, property: string][] = [
  ["heat", "raster-opacity"],
  ["route-casing", "line-opacity"],
  ["route-line", "line-opacity"],
  ["route-label", "text-opacity"],
  ["checkpoints", "circle-opacity"],
  ["checkpoints", "circle-stroke-opacity"],
  ["stops", "circle-opacity"],
  ["stops", "circle-stroke-opacity"],
  ["stop-label", "text-opacity"],
  ["trucks", "circle-opacity"],
  ["trucks", "circle-stroke-opacity"],
  ["truck-label", "text-opacity"],
];

// Slow at both ends, so the camera eases away and settles rather than starting or stopping abruptly.
const easeInOutCubic = (t: number) => (t < 0.5 ? 4 * t * t * t : 1 - (-2 * t + 2) ** 3 / 2);

// With "Reduce motion" on, the camera cuts instead of flying and the arc fades in instead of drawing.
// Fades are not motion, so the routes, heatmap and preview still fade in and out either way.
const reducedMotion = () => window.matchMedia("(prefers-reduced-motion: reduce)").matches;

/** A short dissolve of the map, so a camera cut still reads as a change of view. */
function dissolve(map: maplibregl.Map) {
  map.getContainer().animate([{ opacity: 0.3 }, { opacity: 1 }], { duration: FADE_IN_MS, easing: "ease-out" });
}

/** A trip being planned: its ends, as soon as they are known (null until then). */
export interface PendingTrip {
  id: number;
  origin: Place | null;
  destination: Place | null;
}

interface Props {
  plan: Plan | null;
  pendingTrip: PendingTrip | null; // set while a new trip loads; not for a re-plan of the same trip
  selectedId: string;
  hour: number; // fractional while the forecast plays: the trucks glide, the heatmap steps by whole hours
  onSelectRoute: (routeId: string) => void;
}

function fitPadding(map: maplibregl.Map) {
  return map.getContainer().clientWidth < 600
    ? { top: 30, bottom: 150, left: 20, right: 20 }
    : { top: 60, bottom: 170, left: 60, right: 60 };
}

/** Whether moving the camera to `target` would be visible: over 0.3 zoom levels or 40 px away. */
function cameraDiffers(map: maplibregl.Map, target: { center: maplibregl.LngLatLike; zoom: number }): boolean {
  const zoom = map.getZoom();
  if (Math.abs(target.zoom - zoom) > 0.3) return true;
  const a = maplibregl.MercatorCoordinate.fromLngLat(map.getCenter());
  const b = maplibregl.MercatorCoordinate.fromLngLat(target.center);
  const worldPx = 512 * 2 ** zoom;
  return Math.hypot((a.x - b.x) * worldPx, (a.y - b.y) * worldPx) > 40;
}

function setRoutesOpacity(map: maplibregl.Map, opacity: number, duration: number) {
  for (const [layer, property] of FADED) {
    map.setPaintProperty(layer, `${property}-transition`, { duration, delay: 0 });
    map.setPaintProperty(layer, property, opacity);
  }
}

/** Sends the heatmap canvas's new pixels to the map: a tiny texture upload and one repaint. */
function refreshHeat(map: maplibregl.Map) {
  const source = map.getSource("heat") as CanvasSource | undefined;
  if (!source?.play) return; // not added yet
  source.play();
  source.pause();
}

function pulseMarker(place: Place): maplibregl.Marker {
  const element = document.createElement("div");
  element.className = "pin-pulse";
  return new maplibregl.Marker({ element }).setLngLat([place.lon, place.lat]);
}

function addLayers(map: maplibregl.Map, heatCanvas: HTMLCanvasElement) {
  // The heatmap is a canvas the map stretches over the corridor (see heatGrid); it starts as one
  // blank pixel somewhere harmless.
  map.addSource("heat", {
    type: "canvas",
    canvas: heatCanvas,
    animate: false,
    coordinates: [[-100, 40], [-99, 40], [-99, 39], [-100, 39]],
  });
  for (const id of ["routes", "route-labels", "checkpoints", "stops", "endpoints", "trucks", "preview"]) {
    map.addSource(id, { type: "geojson", data: EMPTY });
  }
  // The heatmap sits under the basemap's place names so they stay readable.
  const firstLabel = map.getStyle().layers.find((layer) => layer.type === "symbol")?.id;
  map.addLayer({
    id: "heat",
    type: "raster",
    source: "heat",
    // Linear resampling blends each pixel (cell) into its neighbours, so there are no square edges.
    paint: { "raster-opacity": 1, "raster-resampling": "linear", "raster-fade-duration": 0 },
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
      "line-color": ["case", selected, ["case", ["get", "best"], BRAND, ALT_ROUTE],
        ["case", ["get", "best"], rgba(BRAND, 0.8), rgba(ALT_ROUTE, 0.8)]],
      "line-width": ["case", selected, 5, 3],
    },
  });
  // The routes are thin; this invisible wide copy is what the mouse actually hits.
  map.addLayer({
    id: "route-hit",
    type: "line",
    source: "routes",
    layout: { "line-join": "round", "line-cap": "round" },
    paint: { "line-color": "#000000", "line-width": ROUTE_HIT_PX, "line-opacity": 0 },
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
      "circle-color": ["case", selected, byLevel(["get", "level"]), byLevel(["get", "level"], 0.7)],
      // Smaller dots when zoomed out, so a 10-mile interval does not bury the routes.
      "circle-radius": ["interpolate", ["linear"], ["zoom"], 4, ["case", selected, 3.5, 2], 8, ["case", selected, 7, 4]],
      "circle-stroke-color": "#ffffff",
      "circle-stroke-width": ["case", selected, 2, 1],
    },
  });
  // Hours-of-service stops, where the trucks park: a small ring on the road, named on the selected route.
  map.addLayer({
    id: "stops",
    type: "circle",
    source: "stops",
    layout: { "circle-sort-key": ["case", selected, 1, 0] },
    paint: {
      "circle-color": ["case", selected, "#ffffff", "rgba(255,255,255,0.6)"],
      "circle-radius": ["interpolate", ["linear"], ["zoom"], 4, ["case", selected, 3.5, 2.5], 8, ["case", selected, 6, 4]],
      "circle-stroke-color": ["case", selected, "#1f2933", rgba("#1f2933", 0.45)],
      "circle-stroke-width": ["case", selected, 2, 1.5],
    },
  });
  map.addLayer({
    id: "stop-label",
    type: "symbol",
    source: "stops",
    filter: ["get", "selected"],
    layout: {
      "text-field": ["get", "label"],
      "text-font": FONT,
      "text-size": 10,
      "text-anchor": "left",
      "text-offset": [0.8, 0],
      "text-optional": true,
    },
    paint: { "text-color": "#4a5563", "text-halo-color": "#ffffff", "text-halo-width": 1.5 },
  });
  // While a new trip loads: a dashed arc between its two ends.
  map.addLayer({
    id: "preview",
    type: "line",
    source: "preview",
    layout: { "line-cap": "round", "line-join": "round" },
    paint: { "line-color": BRAND, "line-width": 2.5, "line-opacity": PREVIEW_OPACITY, "line-dasharray": [1.5, 2] },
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
  // Each route's truck at the slider's hour, above the end pins so it shows on arrival.
  map.addLayer({
    id: "trucks",
    type: "circle",
    source: "trucks",
    layout: { "circle-sort-key": ["case", ["get", "best"], 1, 0] }, // the recommended truck on top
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
    layout: {
      "text-field": ["get", "id"], "text-font": FONT, "text-size": 11, "text-allow-overlap": true,
      "symbol-sort-key": ["case", ["get", "best"], 1, 0],
    },
    paint: { "text-color": "#ffffff" },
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

function stopTooltipHtml(plan: Plan, routeId: string, index: number): string {
  const route = plan.routes.find((r) => r.id === routeId)!;
  const stop = route.stops[index];
  const leaves = new Date(Date.parse(stop.arrival) + stop.duration_s * 1000).toISOString();
  return `
    <div class="popup">
      <div class="popup-head"><span>${STOP_LABELS[stop.kind]} · Route ${escapeHtml(route.id)}, mile ${Math.round(stop.mile)}</span></div>
      <dl class="stop-times">
        <div><dt>Arrives</dt><dd>${escapeHtml(formatTime(stop.arrival))}</dd></div>
        <div><dt>Drives on</dt><dd>${escapeHtml(formatTime(leaves))}</dd></div>
      </dl>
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

export default function MapView({ plan, pendingTrip, selectedId, hour, onSelectRoute }: Props) {
  const container = useRef<HTMLDivElement>(null);
  const mapRef = useRef<maplibregl.Map | null>(null);
  const planRef = useRef(plan);
  const hourRef = useRef(hour);
  const onSelectRef = useRef(onSelectRoute);
  const heatTooltip = useRef<{ popup: maplibregl.Popup; cell: number | null } | null>(null);
  const heatCanvas = useRef<HTMLCanvasElement | null>(null);
  const [ready, setReady] = useState(false);
  // The camera choreography for a new trip.
  const tripId = useRef<number | null>(null); // the pending trip the map has started on
  const awaitingTrip = useRef(false); // its plan has not arrived yet, so it still gets fitted
  const userMoved = useRef(false); // the user moved the map since it started: stop moving it for them
  const framedUnseen = useRef(false); // a plan that landed before the map saw its trip was framed
  const flight = useRef<{ after: (() => void) | null } | null>(null); // the fly-in, while it runs
  const faded = useRef(false); // the routes and heatmap are faded out
  const pulses = useRef<maplibregl.Marker[]>([]);
  const drawing = useRef(0); // the preview line's draw-in animation frame
  const heatHour = Math.floor(hour);
  planRef.current = plan;
  hourRef.current = heatHour;
  onSelectRef.current = onSelectRoute;
  const tracks = useMemo(() => (plan ? routeTracks(plan) : []), [plan]);
  const grid = useMemo(() => (plan ? heatGrid(plan.heatmap) : null), [plan]);
  const gridRef = useRef<HeatGrid | null>(grid);
  gridRef.current = grid;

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
    const canvas = document.createElement("canvas");
    canvas.width = canvas.height = 1;
    heatCanvas.current = canvas;

    // Any move from the user's own input (drag, wheel, pinch, the zoom buttons) carries its DOM event.
    const markUserMove = (event: { originalEvent?: unknown }) => {
      if (event.originalEvent) userMoved.current = true;
    };
    map.on("movestart", markUserMove);
    map.on("dragstart", markUserMove);
    map.on("zoomstart", markUserMove);
    map.on("moveend", () => {
      // The heatmap texture is only refreshed while its image is on screen; catch up after a pan.
      if (gridRef.current) refreshHeat(map);
      const ended = flight.current;
      if (!ended) return;
      flight.current = null;
      // A frame later, so a drag that interrupted the flight has been seen first.
      if (ended.after) requestAnimationFrame(ended.after);
    });

    map.on("load", () => {
      addLayers(map, canvas);
      setReady(true);
    });

    const popup = new maplibregl.Popup({ maxWidth: "280px", offset: 10 });
    map.on("click", (event) => {
      const current = planRef.current;
      if (!current || faded.current) return;
      // A checkpoint of the selected route right under the mouse opens its popup. Any other click near
      // a route selects the closest one, even over the other routes' checkpoints, which sit on the line.
      const checkpoint = map.queryRenderedFeatures(event.point, { layers: ["checkpoints"] })
        .find((feature) => feature.properties.selected);
      if (checkpoint) {
        const { route, index } = checkpoint.properties as { route: string; index: number };
        const [lon, lat] = (checkpoint.geometry as Point).coordinates;
        popup.setLngLat([lon, lat]).setHTML(checkpointPopupHtml(current, route, index)).addTo(map);
        return;
      }
      const near = map.queryRenderedFeatures(event.point, { layers: ["route-hit"] });
      const id = nearestLine([event.point.x, event.point.y], near.flatMap((feature) => {
        const geometry = feature.geometry as LineString | MultiLineString;
        const parts = geometry.type === "LineString" ? [geometry.coordinates] : geometry.coordinates;
        return parts.map((part) => ({
          id: feature.properties.id as string,
          points: part.map(([lon, lat]): [number, number] => {
            const { x, y } = map.project([lon, lat]);
            return [x, y];
          }),
        }));
      }));
      if (id) onSelectRef.current(id);
    });
    // Hovering the heatmap shows the forecast of the cell under the mouse for the slider's hour, from
    // data the map already has. The cell comes from the mouse's lng/lat, as the image is one pixel per cell.
    const tooltip = {
      popup: new maplibregl.Popup({ closeButton: false, closeOnClick: false, className: "heat-tooltip", offset: 12, maxWidth: "340px" }),
      cell: null as number | null,
    };
    heatTooltip.current = tooltip;
    const hideTooltip = () => {
      tooltip.cell = null;
      tooltip.popup.remove();
    };
    map.on("mousemove", (event) => {
      const current = planRef.current;
      const cellGrid = gridRef.current;
      const clickable = current && !faded.current
        && map.queryRenderedFeatures(event.point, { layers: ["route-hit", "checkpoints"] }).length;
      map.getCanvas().style.cursor = clickable ? "pointer" : "";
      // A rest stop under the mouse gets its own tooltip, in place of the heatmap's.
      const stop = current && !faded.current ? map.queryRenderedFeatures(event.point, { layers: ["stops"] })[0] : undefined;
      if (stop) {
        const { route, index } = stop.properties as { route: string; index: number };
        tooltip.cell = null;
        tooltip.popup.setHTML(stopTooltipHtml(current!, route, index))
          .setLngLat((stop.geometry as Point).coordinates as [number, number]).addTo(map);
        return;
      }
      const { lng, lat } = event.lngLat.wrap();
      const id = current && cellGrid && !faded.current ? heatCellAt(cellGrid, lng, lat) : null;
      if (id === null) return hideTooltip();
      if (id !== tooltip.cell) {
        tooltip.cell = id;
        tooltip.popup.setHTML(heatTooltipHtml(current!, id, hourRef.current));
      }
      tooltip.popup.setLngLat(event.lngLat).addTo(map);
    });
    map.on("mouseout", hideTooltip);

    return () => {
      map.remove();
      mapRef.current = null;
      setReady(false);
    };
  }, []);

  // Runs `then` once the fly-in has landed (or at once if none is under way), unless another trip
  // has started meanwhile.
  function afterFlight(then: () => void) {
    const trip = tripId.current;
    const run = () => {
      if (tripId.current === trip) then();
    };
    const running = flight.current;
    if (!running) return run();
    const before = running.after;
    running.after = before
      ? () => {
          before();
          run();
        }
      : run;
  }

  // A new plan: load the heatmap cells and endpoints, and fit the map to the routes.
  useEffect(() => {
    const map = mapRef.current;
    if (!ready || !map) return;
    const canvas = heatCanvas.current!;
    canvas.width = grid?.cols ?? 1;
    canvas.height = grid?.rows ?? 1;
    if (grid) (map.getSource("heat") as CanvasSource).setCoordinates(grid.coordinates);
    if (!grid) refreshHeat(map); // a resized canvas starts blank
    (map.getSource("endpoints") as GeoJSONSource).setData(plan ? endpointsGeoJson(plan) : EMPTY);
    (map.getSource("route-labels") as GeoJSONSource).setData(plan ? routeLabelsGeoJson(plan) : EMPTY);
    if (heatTooltip.current) {
      heatTooltip.current.cell = null; // its index belonged to the old plan's cells
      heatTooltip.current.popup.remove();
    }
    if (!plan) return;
    const reveal = () => {
      if (!faded.current) return;
      faded.current = false;
      setRoutesOpacity(map, 1, FADE_IN_MS);
    };
    // A re-plan of the same trip leaves the camera alone. A plan that landed before the map had loaded
    // (so it never saw the trip or flew there) is still framed, once.
    if (!shouldFitPlan(awaitingTrip.current, tripId.current !== null, framedUnseen.current)) {
      reveal();
      return;
    }
    if (!awaitingTrip.current) framedUnseen.current = true;
    awaitingTrip.current = false;
    // A new trip's routes: once the fly-in has landed, fade them in and settle on them, unless the
    // fly-in already shows them about right or the user has taken the map.
    const fit = () => {
      if (userMoved.current) return;
      const camera = map.cameraForBounds(planBounds(plan), { padding: fitPadding(map), maxZoom: MAX_ZOOM });
      if (!camera?.center || camera.zoom === undefined || !cameraDiffers(map, { center: camera.center, zoom: camera.zoom })) {
        return;
      }
      map.easeTo({ ...camera, duration: reducedMotion() ? 0 : FIT_MS });
    };
    afterFlight(() => {
      reveal();
      fit();
    });
  }, [ready, plan, grid]);

  // A new trip while its plan loads: pins on both ends, a dashed line between them, and a
  // flight there, so the map is already over the area when the routes and heatmap fade in.
  useEffect(() => {
    const map = mapRef.current;
    if (!ready || !map) return;
    const clearPreview = () => {
      cancelAnimationFrame(drawing.current);
      (map.getSource("preview") as GeoJSONSource).setData(EMPTY);
      map.setPaintProperty("preview", "line-opacity-transition", { duration: 0, delay: 0 });
      map.setPaintProperty("preview", "line-opacity", PREVIEW_OPACITY);
      pulses.current.forEach((marker) => marker.remove());
      pulses.current = [];
    };
    if (!pendingTrip) {
      // Loading is over: once the fly-in has landed, the preview fades as the routes fade in.
      // If the plan failed, the map stays where it is and the last plan comes back.
      awaitingTrip.current = false;
      afterFlight(() => {
        cancelAnimationFrame(drawing.current);
        pulses.current.forEach((marker) => marker.remove());
        pulses.current = [];
        map.setPaintProperty("preview", "line-opacity-transition", { duration: FADE_IN_MS, delay: 0 });
        map.setPaintProperty("preview", "line-opacity", 0);
        const current = planRef.current;
        (map.getSource("endpoints") as GeoJSONSource).setData(current ? endpointsGeoJson(current) : EMPTY);
        if (faded.current) {
          faded.current = false;
          setRoutesOpacity(map, 1, FADE_IN_MS);
        }
      });
      return;
    }
    if (pendingTrip.id !== tripId.current) {
      tripId.current = pendingTrip.id;
      awaitingTrip.current = true;
      userMoved.current = false;
      faded.current = true; // the last trip's routes make way for the new one
      setRoutesOpacity(map, 0, FADE_OUT_MS);
      heatTooltip.current?.popup.remove();
      clearPreview();
    }
    const { origin, destination } = pendingTrip;
    const ends = [origin, destination].filter((place): place is Place => place !== null);
    (map.getSource("endpoints") as GeoJSONSource).setData(placesGeoJson(ends));
    if (!origin || !destination || pulses.current.length) return; // wait for both ends; fly once
    pulses.current = ends.map((place) => pulseMarker(place).addTo(map));
    // The arc draws itself from the origin to the destination while the camera moves.
    const arc = arcCoordinates([origin.lon, origin.lat], [destination.lon, destination.lat]);
    const preview = map.getSource("preview") as GeoJSONSource;
    const drawn = (count: number) => preview.setData({
      type: "Feature",
      properties: {},
      geometry: { type: "LineString", coordinates: arc.slice(0, Math.max(count, 2)) },
    });
    if (reducedMotion()) {
      map.setPaintProperty("preview", "line-opacity", 0);
      drawn(arc.length);
      // Two frames on, so the map has drawn it at 0 and the transition has somewhere to start from.
      drawing.current = requestAnimationFrame(() => {
        drawing.current = requestAnimationFrame(() => {
          map.setPaintProperty("preview", "line-opacity-transition", { duration: FADE_IN_MS, delay: 0 });
          map.setPaintProperty("preview", "line-opacity", PREVIEW_OPACITY);
        });
      });
    } else {
      const started = performance.now();
      const frame = (now: number) => {
        const t = Math.min((now - started) / DRAW_MS, 1);
        drawn(Math.ceil(easeInOutCubic(t) * (arc.length - 1)) + 1);
        if (t < 1) drawing.current = requestAnimationFrame(frame);
      };
      drawing.current = requestAnimationFrame(frame);
    }
    if (userMoved.current) return;
    const bounds = new maplibregl.LngLatBounds([origin.lon, origin.lat], [origin.lon, origin.lat]).extend([
      destination.lon, destination.lat,
    ]);
    const camera = map.cameraForBounds(bounds, { padding: fitPadding(map), maxZoom: MAX_ZOOM });
    if (!camera) return;
    if (reducedMotion()) {
      map.jumpTo(camera);
      dissolve(map);
    } else {
      // A slight pull-out at the top of the arc, then in to the trip.
      const peak = Math.max(Math.min(map.getZoom(), camera.zoom ?? map.getZoom()) - FLY_ARC_ZOOM, 1);
      map.flyTo({ ...camera, duration: FLY_MS, easing: easeInOutCubic, minZoom: peak });
      flight.current = { after: null }; // after flyTo, whose stop() of any earlier move fires its own moveend
    }
  }, [ready, pendingTrip]);

  // Routes and checkpoints: redrawn when the plan or the selected route changes.
  useEffect(() => {
    const map = mapRef.current;
    if (!ready || !map) return;
    (map.getSource("routes") as GeoJSONSource).setData(plan ? routesGeoJson(plan, selectedId) : EMPTY);
    (map.getSource("checkpoints") as GeoJSONSource).setData(plan ? checkpointsGeoJson(plan, selectedId) : EMPTY);
    (map.getSource("stops") as GeoJSONSource).setData(plan ? stopsGeoJson(plan, selectedId) : EMPTY);
  }, [ready, plan, selectedId]);

  // The slider's hour: repaint the heatmap's few pixels in place (a fractional hour during playback
  // cross-fades between whole hours). No new request, and the map itself is never rebuilt.
  const heatImage = useMemo(() => (grid ? new ImageData(grid.cols, grid.rows) : null), [grid]);
  useEffect(() => {
    const map = mapRef.current;
    if (!ready || !map || !plan || !grid || !heatImage) return;
    heatPixels(grid, plan.heatmap.cells, hour, heatImage.data);
    heatCanvas.current!.getContext("2d")!.putImageData(heatImage, 0, 0);
    refreshHeat(map);
  }, [ready, plan, grid, heatImage, hour]);

  // The tooltip follows the slider's whole hour.
  useEffect(() => {
    if (!plan) return;
    const tooltip = heatTooltip.current;
    if (tooltip?.cell != null) tooltip.popup.setHTML(heatTooltipHtml(plan, tooltip.cell, heatHour));
  }, [plan, heatHour]);

  // The slider's exact (possibly fractional) hour: move the three trucks, one small GeoJSON source
  // of 3 points. During playback this runs every frame.
  useEffect(() => {
    const map = mapRef.current;
    if (!ready || !map) return;
    const trucks = map.getSource("trucks") as GeoJSONSource;
    trucks.setData(plan ? trucksGeoJson(tracks, Date.parse(plan.heatmap.start) + hour * HOUR_MS) : EMPTY);
  }, [ready, plan, tracks, hour]);

  return <div ref={container} className="map" aria-label="Map of the route options" role="region" />;
}
