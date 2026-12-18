// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { listScenarios } from "@/lib/api";
import type { Scenario } from "@/lib/api";
import { ScenarioPicker } from "./ScenarioPicker";

vi.mock("@/lib/api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/api")>();
  return { ...actual, listScenarios: vi.fn() };
});

function scenario(id: string, title: string): Scenario {
  return {
    id,
    title,
    description: `Descrição de ${title}`,
    origin: "GRU",
    destination: "REC",
    booking_code: "LAY001",
    suggested_messages: [],
  };
}

const delay5h = scenario("delay-5h", "Voo atrasou 5 horas");
const cancelled = scenario("cancelled", "Voo cancelado");
const withdrawal = scenario("withdrawal-24h", "Arrependimento em 24 horas");
const delay40 = scenario("delay-40min", "Voo atrasou 40 minutos");

async function renderPicker(list: Scenario[], onStart = vi.fn()) {
  vi.mocked(listScenarios).mockResolvedValue(list);
  render(<ScenarioPicker starting={null} waking={false} error={null} onStart={onStart} />);
  await screen.findByText(list[0].title);
  return onStart;
}

function card(id: string) {
  const found = document.querySelector<HTMLElement>(`[data-scenario-id="${id}"]`);
  if (!found) throw new Error(`no card for ${id}`);
  return found;
}

describe("ScenarioPicker", () => {
  beforeEach(() => {
    vi.mocked(listScenarios).mockReset();
  });
  afterEach(() => {
    cleanup();
  });

  it("states what the demo is and what to do", async () => {
    await renderPicker([delay5h, cancelled]);

    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe(
      "Um agente de IA que resolve problemas de voo e só paga um reembolso alto se uma pessoa aprovar.",
    );
    expect(
      screen.getByText(
        "Agente em LangGraph com RAG, human-in-the-loop e estado salvo em PostgreSQL. A companhia é fictícia, as regras são as da ANAC e o passageiro é você.",
      ),
    ).toBeTruthy();
  });

  it("tells a visitor who reads English where the overview is", async () => {
    await renderPicker([delay5h, cancelled]);

    const note = document.querySelector<HTMLElement>('[lang="en"]');
    expect(note?.textContent).toBe(
      "Demo in Portuguese: it follows Brazil's aviation rules (ANAC Resolution 400). English overview on GitHub →",
    );
    const link = screen.getByRole("link", { name: /English overview on GitHub/ });
    expect(link.getAttribute("href")).toBe("https://github.com/cauedev30/layover#readme");
    expect(link.getAttribute("target")).toBe("_blank");
  });

  it("says that each card is a test case", async () => {
    await renderPicker([delay5h, cancelled]);

    expect(screen.getByRole("heading", { level: 2, name: "Escolha um caso de teste" })).toBeTruthy();
  });

  it("numbers the cards in the order the API sends them", async () => {
    await renderPicker([cancelled, withdrawal, delay5h, delay40]);

    const cards = Array.from(document.querySelectorAll("[data-scenario-id]"));
    expect(cards.map((el) => el.getAttribute("data-scenario-id"))).toEqual([
      "cancelled",
      "withdrawal-24h",
      "delay-5h",
      "delay-40min",
    ]);
    expect(cards.map((el) => el.textContent?.match(/Caso \d+/)?.[0])).toEqual([
      "Caso 1",
      "Caso 2",
      "Caso 3",
      "Caso 4",
    ]);
  });

  it("highlights no card: the four look the same", async () => {
    await renderPicker([delay5h, cancelled, withdrawal, delay40]);

    expect(screen.queryByText("Comece por aqui")).toBeNull();
    const looks = new Set(
      Array.from(document.querySelectorAll("[data-scenario-id]")).map((el) => el.className),
    );
    expect(looks.size).toBe(1);
  });

  it("starts the scenario that was clicked", async () => {
    const onStart = await renderPicker([delay5h, cancelled]);

    await act(async () => {
      fireEvent.click(card("cancelled"));
    });

    expect(onStart).toHaveBeenCalledTimes(1);
    expect(onStart).toHaveBeenCalledWith("cancelled");
  });
});
