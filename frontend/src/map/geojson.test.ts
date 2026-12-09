import { describe, expect, it } from "vitest";
import { positionAt, type Track } from "./geojson";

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
