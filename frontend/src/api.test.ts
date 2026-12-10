import { afterEach, describe, expect, it, vi } from "vitest";
import { checkRoad, type PlanRequest } from "./api";

const trip: PlanRequest = {
  origin: { label: "Los Angeles", lat: 34.05, lon: -118.24 },
  destination: { label: "Honolulu", lat: 21.31, lon: -157.86 },
  departure: "2026-12-10T08:00:00-08:00",
  load_lb: 35000,
  interval_mi: 25,
};

function answer(status: number, body: unknown) {
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(body), { status })));
}

describe("checkRoad", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("shows the API's own message when no road joins the places", async () => {
    const message = "There is no road between these places (for example across the sea).";
    answer(422, { error: message });
    await expect(checkRoad(trip)).rejects.toThrow(message);
  });

  it("resolves when a road exists, posting the trip to the road check", async () => {
    answer(200, { ok: true });
    await expect(checkRoad(trip)).resolves.toBeUndefined();
    const [url, init] = vi.mocked(fetch).mock.calls[0];
    expect(url).toBe("/api/route-check");
    expect(JSON.parse(String(init?.body))).toEqual(trip);
  });
});
