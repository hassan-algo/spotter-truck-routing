import { describe, expect, it } from "vitest";
import { focusOnOpen } from "./focus";

describe("focusOnOpen", () => {
  const device = (fine: boolean, wide: boolean) => (query: string) =>
    query === "(pointer: fine)" ? fine : query === "(min-width: 861px)" ? wide : false;

  it("focuses on a wide screen with a mouse", () => expect(focusOnOpen(device(true, true))).toBe(true));
  it("does not focus on a phone (touch), so no keyboard pops up", () =>
    expect(focusOnOpen(device(false, false))).toBe(false));
  it("does not focus on a touch tablet", () => expect(focusOnOpen(device(false, true))).toBe(false));
  it("does not focus on a narrow desktop window, where the form sits above the map", () =>
    expect(focusOnOpen(device(true, false))).toBe(false));
});
