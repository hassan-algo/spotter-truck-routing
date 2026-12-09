import { describe, expect, it } from "vitest";
import { toLocalInput } from "./format";
import { validateTrip, type TripInput } from "./validation";

const NOW = new Date(2026, 11, 10, 14, 30, 20).getTime(); // 10 Dec 2026, 14:30:20 local
const chicago = { label: "Chicago, Illinois, US", lat: 41.8755, lon: -87.6244 };
const denver = { label: "Denver, Colorado, US", lat: 39.7392, lon: -104.9849 };
const valid: TripInput = {
  origin: { text: chicago.label, place: chicago },
  destination: { text: denver.label, place: denver },
  departure: "2026-12-10T15:00",
  load: "44000",
};
const minutes = (n: number) => toLocalInput(new Date(NOW + n * 60_000));

describe("validateTrip", () => {
  it("accepts a valid trip", () => {
    expect(validateTrip(valid, NOW)).toEqual({});
  });

  it("flags an empty origin or destination", () => {
    expect(validateTrip({ ...valid, origin: { text: "  ", place: null } }, NOW)).toEqual({
      origin: "Enter where the trip starts.",
    });
    expect(validateTrip({ ...valid, destination: { text: "", place: null } }, NOW)).toHaveProperty("destination");
  });

  it("flags the same place at both ends, picked or typed", () => {
    const nearby = { ...chicago, label: "Chicago Loop", lat: chicago.lat + 0.0005 };
    expect(validateTrip({ ...valid, destination: { text: nearby.label, place: nearby } }, NOW)).toHaveProperty("destination");
    const typed = { ...valid, origin: { text: "denver", place: null }, destination: { text: " Denver ", place: null } };
    expect(validateTrip(typed, NOW)).toHaveProperty("destination");
  });

  it("flags a departure in the past, but not the current minute", () => {
    expect(validateTrip({ ...valid, departure: "2026-12-09T08:00" }, NOW).departure).toMatch(/in the past/);
    expect(validateTrip({ ...valid, departure: minutes(-1) }, NOW).departure).toMatch(/in the past/);
    expect(validateTrip({ ...valid, departure: minutes(0) }, NOW)).toEqual({});
  });

  it("flags a missing departure or one past the forecast range", () => {
    expect(validateTrip({ ...valid, departure: "" }, NOW).departure).toBe("Enter a departure date and time.");
    expect(validateTrip({ ...valid, departure: "2026-12-18T15:00" }, NOW).departure).toMatch(/within 7 days/);
  });

  it("flags a missing or out-of-range load", () => {
    expect(validateTrip({ ...valid, load: "" }, NOW).load).toBe("Enter the load in lb.");
    expect(validateTrip({ ...valid, load: "-5" }, NOW).load).toBe("0 to 80,000 lb.");
    expect(validateTrip({ ...valid, load: "80001" }, NOW).load).toBe("0 to 80,000 lb.");
    expect(validateTrip({ ...valid, load: "0" }, NOW)).toEqual({});
  });
});
