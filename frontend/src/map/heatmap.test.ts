import { describe, expect, it } from "vitest";
import { HEAT_ALPHA, heatCellAt, heatGrid, heatPixels } from "./geojson";
import type { HeatmapCell } from "../api";
import { RISK_COLORS } from "../risk";

const cell = (lat: number, lon: number, risk: number[]): HeatmapCell =>
  ({ lat, lon, risk, wind: [], rain: [], snow: [] }) as unknown as HeatmapCell;

// An L-shaped corridor on a 0.4° x 0.5° grid: three cells, one gap in its 2 x 2 bounding box.
const cells = [cell(40.0, -105.0, [0, 2]), cell(40.4, -105.0, [1, 1]), cell(40.0, -104.5, [4, 0])];
const grid = heatGrid({ cells, lat_step: 0.4, lon_step: 0.5 });

const rgb = (hex: string) => [parseInt(hex.slice(1, 3), 16), parseInt(hex.slice(3, 5), 16), parseInt(hex.slice(5, 7), 16)];
const pixelOf = (pixels: Uint8ClampedArray, index: number) => Array.from(pixels.slice(grid.cellPixel[index] * 4, grid.cellPixel[index] * 4 + 4));

describe("heatGrid", () => {
  it("gives every cell one pixel, north at the top, with a blank pixel of padding all round", () => {
    expect([grid.cols, grid.rows]).toEqual([4, 4]);
    expect(grid.cellPixel[1]).toBe(1 * 4 + 1); // the northern cell: row 1, col 1
    expect(grid.cellPixel[0]).toBe(2 * 4 + 1);
    expect(grid.cellPixel[2]).toBe(2 * 4 + 2);
    expect(Array.from(grid.pixelCell).filter((c) => c >= 0)).toHaveLength(3);
  });

  it("puts the image's edges half a cell past the padding pixels' centres", () => {
    expect(grid.west).toBeCloseTo(-105.75);
    expect(grid.east).toBeCloseTo(-103.75);
    expect(grid.north).toBeCloseTo(41.0);
    expect(grid.south).toBeCloseTo(39.4);
    expect(grid.coordinates[0]).toEqual([grid.west, grid.north]);
    expect(grid.coordinates[2]).toEqual([grid.east, grid.south]);
  });

  it("copes with a plan without cells", () => {
    const empty = heatGrid({ cells: [], lat_step: 1, lon_step: 1 });
    expect(empty.cols * empty.rows).toBeGreaterThan(0);
    expect(heatCellAt(empty, 0, 0)).toBeNull();
  });
});

describe("heatPixels", () => {
  it("paints each cell its level's exact colour at a whole hour, and nothing outside the corridor", () => {
    const pixels = heatPixels(grid, cells, 0);
    [0, 1, 4].forEach((level, index) => {
      const [r, g, b, a] = pixelOf(pixels, index);
      // Canvas pixels are 8-bit, so allow a step of rounding.
      rgb(RISK_COLORS[level]).forEach((channel, k) => expect(Math.abs([r, g, b][k] - channel)).toBeLessThanOrEqual(1));
      expect(a).toBe(Math.round(255 * HEAT_ALPHA[level]));
    });
    const blank = Array.from(grid.pixelCell).map((c, p) => (c < 0 ? pixels[p * 4 + 3] : 0));
    expect(blank.every((alpha) => alpha === 0)).toBe(true);
  });

  it("tints Low cells faintly, so the corridor never disappears", () => {
    expect(pixelOf(heatPixels(grid, cells, 0), 0)[3]).toBeGreaterThan(0);
    expect(HEAT_ALPHA[0]).toBeLessThan(HEAT_ALPHA[1]);
  });

  it("cross-fades between the two whole hours while the forecast plays", () => {
    const at = (hour: number) => pixelOf(heatPixels(grid, cells, hour), 2); // No Travel, then Low
    const mid = at(0.5);
    expect(mid[3]).toBe(Math.round((255 * (HEAT_ALPHA[4] + HEAT_ALPHA[0])) / 2));
    expect(at(1)).toEqual(pixelOf(heatPixels(grid, cells, 1), 2));
    expect(at(0.25)[3]).toBeGreaterThan(at(0.75)[3]); // fading out, smoothly
  });

  it("holds the last hour past the end of the forecast", () => {
    expect(pixelOf(heatPixels(grid, cells, 5), 0)).toEqual(pixelOf(heatPixels(grid, cells, 1), 0));
  });
});

describe("heatCellAt", () => {
  it("finds each cell at its own grid point", () => {
    cells.forEach((c, index) => expect(heatCellAt(grid, c.lon, c.lat)).toBe(index));
  });

  it("finds nothing in the corridor's gaps, its padding or off the image", () => {
    expect(heatCellAt(grid, -104.5, 40.4)).toBeNull(); // the gap in the L
    expect(heatCellAt(grid, -105.6, 40.0)).toBeNull(); // the padding
    expect(heatCellAt(grid, -110, 40.0)).toBeNull();
    expect(heatCellAt(grid, -105, 45)).toBeNull();
  });

  it("matches the cell drawn under the mouse, as the map stretches the image in Mercator", () => {
    // The two cells' shared pixel edge. Mercator stretches the north, so it sits at about 40.205°,
    // a little north of the halfway latitude (40.2°) a plain linear mapping would give.
    expect(heatCellAt(grid, -105, 40.21)).toBe(1);
    expect(heatCellAt(grid, -105, 40.202)).toBe(0);
  });
});
