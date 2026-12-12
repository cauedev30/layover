// @vitest-environment jsdom
import { act, cleanup, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, getConversation, sendMessage, startConversation } from "./api";
import type { ConversationView } from "./api";
import { resetVisibility, setVisibility } from "./testVisibility";
import { useConversation } from "./useConversation";

vi.mock("./api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("./api")>();
  return {
    ...actual,
    getConversation: vi.fn(),
    startConversation: vi.fn(),
    sendMessage: vi.fn(),
  };
});

const getMock = vi.mocked(getConversation);
const startMock = vi.mocked(startConversation);
const sendMock = vi.mocked(sendMessage);

function view(overrides: Partial<ConversationView> = {}): ConversationView {
  return {
    id: "c1",
    scenario_id: "delay-5h",
    status: "active",
    mode: "scripted",
    booking: {
      code: "LAY001",
      fare_cents: 124000,
      passenger_name: "Helena Duarte",
      purchased_at: "2026-11-07T12:00:00Z",
      status: "CONFIRMED",
      flight: {
        number: "VOO1001",
        origin: "GRU",
        destination: "REC",
        departure: "2026-12-07T09:00:00Z",
        delay_minutes: 300,
        status: "DELAYED",
      },
    },
    messages: [],
    pending_refund: null,
    suggested_messages: [],
    usage: { input_tokens: 0, output_tokens: 0, cost_usd: 0, model_ms: 0 },
    steps: [],
    ...overrides,
  };
}

const awaiting = () =>
  view({ status: "awaiting_approval", pending_refund: { request_id: "r1", amount_cents: 124000 } });

/** A promise the test settles by hand, to hold a request open. */
function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

async function advance(ms: number) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

beforeEach(() => {
  vi.useFakeTimers();
  getMock.mockReset();
  startMock.mockReset();
  sendMock.mockReset();
});

afterEach(() => {
  // Vitest has no globals, so Testing Library does not unmount by itself: a hook left mounted would still listen.
  cleanup();
  vi.useRealTimers();
  resetVisibility();
});

describe("loading", () => {
  it("loads the conversation when an id is given", async () => {
    getMock.mockResolvedValue(view());

    const { result } = renderHook(() => useConversation("c1"));
    await advance(0);

    expect(getMock).toHaveBeenCalledWith("c1");
    expect(result.current.conversation?.id).toBe("c1");
  });

  it("does nothing without an id", async () => {
    const { result } = renderHook(() => useConversation(null));
    await advance(10_000);

    expect(getMock).not.toHaveBeenCalled();
    expect(result.current.conversation).toBeNull();
  });

  it("shows the Portuguese error when the load fails", async () => {
    getMock.mockRejectedValue(new ApiError("conversation_not_found", "gone", 404));

    const { result } = renderHook(() => useConversation("c1"));
    await advance(0);

    expect(result.current.conversation).toBeNull();
    expect(result.current.error).toMatch(/não existe mais/);
  });
});

describe("polling", () => {
  it("polls every 3 s while awaiting approval and stops once active", async () => {
    getMock
      .mockResolvedValueOnce(awaiting()) // the load
      .mockResolvedValueOnce(awaiting()) // poll 1
      .mockResolvedValueOnce(view({ status: "active" })); // poll 2

    const { result } = renderHook(() => useConversation("c1"));
    await advance(0);
    expect(getMock).toHaveBeenCalledTimes(1);

    await advance(2999);
    expect(getMock).toHaveBeenCalledTimes(1);
    await advance(1);
    expect(getMock).toHaveBeenCalledTimes(2);

    await advance(3000);
    expect(getMock).toHaveBeenCalledTimes(3);
    expect(result.current.conversation?.status).toBe("active");

    await advance(30_000);
    expect(getMock).toHaveBeenCalledTimes(3);
  });

  it("also polls while a request is running", async () => {
    getMock.mockResolvedValueOnce(view({ status: "running" })).mockResolvedValue(view());

    const { result } = renderHook(() => useConversation("c1"));
    await advance(0);
    await advance(3000);

    expect(getMock).toHaveBeenCalledTimes(2);
    expect(result.current.conversation?.status).toBe("active");
  });

  it("does not poll an active conversation", async () => {
    getMock.mockResolvedValue(view());

    renderHook(() => useConversation("c1"));
    await advance(0); // the load answers and React renders it
    await advance(30_000);

    expect(getMock).toHaveBeenCalledTimes(1);
  });

  it("never has two requests in flight: the next one starts 3 s after the last ended", async () => {
    const slow = deferred<ConversationView>();
    getMock
      .mockResolvedValueOnce(awaiting())
      .mockReturnValueOnce(slow.promise)
      .mockResolvedValue(awaiting());

    renderHook(() => useConversation("c1"));
    await advance(0);
    await advance(3000); // poll 1 starts and stays open
    expect(getMock).toHaveBeenCalledTimes(2);

    await advance(20_000); // a long wait: still only the open request
    expect(getMock).toHaveBeenCalledTimes(2);

    slow.resolve(awaiting());
    await advance(0);
    await advance(2999);
    expect(getMock).toHaveBeenCalledTimes(2);
    await advance(1);
    expect(getMock).toHaveBeenCalledTimes(3);
  });

  it("stops polling on unmount, even with a request in flight", async () => {
    const slow = deferred<ConversationView>();
    getMock.mockResolvedValueOnce(awaiting()).mockReturnValueOnce(slow.promise);

    const { unmount } = renderHook(() => useConversation("c1"));
    await advance(0);
    await advance(3000);
    expect(getMock).toHaveBeenCalledTimes(2);

    unmount();
    slow.resolve(awaiting());
    await advance(30_000);

    expect(getMock).toHaveBeenCalledTimes(2);
  });

  it("stops polling a conversation that no longer exists", async () => {
    getMock
      .mockResolvedValueOnce(awaiting())
      .mockRejectedValueOnce(new ApiError("conversation_not_found", "gone", 404));

    const { result } = renderHook(() => useConversation("c1"));
    await advance(0);
    await advance(3000);
    await advance(30_000);

    expect(getMock).toHaveBeenCalledTimes(2);
    expect(result.current.error).toMatch(/não existe mais/);
  });

  it("keeps polling through a network failure and clears the error on the next answer", async () => {
    getMock
      .mockResolvedValueOnce(awaiting())
      .mockRejectedValueOnce(new ApiError("network_error", "down", 0))
      .mockResolvedValueOnce(awaiting());

    const { result } = renderHook(() => useConversation("c1"));
    await advance(0);
    await advance(3000);
    expect(result.current.error).toMatch(/Não foi possível falar/);

    await advance(3000);
    expect(getMock).toHaveBeenCalledTimes(3);
    expect(result.current.error).toBeNull();
  });

  it("restarts the cycle when the id changes", async () => {
    getMock.mockImplementation(async (id) => view({ id, status: "awaiting_approval" }));

    const { result, rerender } = renderHook(({ id }) => useConversation(id), {
      initialProps: { id: "a" as string | null },
    });
    await advance(0);
    rerender({ id: "b" });
    await advance(0);

    expect(result.current.conversation?.id).toBe("b");
    getMock.mockClear();
    await advance(3000);
    expect(getMock.mock.calls).toEqual([["b"]]);

    rerender({ id: null });
    getMock.mockClear();
    await advance(30_000);
    expect(getMock).not.toHaveBeenCalled();
    expect(result.current.conversation).toBeNull();
  });
});

describe("polling in a hidden tab", () => {
  it("stops polling while the tab is hidden and polls at once when it is visible again", async () => {
    getMock.mockResolvedValue(awaiting());
    renderHook(() => useConversation("c1"));
    await advance(0);
    await advance(3000);
    expect(getMock).toHaveBeenCalledTimes(2);

    setVisibility("hidden");
    await advance(60_000);
    expect(getMock).toHaveBeenCalledTimes(2);

    setVisibility("visible");
    await advance(0);
    expect(getMock).toHaveBeenCalledTimes(3);
    await advance(3000);
    expect(getMock).toHaveBeenCalledTimes(4);
  });

  it("makes the first load in a tab opened already hidden, then waits for the tab to show", async () => {
    setVisibility("hidden");
    getMock.mockResolvedValue(awaiting());

    const { result } = renderHook(() => useConversation("c1"));
    await advance(0);
    expect(result.current.conversation?.status).toBe("awaiting_approval");
    expect(getMock).toHaveBeenCalledTimes(1);

    await advance(60_000);
    expect(getMock).toHaveBeenCalledTimes(1);

    setVisibility("visible");
    await advance(0);
    expect(getMock).toHaveBeenCalledTimes(2);
  });

  it("never has two polls in flight when the tab shows while one is open", async () => {
    const slow = deferred<ConversationView>();
    getMock.mockResolvedValueOnce(awaiting()).mockReturnValueOnce(slow.promise);
    renderHook(() => useConversation("c1"));
    await advance(0);
    await advance(3000);
    expect(getMock).toHaveBeenCalledTimes(2);

    setVisibility("hidden");
    setVisibility("visible");
    await advance(10_000);
    expect(getMock).toHaveBeenCalledTimes(2);
  });

  it("does not stop a send that is in flight when the tab is hidden", async () => {
    getMock.mockResolvedValue(view());
    const slow = deferred<ConversationView>();
    sendMock.mockReturnValue(slow.promise);
    const { result } = renderHook(() => useConversation("c1"));
    await advance(0);

    let outcome: Promise<string | null> | undefined;
    act(() => {
      outcome = result.current.send("oi");
    });
    setVisibility("hidden");
    slow.resolve(view({ status: "active", messages: [{ role: "agent", text: "olá", articles: [] }] }));
    await advance(0);

    await expect(outcome).resolves.toBeNull();
    expect(result.current.conversation?.messages.at(-1)?.text).toBe("olá");
  });

  it("removes the listener on unmount: showing the tab afterwards polls nothing", async () => {
    getMock.mockResolvedValue(awaiting());
    const { unmount } = renderHook(() => useConversation("c1"));
    await advance(0);
    setVisibility("hidden");

    unmount();
    setVisibility("visible");
    await advance(30_000);

    expect(getMock).toHaveBeenCalledTimes(1);
  });
});

describe("start", () => {
  it("creates the conversation and resolves with its id, without loading it again", async () => {
    startMock.mockResolvedValue(view({ id: "new" }));

    const { result, rerender } = renderHook(({ id }) => useConversation(id), {
      initialProps: { id: null as string | null },
    });
    let id = "";
    await act(async () => {
      id = await result.current.start("delay-5h");
    });
    expect(id).toBe("new");
    expect(startMock).toHaveBeenCalledWith("delay-5h");

    rerender({ id: "new" }); // the page put the id in the URL
    await advance(0);

    expect(getMock).not.toHaveBeenCalled();
    expect(result.current.conversation?.id).toBe("new");
  });

  it("sets the error and rejects when the API fails", async () => {
    startMock.mockRejectedValue(new ApiError("service_unavailable", "db", 503));

    const { result } = renderHook(() => useConversation(null));
    await act(async () => {
      await expect(result.current.start("delay-5h")).rejects.toBeInstanceOf(ApiError);
    });

    expect(result.current.error).toMatch(/sem banco de dados/);
  });
});

describe("send", () => {
  async function loaded() {
    getMock.mockResolvedValue(view());
    const hook = renderHook(() => useConversation("c1"));
    await advance(0);
    return hook;
  }

  it("shows the text at once, then replaces the conversation with the answer", async () => {
    const answer = deferred<ConversationView>();
    sendMock.mockReturnValue(answer.promise);
    const { result } = await loaded();

    let outcome: string | null = "pending";
    act(() => {
      void result.current.send("quero meu dinheiro").then((value) => (outcome = value));
    });

    expect(result.current.sending).toBe(true);
    expect(result.current.conversation?.messages.at(-1)).toEqual({
      role: "passenger",
      text: "quero meu dinheiro",
      articles: [],
    });

    await act(async () => {
      answer.resolve(
        view({
          messages: [
            { role: "passenger", text: "quero meu dinheiro", articles: [] },
            { role: "agent", text: "claro", articles: ["21"] },
          ],
        }),
      );
    });

    expect(sendMock).toHaveBeenCalledWith("c1", "quero meu dinheiro");
    expect(result.current.sending).toBe(false);
    expect(result.current.conversation?.messages).toHaveLength(2);
    expect(outcome).toBeNull();
  });

  it("goes on to poll when the answer says the request now waits for a human", async () => {
    sendMock.mockResolvedValue(awaiting());
    getMock.mockResolvedValueOnce(view()).mockResolvedValue(view());
    const { result } = await loaded();

    await act(async () => {
      await result.current.send("reembolso");
    });
    getMock.mockClear();
    await advance(3000);

    expect(getMock).toHaveBeenCalledTimes(1);
    expect(result.current.conversation?.status).toBe("active");
  });

  it("removes the bubble, sets the error and gives the text back when the send fails", async () => {
    sendMock.mockRejectedValue(new ApiError("network_error", "down", 0));
    const { result } = await loaded();

    let outcome: string | null = null;
    await act(async () => {
      outcome = await result.current.send("quero meu dinheiro");
    });

    expect(outcome).toBe("quero meu dinheiro");
    expect(result.current.conversation?.messages).toEqual([]);
    expect(result.current.sending).toBe(false);
    expect(result.current.error).toMatch(/Não foi possível falar/);
  });

  it("on conversation_busy: sets the wait error, does not resend, and polls until active", async () => {
    sendMock.mockRejectedValue(new ApiError("conversation_busy", "busy", 409));
    const { result } = await loaded();
    getMock.mockClear();
    getMock.mockResolvedValueOnce(view({ status: "running" })).mockResolvedValue(view());

    let outcome: string | null = null;
    await act(async () => {
      outcome = await result.current.send("oi");
    });

    expect(outcome).toBe("oi");
    expect(result.current.error).toMatch(/Aguarde/);
    expect(result.current.conversation?.status).toBe("running");
    expect(result.current.conversation?.messages).toEqual([]);

    await advance(3000); // poll 1: still running
    expect(getMock).toHaveBeenCalledTimes(1);
    await advance(3000); // poll 2: active
    expect(getMock).toHaveBeenCalledTimes(2);
    expect(result.current.conversation?.status).toBe("active");
    expect(result.current.error).toBeNull();

    await advance(30_000);
    expect(getMock).toHaveBeenCalledTimes(2);
    expect(sendMock).toHaveBeenCalledTimes(1);
  });

  it("on awaiting_approval: refetches to learn the real state", async () => {
    sendMock.mockRejectedValue(new ApiError("awaiting_approval", "wait", 409));
    const { result } = await loaded();
    getMock.mockClear();
    getMock.mockResolvedValue(awaiting());

    await act(async () => {
      await result.current.send("oi");
    });

    expect(getMock).toHaveBeenCalledTimes(1);
    expect(result.current.conversation?.status).toBe("awaiting_approval");
    expect(result.current.conversation?.messages).toEqual([]);
    expect(result.current.error).toMatch(/Aguarde a decisão/);
  });

  it("ignores a second send while one is in flight", async () => {
    const answer = deferred<ConversationView>();
    sendMock.mockReturnValue(answer.promise);
    const { result } = await loaded();

    act(() => {
      void result.current.send("um");
    });
    let second: string | null = null;
    await act(async () => {
      second = await result.current.send("dois");
    });

    expect(sendMock).toHaveBeenCalledTimes(1);
    expect(second).toBe("dois");
  });
});

describe("waking", () => {
  it("turns on when the first request is still pending after 3 s, and off when it ends", async () => {
    const first = deferred<ConversationView>();
    getMock.mockReturnValue(first.promise);

    const { result } = renderHook(() => useConversation("c1"));
    await advance(2999);
    expect(result.current.waking).toBe(false);

    await advance(1);
    expect(result.current.waking).toBe(true);

    first.resolve(view());
    await advance(0);
    expect(result.current.waking).toBe(false);
  });

  it("stays off when the first request is quick", async () => {
    getMock.mockResolvedValue(view());

    const { result } = renderHook(() => useConversation("c1"));
    await advance(0);
    await advance(10_000);

    expect(result.current.waking).toBe(false);
  });

  it("only watches the first request, not the ones after it", async () => {
    getMock.mockResolvedValue(view());
    const answer = deferred<ConversationView>();
    sendMock.mockReturnValue(answer.promise);

    const { result } = renderHook(() => useConversation("c1"));
    await advance(0);
    act(() => {
      void result.current.send("oi");
    });
    await advance(10_000);

    expect(result.current.waking).toBe(false);
  });

  it("watches start() when it is the first request", async () => {
    const created = deferred<ConversationView>();
    startMock.mockReturnValue(created.promise);

    const { result } = renderHook(() => useConversation(null));
    act(() => {
      void result.current.start("delay-5h");
    });
    await advance(3000);
    expect(result.current.waking).toBe(true);

    created.resolve(view());
    await advance(0);
    expect(result.current.waking).toBe(false);
  });
});
