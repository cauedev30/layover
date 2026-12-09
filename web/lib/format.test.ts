import { describe, expect, it } from "vitest";
import {
  formatArticle,
  formatBRL,
  formatDate,
  formatDayTime,
  formatDelay,
  formatSeconds,
  formatTime,
  formatTokens,
  formatUSD,
  formatWaited,
} from "./format";

const SP = "America/Sao_Paulo";

describe("formatBRL", () => {
  it("writes reais with a regular space", () => {
    expect(formatBRL(124_000)).toBe("R$ 1.240,00");
    expect(formatBRL(50_000)).toBe("R$ 500,00");
    expect(formatBRL(5)).toBe("R$ 0,05");
    expect(formatBRL(0)).toBe("R$ 0,00");
  });

  it("separates thousands in large amounts", () => {
    expect(formatBRL(123_456_789)).toBe("R$ 1.234.567,89");
  });
});

describe("formatUSD", () => {
  it("shows four decimals", () => {
    expect(formatUSD(0.0021)).toBe("US$ 0,0021");
    expect(formatUSD(0)).toBe("US$ 0,0000");
    expect(formatUSD(1.5)).toBe("US$ 1,5000");
  });
});

describe("formatDelay", () => {
  it.each([
    [0, "0 min"],
    [40, "40 min"],
    [60, "1 h"],
    [300, "5 h"],
    [330, "5 h 30 min"],
  ])("%i minutes is %s", (minutes, text) => {
    expect(formatDelay(minutes)).toBe(text);
  });
});

describe("dates and times", () => {
  // 17:32 UTC is 14:32 in São Paulo (UTC-3, no daylight saving time since 2019).
  const iso = "2026-12-07T17:32:00+00:00";

  it("formatTime gives hours and minutes", () => {
    expect(formatTime(iso, SP)).toBe("14:32");
  });

  it("formatTime shows midnight as 00:xx, not 24:xx", () => {
    expect(formatTime("2026-12-07T03:05:00Z", SP)).toBe("00:05");
  });

  it("formatDayTime gives day/month and the time", () => {
    expect(formatDayTime(iso, SP)).toBe("07/12 às 14:32");
  });

  it("formatDate gives day/month/year", () => {
    expect(formatDate("2026-11-07T12:00:00Z", SP)).toBe("07/11/2026");
  });

  it("uses the time zone it is given", () => {
    expect(formatTime(iso, "UTC")).toBe("17:32");
    expect(formatDate("2026-12-08T01:00:00Z", SP)).toBe("07/12/2026");
  });
});

describe("formatArticle", () => {
  it("names the resolution for a bare article number", () => {
    expect(formatArticle("21")).toBe("Resolução 400, art. 21");
    expect(formatArticle("25-A")).toBe("Resolução 400, art. 25-A");
  });

  it("names the resolution for an article with a paragraph", () => {
    expect(formatArticle("Art. 21, I")).toBe("Resolução 400, art. 21, I");
    expect(formatArticle("Art. 21")).toBe("Resolução 400, art. 21");
  });

  it("accepts the prefix with or without the dot, abbreviated or in full", () => {
    for (const written of ["art. 21", "Art 21", "artigo 21", "Artigo 21"]) {
      expect(formatArticle(written), written).toBe("Resolução 400, art. 21");
    }
  });
});

describe("formatTokens", () => {
  it("groups thousands the pt-BR way", () => {
    expect(formatTokens(3412)).toBe("3.412");
    expect(formatTokens(87)).toBe("87");
  });
});

describe("formatSeconds", () => {
  it("turns milliseconds into seconds with one decimal and a comma", () => {
    expect(formatSeconds(4200)).toBe("4,2 s");
    expect(formatSeconds(1840)).toBe("1,8 s");
    expect(formatSeconds(0)).toBe("0,0 s");
  });
});

describe("formatWaited", () => {
  it("says how long a wait lasted, in the largest units that matter", () => {
    expect(formatWaited(45)).toBe("45 s");
    expect(formatWaited(210)).toBe("3 min 30 s");
    expect(formatWaited(3720)).toBe("1 h 2 min");
  });

  it("leaves out a unit that is zero", () => {
    expect(formatWaited(120)).toBe("2 min");
    expect(formatWaited(3600)).toBe("1 h");
    expect(formatWaited(0)).toBe("0 s");
  });

  it("rounds a fraction of a second", () => {
    expect(formatWaited(44.6)).toBe("45 s");
  });
});
