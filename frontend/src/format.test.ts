import { afterEach, describe, expect, it, vi } from "vitest";
import { localInputToIso, toLocalInput } from "./format";

// Changing TZ at run time changes the zone Node's Date uses.
describe("localInputToIso", () => {
  afterEach(() => vi.unstubAllEnvs());

  const cases: [string, string][] = [
    ["UTC", "2026-12-10T08:00:00+00:00"],
    ["America/Chicago", "2026-12-10T08:00:00-06:00"], // negative whole hours
    ["Asia/Kolkata", "2026-12-10T08:00:00+05:30"], // positive half hour
    ["America/St_Johns", "2026-12-10T08:00:00-03:30"], // negative half hour
  ];
  for (const [zone, expected] of cases) {
    it(`adds the ${zone} offset`, () => {
      vi.stubEnv("TZ", zone);
      expect(localInputToIso("2026-12-10T08:00")).toBe(expected);
      expect(Date.parse(expected)).toBe(new Date("2026-12-10T08:00").getTime()); // same moment
    });
  }

  it("uses the offset of the chosen date, not of today (summer time)", () => {
    vi.stubEnv("TZ", "America/Chicago");
    expect(localInputToIso("2026-07-01T08:00")).toBe("2026-07-01T08:00:00-05:00");
  });
});

describe("toLocalInput", () => {
  afterEach(() => vi.unstubAllEnvs());

  it("shows a suggested departure from another offset in the browser's zone", () => {
    vi.stubEnv("TZ", "Asia/Karachi"); // +05:00
    // The backend answers in UTC (TIME_ZONE="UTC"), whatever offset the request was sent with.
    const value = toLocalInput(new Date("2026-12-10T15:00:00-06:00"));
    expect(value).toBe("2026-12-11T02:00");
    expect(localInputToIso(value)).toBe("2026-12-11T02:00:00+05:00"); // back to the same moment
  });
});
