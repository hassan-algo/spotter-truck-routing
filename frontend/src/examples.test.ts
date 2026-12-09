import { describe, expect, it } from "vitest";
import { exampleOnLoad } from "./examples";

describe("exampleOnLoad", () => {
  it("plans Denver → Billings when the address has no ?trip=", () => {
    expect(exampleOnLoad("")?.slug).toBe("denver-billings");
    expect(exampleOnLoad("?utm_source=mail")?.slug).toBe("denver-billings");
  });

  it("plans the example named by ?trip=", () => {
    expect(exampleOnLoad("?trip=cheyenne-slc")?.slug).toBe("cheyenne-slc");
    expect(exampleOnLoad("?trip=denver-billings")?.slug).toBe("denver-billings");
    expect(exampleOnLoad("?trip=NY-LA")?.slug).toBe("ny-la");
  });

  it("opens on an empty map for any other trip", () => {
    expect(exampleOnLoad("?trip=none")).toBeNull();
    expect(exampleOnLoad("?trip=")).toBeNull();
  });
});
