// @vitest-environment jsdom
import { cleanup, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import type { ConversationView } from "@/lib/api";
import { formatDayTime } from "@/lib/format";
import { BookingStrip } from "./BookingStrip";

afterEach(cleanup);

const booking = {
  code: "LAY001",
  fare_cents: 124000,
  passenger_name: "Helena Duarte",
  purchased_at: "2026-12-14T15:20:00Z",
  status: "CONFIRMED",
  flight: {
    number: "VOO1001",
    origin: "GRU",
    destination: "REC",
    departure: "2026-12-15T09:00:00Z",
    delay_minutes: 300,
    status: "DELAYED",
  },
} as ConversationView["booking"];

function strip(scenarioId = "delay-5h", overrides: Partial<ConversationView["booking"]> = {}) {
  render(<BookingStrip booking={{ ...booking, ...overrides }} scenarioId={scenarioId} />);
  return screen.getByRole("region", { name: "Sua reserva" });
}

describe("BookingStrip", () => {
  it("shows the route, the passenger, the price, the code and the situation", () => {
    const region = strip();
    const text = region.textContent ?? "";

    expect(text).toContain("GRU");
    expect(text).toContain("REC");
    expect(text).toContain("Você é Helena Duarte");
    expect(text).toContain("R$ 1.240,00");
    expect(text).toContain("LAY001");
    expect(text).toContain("Atrasado 5 h");
  });

  it("draws the arrow for the eyes only and says \"para\" to a screen reader", () => {
    const region = strip();
    const arrow = within(region).getByText("→");
    expect(arrow.getAttribute("aria-hidden")).toBe("true");
    const spoken = within(region).getByText("para");
    expect(spoken.className).toContain("sr-only");
  });

  it("states the purchase date only in the withdrawal scenario", () => {
    const region = strip("withdrawal-24h");
    expect(region.textContent).toContain(`Comprada em ${formatDayTime("2026-12-14T15:20:00Z")}`);
    cleanup();

    expect(strip("delay-5h").textContent).not.toContain("Comprada em");
    cleanup();
    expect(strip("cancelled").textContent).not.toContain("Comprada em");
  });

  it("states the departure in every scenario, after the price", () => {
    const onTime = { flight: { ...booking.flight, delay_minutes: 0, status: "ON_TIME" } } as const;
    for (const scenarioId of ["cancelled", "withdrawal-24h", "no-show"]) {
      const text = strip(scenarioId, onTime).textContent ?? "";
      const departure = `Partida ${formatDayTime("2026-12-15T09:00:00Z")}`;
      expect(text).toContain(departure);
      expect(text.indexOf("R$ 1.240,00")).toBeLessThan(text.indexOf(departure));
      cleanup();
    }
  });

  it("shows the expected departure of a delayed flight, the scheduled one plus the delay", () => {
    const text = strip("delay-5h").textContent ?? "";
    const expected = formatDayTime("2026-12-15T14:00:00Z");

    expect(text).toContain(`Partida prevista ${expected}`);
    expect(text).not.toContain(`Partida ${formatDayTime("2026-12-15T09:00:00Z")}`);
    expect(text.indexOf("R$ 1.240,00")).toBeLessThan(text.indexOf("Partida prevista"));
  });

  it("shows the scheduled departure of a cancelled flight and of one on time", () => {
    const scheduled = `Partida ${formatDayTime("2026-12-15T09:00:00Z")}`;
    for (const [scenarioId, flight] of [
      ["cancelled", { ...booking.flight, delay_minutes: 0, status: "CANCELLED" }],
      ["withdrawal-24h", { ...booking.flight, delay_minutes: 0, status: "ON_TIME" }],
    ] as const) {
      const text = strip(scenarioId, { flight }).textContent ?? "";
      expect(text).toContain(scheduled);
      expect(text).not.toContain("Partida prevista");
      cleanup();
    }
  });

  it("puts the departure before the purchase date in the withdrawal scenario", () => {
    const text = strip("withdrawal-24h").textContent ?? "";
    expect(text).toContain("Partida");
    expect(text.indexOf("Partida")).toBeLessThan(text.indexOf("Comprada em"));
  });

  it("shows the new flight's departure after a rebooking", () => {
    const text =
      strip("cancelled", {
        flight: { ...booking.flight, number: "VOO2002", departure: "2026-12-16T14:30:00Z", status: "ON_TIME" },
      }).textContent ?? "";
    expect(text).toContain(`Partida ${formatDayTime("2026-12-16T14:30:00Z")}`);
    expect(text).not.toContain(`Partida ${formatDayTime("2026-12-15T09:00:00Z")}`);
  });

  it("shows a settled booking as such", () => {
    expect(strip("delay-5h", { status: "REFUNDED" }).textContent).toContain("Reembolsado");
  });
});
