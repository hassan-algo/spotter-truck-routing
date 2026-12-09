import { describe, expect, it } from "vitest";
import { shouldFitPlan } from "./camera";

describe("shouldFitPlan", () => {
  it("fits a new trip's plan that the map was waiting for", () => {
    expect(shouldFitPlan(true, true, false)).toBe(true);
  });

  it("leaves the camera alone for a re-plan of the same trip", () => {
    expect(shouldFitPlan(false, true, false)).toBe(false);
  });

  it("fits a plan that landed before the map ever saw its trip", () => {
    expect(shouldFitPlan(false, false, false)).toBe(true);
  });

  it("frames such a plan only once", () => {
    expect(shouldFitPlan(false, false, true)).toBe(false);
  });
});
