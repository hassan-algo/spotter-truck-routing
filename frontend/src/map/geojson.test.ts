import { describe, expect, it } from "vitest";
import { arcCoordinates, positionAt, routeTracks, trucksGeoJson, type Track } from "./geojson";
import type { Plan } from "../api";

const track: Track = { id: "A", best: true, times: [0, 100, 200], points: [[0, 0], [10, 0], [10, 20]] };

describe("positionAt", () => {
  it("stays at the start before departure and at the end after arrival", () => {
    expect(positionAt(track, -50)).toEqual([0, 0]);
    expect(positionAt(track, 999)).toEqual([10, 20]);
  });

  it("interpolates between the checkpoints either side of the time", () => {
    expect(positionAt(track, 50)).toEqual([5, 0]);
    expect(positionAt(track, 150)).toEqual([10, 10]);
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
        { lon: -100, lat: 40, eta: eta(0) }, { lon: -95, lat: 41, eta: eta(30) }, { lon: -90, lat: 42, eta: eta(51) },
      ] }],
    } as unknown as Plan;
    const tracks = routeTracks(plan);
    const at = (hour: number) => trucksGeoJson(tracks, start + hour * 3_600_000).features[0].geometry.coordinates;
    expect(at(plan.heatmap.hours)).toEqual([-90, 42]);
    expect(at(48)).not.toEqual([-90, 42]); // the old fixed 48 h end stopped short
  });
});
