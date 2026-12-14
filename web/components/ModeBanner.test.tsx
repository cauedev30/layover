// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it } from "vitest";
import { ModeBanner } from "./ModeBanner";

afterEach(cleanup);

it("tells the visitor the conversation follows a script, without saying why", () => {
  render(<ModeBanner />);
  expect(
    screen.getByText(
      "Modo demonstração: esta conversa segue um roteiro, sem IA. Envie a fala sugerida para continuar.",
    ),
  ).toBeTruthy();
});
