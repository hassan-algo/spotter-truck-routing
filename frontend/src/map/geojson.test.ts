import { describe, expect, it } from "vitest";
import { arcCoordinates, buildTrack, mileAt, positionAt, routeTracks, stopsGeoJson, trucksGeoJson } from "./geojson";
import type { Plan } from "../api";

// Along the equator 1° of longitude is about 69.1 miles; the track's miles are scaled to the road.
const track = buildTrack("A", true, [0, 100, 200], [0, 50, 100], [[0, 0], [1, 0], [2, 0]]);

describe("positionAt", () => {
  it("stays at the start before departure and at the end after arrival", () => {
    expect(positionAt(track, -50)).toEqual([0, 0]);
    expect(positionAt(track, 999)).toEqual([2, 0]);
  });

  it("moves through any fraction of the time between two checkpoints, not only whole steps", () => {
    expect(mileAt(track, 25)).toBeCloseTo(12.5);
    expect(positionAt(track, 25)[0]).toBeCloseTo(0.25);
    expect(positionAt(track, 150)[0]).toBeCloseTo(1.5);
    const xs = [0, 10, 20, 30, 40, 50].map((t) => positionAt(track, t)[0]);
    xs.slice(1).forEach((x, i) => expect(x).toBeGreaterThan(xs[i])); // a glide, never a step back
  });

  it("follows the road between checkpoints rather than cutting the corner", () => {
    // Checkpoints at the two ends only; the road goes north, then east.
    const bend = buildTrack("B", false, [0, 100], [0, 100], [[0, 0], [0, 1], [1, 1]]);
    const [lon, lat] = positionAt(bend, 25);
    expect(lon).toBeCloseTo(0);
    expect(lat).toBeCloseTo(0.5, 1); // on the first leg, not on the diagonal
    expect(positionAt(bend, 75)[1]).toBeCloseTo(1); // on the second leg
  });
});

describe("an hours-of-service stop", () => {
  // 100 miles in 2 h of driving with a 10 h rest at mile 30 (36 min in): the last checkpoint's ETA is 12 h.
  const start = Date.parse("2026-12-10T08:00:00Z");
  const at = (h: number) => new Date(start + h * 3_600_000).toISOString();
  const plan = {
    recommendation: { route_id: "A" },
    routes: [{
      id: "A",
      checkpoints: [{ mile: 0, eta: at(0), driving_s: 0 }, { mile: 100, eta: at(12), driving_s: 7200 }],
      stops: [{ kind: "rest", mile: 30, lon: -99.7, lat: 40, arrival: at(0.6), duration_s: 36_000 }],
      geometry: [[-100, 40], [-99, 40]],
    }],
  } as unknown as Plan;
  const [track] = routeTracks(plan);
  const mile = (h: number) => mileAt(track, start + h * 3_600_000);

  it("drives at driving speed, parks at the stop for the whole rest, then drives on", () => {
    expect(mile(0.3)).toBeCloseTo(15); // 50 mph, not 100 miles over 12 h
    expect(mile(0.6)).toBeCloseTo(30);
    expect(mile(5)).toBeCloseTo(30); // parked
    expect(mile(10.6)).toBeCloseTo(30);
    expect(mile(11.3)).toBeCloseTo(65);
    expect(mile(12)).toBeCloseTo(100);
  });

  it("is tagged on the map, dimmed for the other routes", () => {
    const [stop] = stopsGeoJson(plan, "B").features;
    expect(stop.properties).toMatchObject({ route: "A", label: "10-h rest", selected: false });
    expect(stop.geometry.coordinates).toEqual([-99.7, 40]);
  });
});

describe("arcCoordinates", () => {
  it("runs from one end to the other, bowed to the north", () => {
    const arc = arcCoordinates([-100, 40], [-90, 40]);
    expect(arc[0]).toEqual([-100, 40]);
    expect(arc[arc.length - 1]).toEqual([-90, 40]);
    expect(arc[32][0]).toBeCloseTo(-95);
    expect(arc[32][1]).toBeGreaterThan(40.5); // the middle sits well off the straight line
    expect(arcCoordinates([-90, 40], [-100, 40])[32][1]).toBeGreaterThan(40.5); // either way round
  });
});

describe("the forecast slider's last hour", () => {
  it("puts the truck on the destination", () => {
    // A trip arriving 51 h after the heatmap start; the API makes the slider span 51 h (not 48).
    const start = Date.parse("2026-12-10T08:00:00Z");
    const eta = (h: number) => new Date(start + h * 3_600_000).toISOString();
    const plan = {
      heatmap: { start: new Date(start).toISOString(), hours: 51 },
      recommendation: { route_id: "A" },
      routes: [{ id: "A", checkpoints: [
        { lon: -100, lat: 40, mile: 0, eta: eta(0) }, { lon: -95, lat: 41, mile: 300, eta: eta(30) },
        { lon: -90, lat: 42, mile: 600, eta: eta(51) },
      ], geometry: [[-100, 40], [-95, 41], [-90, 42]] }],
    } as unknown as Plan;
    const tracks = routeTracks(plan);
    const at = (hour: number) => trucksGeoJson(tracks, start + hour * 3_600_000).features[0].geometry.coordinates;
    expect(at(plan.heatmap.hours)).toEqual([-90, 42]);
    expect(at(48)).not.toEqual([-90, 42]); // the old fixed 48 h end stopped short
  });
});
