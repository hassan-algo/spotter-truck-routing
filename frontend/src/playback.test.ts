import { describe, expect, it } from "vitest";
import { advance, HOURS_PER_SECOND, playFrom } from "./playback";

describe("playback", () => {
  it("moves the hour on by a fraction each frame", () => {
    const frame = advance(3, 16, HOURS_PER_SECOND, 20); // one 60 fps frame
    expect(frame.done).toBe(false);
    expect(frame.hour).toBeCloseTo(3 + 0.016 * HOURS_PER_SECOND);
    expect(Number.isInteger(frame.hour)).toBe(false);
  });

  it("stops exactly at the arrival hour", () => {
    expect(advance(19.99, 100, HOURS_PER_SECOND, 20)).toEqual({ hour: 20, done: true });
  });

  it("plays from the start again once it has reached the end", () => {
    expect(playFrom(20, 20)).toBe(0);
    expect(playFrom(7.5, 20)).toBe(7.5);
  });
});
