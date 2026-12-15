// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { SiteHeader } from "./SiteHeader";

let pathname = "/";
vi.mock("next/navigation", () => ({
  usePathname: () => pathname,
}));

const REPO = "https://github.com/cauedev30/layover";

describe("SiteHeader", () => {
  afterEach(() => {
    cleanup();
  });

  it.each(["/", "/approvals"])("links to the code in a new tab on %s", (path) => {
    pathname = path;
    render(<SiteHeader />);

    const link = screen.getByRole("link", {
      name: "Código no GitHub (abre em nova aba)",
    });
    expect(link.getAttribute("href")).toBe(REPO);
    expect(link.getAttribute("target")).toBe("_blank");
    expect(link.getAttribute("rel")).toBe("noopener");
  });

  it("shows the long label on wide screens and the short one on narrow screens", () => {
    pathname = "/";
    render(<SiteHeader />);

    const link = screen.getByRole("link", {
      name: "Código no GitHub (abre em nova aba)",
    });
    const wide = link.querySelector("[data-label='wide']");
    const narrow = link.querySelector("[data-label='narrow']");
    expect(wide?.textContent).toBe("Código no GitHub");
    expect(wide?.className).toBe("hidden min-[900px]:inline");
    expect(narrow?.textContent).toBe("GitHub");
    expect(narrow?.className).toContain("min-[900px]:hidden");
  });

  it("keeps the tabs: the current one has aria-current, the other opens in a new tab", () => {
    pathname = "/approvals";
    render(<SiteHeader />);

    const current = screen.getByRole("link", { name: "Aprovações" });
    expect(current.getAttribute("aria-current")).toBe("page");
    const other = screen.getByRole("link", { name: /^Atendimento/ });
    expect(other.getAttribute("target")).toBe("_blank");
  });
});
