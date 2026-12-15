// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { MessageView } from "@/lib/api";
import { MessageBubble } from "./MessageBubble";

afterEach(cleanup);

const agent: MessageView = { role: "agent", text: "Pelo Art. 21, você pode escolher.", articles: ["21", "29"] };

function bubble(canOpen: (article: string) => boolean) {
  const onOpenArticle = vi.fn();
  render(<MessageBubble message={agent} canOpen={canOpen} onOpenArticle={onOpenArticle} />);
  return { onOpenArticle };
}

describe("MessageBubble articles", () => {
  it("makes an article a button when the panel has its passage, and says where it leads", () => {
    const { onOpenArticle } = bubble((article) => article === "21");

    const button = screen.getByRole("button", { name: "Resolução 400, art. 21, ver o trecho nos Bastidores" });
    fireEvent.click(button);
    expect(onOpenArticle).toHaveBeenCalledExactlyOnceWith("21");
  });

  it("keeps a plain label for an article the panel does not have", () => {
    bubble((article) => article === "21");

    expect(screen.getByText("Resolução 400, art. 29")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /art\. 29/ })).toBeNull();
    expect(screen.getAllByRole("button")).toHaveLength(1);
  });

  it("shows only labels when no passage is known", () => {
    bubble(() => false);
    expect(screen.queryByRole("button")).toBeNull();
    expect(screen.getByText("Resolução 400, art. 21")).toBeTruthy();
  });

  it("shows the passenger's message with no articles", () => {
    render(
      <MessageBubble
        message={{ role: "passenger", text: "Oi", articles: [] }}
        canOpen={() => false}
        onOpenArticle={vi.fn()}
      />,
    );
    expect(screen.getByText("Oi")).toBeTruthy();
  });
});
