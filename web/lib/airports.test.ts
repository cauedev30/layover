import { describe, expect, it } from "vitest";
import { cityOf } from "./airports";

describe("cityOf", () => {
  it.each([
    ["GRU", "São Paulo"],
    ["REC", "Recife"],
    ["CNF", "Belo Horizonte"],
    ["POA", "Porto Alegre"],
    ["SSA", "Salvador"],
    ["BSB", "Brasília"],
  ])("names %s", (code, city) => {
    expect(cityOf(code)).toBe(city);
  });

  it("returns null for an unknown code", () => {
    expect(cityOf("XXX")).toBeNull();
    expect(cityOf("")).toBeNull();
  });
});
