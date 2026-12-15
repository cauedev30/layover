// @vitest-environment jsdom
import { act, cleanup, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, decide, getConversation, sendMessage, startConversation } from "./api";
import type { ApprovalView, ConversationView, Step } from "./api";
import { resetVisibility, setVisibility } from "./testVisibility";
import { LIVE_POLL_MS, useConversation } from "./useConversation";

vi.mock("./api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("./api")>();
  return {
    ...actual,
    getConversation: vi.fn(),
    startConversation: vi.fn(),
    sendMessage: vi.fn(),
    decide: vi.fn(),
  };
});

const getMock = vi.mocked(getConversation);
const startMock = vi.mocked(startConversation);
const sendMock = vi.mocked(sendMessage);
const decideMock = vi.mocked(decide);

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

const step = (n: number): Step => ({
  kind: "tool",
  node: "tools",
  args: {},
  duration_ms: 1,
  ok: true,
  result: `result ${n}`,
  tool: "lookup",
  turn: 1,
});
const steps = (count: number): Step[] => Array.from({ length: count }, (_, index) => step(index));

const busy = () => new ApiError("conversation_busy", "busy", 409);
const down = () => new ApiError("network_error", "down", 0);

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
  decideMock.mockReset();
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
    expect(result.current.working).toBe(true);
    await advance(LIVE_POLL_MS - 1);
    expect(getMock).toHaveBeenCalledTimes(1);
    await advance(1);

    expect(getMock).toHaveBeenCalledTimes(2);
    expect(result.current.conversation?.status).toBe("active");
    expect(result.current.working).toBe(false);
  });

  it("takes the whole conversation, and shows the failures, while a running request is not ours", async () => {
    getMock
      .mockResolvedValueOnce(view({ status: "running" }))
      .mockRejectedValueOnce(down())
      .mockResolvedValueOnce(view({ status: "running", steps: steps(2), messages: [{ role: "agent", text: "oi", articles: [] }] }));

    const { result } = renderHook(() => useConversation("c1"));
    await advance(0);
    await advance(1000);
    expect(result.current.error).toMatch(/Não foi possível falar/);

    await advance(1000);
    expect(result.current.error).toBeNull();
    expect(result.current.conversation?.steps).toHaveLength(2);
    expect(result.current.conversation?.messages).toHaveLength(1);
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

  it.each([
    ["network_error", 0],
    ["http_error", 504],
    ["service_unavailable", 503],
    ["internal_error", 500],
  ] as const)("after %s: keeps the message when the server has it, and follows the run", async (code, status) => {
    sendMock.mockRejectedValue(new ApiError(code, "lost", status));
    const { result } = await loaded();
    const accepted = view({
      status: "running",
      messages: [{ role: "passenger", text: "quero meu dinheiro", articles: [] }],
      steps: steps(2),
    });
    getMock.mockResolvedValue(accepted);

    let outcome: string | null = "pending";
    await act(async () => {
      outcome = await result.current.send("quero meu dinheiro");
    });

    // Nothing to type again: a resend would put the same message twice in the conversation.
    expect(outcome).toBeNull();
    expect(result.current.error).toBeNull();
    expect(result.current.conversation?.messages).toHaveLength(1);
    expect(result.current.conversation?.steps).toHaveLength(2);
    expect(result.current.working).toBe(true);

    getMock.mockResolvedValue({ ...accepted, status: "active" });
    await advance(LIVE_POLL_MS);
    expect(result.current.working).toBe(false);
    expect(sendMock).toHaveBeenCalledTimes(1);
  });

  it("keeps the message while the connection is still down when a live step proved it was accepted", async () => {
    const answer = deferred<ConversationView>();
    sendMock.mockReturnValue(answer.promise);
    const { result } = await loaded();
    getMock.mockResolvedValue(view({ status: "running", steps: steps(1) }));
    let outcome: string | null = "pending";
    act(() => {
      void result.current.send("oi").then((value) => (outcome = value));
    });
    await advance(LIVE_POLL_MS);

    getMock.mockRejectedValue(down());
    answer.reject(down());
    await advance(0);

    expect(outcome).toBeNull();
    expect(result.current.conversation?.messages).toHaveLength(1);
    expect(result.current.conversation?.steps).toHaveLength(1);
    expect(result.current.working).toBe(true);
  });

  it("does not ask the server again when the failure says the message was refused", async () => {
    sendMock.mockRejectedValue(new ApiError("turn_limit_reached", "limit", 409));
    const { result } = await loaded();
    getMock.mockClear();

    let outcome: string | null = null;
    await act(async () => {
      outcome = await result.current.send("oi");
    });

    expect(outcome).toBe("oi");
    expect(getMock).not.toHaveBeenCalled();
    expect(result.current.conversation?.messages).toEqual([]);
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
    expect(result.current.error).toMatch(/Decida o reembolso/);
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

// Live polling and the decision (task U2) -------------------------------------------------------------------

async function mount(initial: ConversationView) {
  getMock.mockResolvedValue(initial);
  const hook = renderHook(() => useConversation("c1"));
  await advance(0);
  getMock.mockClear();
  return hook;
}

describe("live polling during a send", () => {
  async function sending() {
    const hook = await mount(view());
    const answer = deferred<ConversationView>();
    sendMock.mockReturnValue(answer.promise);
    const sent: { outcome?: Promise<string | null> } = {};
    act(() => {
      sent.outcome = hook.result.current.send("oi");
    });
    return { ...hook, answer, sent };
  }

  it("makes the first poll 1 s after the send", async () => {
    await sending();

    await advance(LIVE_POLL_MS - 1);
    expect(getMock).not.toHaveBeenCalled();
    await advance(1);
    expect(getMock).toHaveBeenCalledTimes(1);
  });

  it("takes only the steps from a poll during the send", async () => {
    const { result } = await sending();
    getMock.mockResolvedValue(
      view({ status: "running", messages: [], steps: steps(2), usage: { input_tokens: 9, output_tokens: 9, cost_usd: 1, model_ms: 9 } }),
    );

    await advance(1000);

    expect(result.current.conversation?.steps).toHaveLength(2);
    expect(result.current.conversation?.messages).toEqual([{ role: "passenger", text: "oi", articles: [] }]);
    expect(result.current.conversation?.usage.input_tokens).toBe(0);
    expect(result.current.working).toBe(true);
    expect(result.current.sending).toBe(true);
  });

  it("never lets the steps on screen shrink", async () => {
    const { result } = await sending();
    getMock.mockResolvedValueOnce(view({ steps: steps(3) })).mockResolvedValueOnce(view({ steps: steps(1) }));

    await advance(1000);
    await advance(1000);

    expect(getMock).toHaveBeenCalledTimes(2);
    expect(result.current.conversation?.steps).toHaveLength(3);
  });

  it("discards a poll that returns after the final answer", async () => {
    const { result, answer } = await sending();
    const slow = deferred<ConversationView>();
    getMock.mockReturnValue(slow.promise);
    await advance(1000); // the poll opens

    answer.resolve(view({ steps: steps(1), messages: [{ role: "agent", text: "olá", articles: [] }] }));
    await advance(0);
    slow.resolve(view({ status: "running", steps: steps(5) }));
    await advance(0);

    expect(result.current.conversation?.steps).toHaveLength(1);
    expect(result.current.conversation?.status).toBe("active");
    expect(result.current.working).toBe(false);
  });

  it("does not poll when the answer comes in under 1 s", async () => {
    const { answer } = await sending();

    await advance(500);
    answer.resolve(view());
    await advance(0);
    await advance(10_000);

    expect(getMock).not.toHaveBeenCalled();
  });

  it("does not poll in a hidden tab", async () => {
    await sending();
    setVisibility("hidden");

    await advance(5000);

    expect(getMock).not.toHaveBeenCalled();
  });

  it("stays silent when a live poll fails, and keeps polling", async () => {
    const { result } = await sending();
    getMock.mockRejectedValue(down());

    await advance(1000);
    expect(result.current.error).toBeNull();
    await advance(1000);

    expect(getMock).toHaveBeenCalledTimes(2);
    expect(result.current.error).toBeNull();
  });

  it("goes on polling with the whole conversation when the answer says a human must decide, at 3 s", async () => {
    const { result, answer } = await sending();
    answer.resolve(awaiting());
    await advance(0);
    expect(result.current.working).toBe(false);

    getMock.mockResolvedValue(awaiting());
    await advance(2999);
    expect(getMock).not.toHaveBeenCalled();
    await advance(1);
    expect(getMock).toHaveBeenCalledTimes(1);
  });
});

describe("a send that finds the conversation busy", () => {
  it("waits 1 s, resends once without polling meanwhile, and polls 1 s after the resend", async () => {
    const { result } = await mount(view());
    const second = deferred<ConversationView>();
    sendMock.mockRejectedValueOnce(busy()).mockReturnValueOnce(second.promise);
    const sent: { outcome?: Promise<string | null> } = {};

    act(() => {
      sent.outcome = result.current.send("oi");
    });
    await advance(0);
    expect(sendMock).toHaveBeenCalledTimes(1);
    expect(result.current.error).toBeNull();
    expect(result.current.sending).toBe(true);
    expect(result.current.conversation?.messages).toHaveLength(1);

    await advance(999);
    expect(sendMock).toHaveBeenCalledTimes(1);
    expect(getMock).not.toHaveBeenCalled();
    await advance(1);
    expect(sendMock).toHaveBeenCalledTimes(2);
    expect(sendMock).toHaveBeenLastCalledWith("c1", "oi");

    await advance(999);
    expect(getMock).not.toHaveBeenCalled();
    await advance(1);
    expect(getMock).toHaveBeenCalledTimes(1);

    second.resolve(view({ messages: [{ role: "passenger", text: "oi", articles: [] }, { role: "agent", text: "olá", articles: [] }] }));
    await advance(0);
    await expect(sent.outcome).resolves.toBeNull();
    expect(result.current.error).toBeNull();
  });

  it("on a second conversation_busy keeps today's behaviour: wait error, running, polls the whole conversation", async () => {
    const { result } = await mount(view());
    sendMock.mockRejectedValue(busy());
    getMock.mockResolvedValueOnce(view({ status: "running" })).mockResolvedValue(view());

    let outcome: string | null = null;
    await act(async () => {
      const sent = result.current.send("oi").then((value) => (outcome = value));
      await vi.advanceTimersByTimeAsync(1000);
      await sent;
    });

    expect(sendMock).toHaveBeenCalledTimes(2);
    expect(outcome).toBe("oi");
    expect(result.current.error).toMatch(/Aguarde/);
    expect(result.current.conversation?.status).toBe("running");
    expect(result.current.conversation?.messages).toEqual([]);

    await advance(1000);
    expect(getMock).toHaveBeenCalledTimes(1);
    expect(result.current.conversation?.status).toBe("running");
    await advance(1000);
    expect(getMock).toHaveBeenCalledTimes(2);
    expect(result.current.conversation?.status).toBe("active");
    expect(result.current.error).toBeNull();
    await advance(30_000);
    expect(getMock).toHaveBeenCalledTimes(2);
    expect(sendMock).toHaveBeenCalledTimes(2);
  });

  it("does not resend after any other error", async () => {
    const { result } = await mount(view());
    sendMock.mockRejectedValue(down());

    let outcome: string | null = null;
    await act(async () => {
      outcome = await result.current.send("oi");
    });
    await advance(10_000);

    expect(outcome).toBe("oi");
    expect(sendMock).toHaveBeenCalledTimes(1);
  });

  it("does not resend when the person left the conversation during the wait", async () => {
    getMock.mockImplementation(async (id) => view({ id }));
    const { result, rerender } = renderHook(({ id }) => useConversation(id), { initialProps: { id: "c1" } });
    await advance(0);
    sendMock.mockRejectedValue(busy());
    const sent: { outcome?: Promise<string | null> } = {};
    act(() => {
      sent.outcome = result.current.send("oi");
    });
    await advance(0);

    rerender({ id: "c2" });
    await advance(0);
    await advance(1000);

    await expect(sent.outcome).resolves.toBe("oi");
    expect(sendMock).toHaveBeenCalledTimes(1);
    expect(result.current.error).toBeNull();
  });

  it("does not resend when the hook unmounted during the wait", async () => {
    const { result, unmount } = await mount(view());
    sendMock.mockRejectedValue(busy());
    const sent: { outcome?: Promise<string | null> } = {};
    act(() => {
      sent.outcome = result.current.send("oi");
    });
    await advance(0);

    unmount();
    await advance(1000);

    await expect(sent.outcome).resolves.toBe("oi");
    expect(sendMock).toHaveBeenCalledTimes(1);
  });
});

describe("an operation belongs to its conversation", () => {
  it("does not show another conversation as working, does not block it, and does not touch it when it ends", async () => {
    getMock.mockImplementation(async (id) => view({ id }));
    const { result, rerender } = renderHook(({ id }) => useConversation(id), { initialProps: { id: "a" } });
    await advance(0);
    const first = deferred<ConversationView>();
    const second = deferred<ConversationView>();
    sendMock.mockReturnValueOnce(first.promise).mockReturnValueOnce(second.promise);
    act(() => {
      void result.current.send("um");
    });
    expect(result.current.working).toBe(true);

    rerender({ id: "b" });
    await advance(0);
    expect(result.current.conversation?.id).toBe("b");
    expect(result.current.working).toBe(false);
    expect(result.current.sending).toBe(false);
    expect(result.current.conversation?.status).toBe("active");

    act(() => {
      void result.current.send("dois");
    });
    expect(sendMock).toHaveBeenCalledTimes(2);
    expect(sendMock).toHaveBeenLastCalledWith("b", "dois");

    await act(async () => {
      first.reject(down());
    });
    expect(result.current.error).toBeNull();
    expect(result.current.working).toBe(true); // b's own send is still going
    expect(result.current.conversation?.messages).toEqual([{ role: "passenger", text: "dois", articles: [] }]);
  });
  it("applies the answer of a send when the person left the conversation and came back before it ended", async () => {
    getMock.mockImplementation(async (id) => view({ id }));
    const { result, rerender } = renderHook(({ id }) => useConversation(id), { initialProps: { id: "a" } });
    await advance(0);
    const answer = deferred<ConversationView>();
    sendMock.mockReturnValue(answer.promise);
    const sent: { outcome?: Promise<string | null> } = {};
    act(() => {
      sent.outcome = result.current.send("oi");
    });

    rerender({ id: "b" });
    await advance(0);
    rerender({ id: "a" });
    await advance(0);
    expect(result.current.working).toBe(true);

    answer.resolve(view({ id: "a", messages: [{ role: "passenger", text: "oi", articles: [] }, { role: "agent", text: "olá", articles: [] }] }));
    await advance(0);

    await expect(sent.outcome).resolves.toBeNull();
    expect(result.current.conversation?.messages.at(-1)?.text).toBe("olá");
    expect(result.current.working).toBe(false);
  });
});

describe("decide", () => {
  const approved = {} as ApprovalView;

  it("sends the decision with a null note, then fetches the conversation, and is working until then", async () => {
    const { result } = await mount(awaiting());
    const posted = deferred<ApprovalView>();
    decideMock.mockReturnValue(posted.promise);
    getMock.mockResolvedValue(view({ steps: steps(3) }));

    act(() => {
      void result.current.decide("approve");
    });
    expect(decideMock).toHaveBeenCalledWith("r1", "approve", null);
    expect(result.current.working).toBe(true);
    expect(result.current.sending).toBe(false);
    expect(result.current.conversation?.status).toBe("running");
    expect(result.current.conversation?.pending_refund).toBeNull();
    expect(getMock).not.toHaveBeenCalled();

    await act(async () => posted.resolve(approved));
    expect(getMock).toHaveBeenCalledTimes(1);
    expect(result.current.working).toBe(false);
    expect(result.current.conversation?.status).toBe("active");
    expect(result.current.conversation?.steps).toHaveLength(3);
  });

  it("sends a rejection as reject", async () => {
    const { result } = await mount(awaiting());
    decideMock.mockResolvedValue(approved);
    getMock.mockResolvedValue(view());

    await act(async () => {
      await result.current.decide("reject");
    });

    expect(decideMock).toHaveBeenCalledWith("r1", "reject", null);
  });

  it("does nothing without a pending refund", async () => {
    const { result } = await mount(view());

    await act(async () => {
      await result.current.decide("approve");
    });

    expect(decideMock).not.toHaveBeenCalled();
    expect(result.current.working).toBe(false);
  });

  it("ignores a second click while the decision is in flight", async () => {
    const { result } = await mount(awaiting());
    decideMock.mockReturnValue(deferred<ApprovalView>().promise);

    act(() => {
      void result.current.decide("approve");
    });
    await act(async () => {
      await result.current.decide("reject");
    });

    expect(decideMock).toHaveBeenCalledTimes(1);
  });

  it("gives the text back when sending during a decision", async () => {
    const { result } = await mount(awaiting());
    decideMock.mockReturnValue(deferred<ApprovalView>().promise);
    act(() => {
      void result.current.decide("approve");
    });

    let outcome: string | null = null;
    await act(async () => {
      outcome = await result.current.send("oi");
    });

    expect(outcome).toBe("oi");
    expect(sendMock).not.toHaveBeenCalled();
  });

  it("takes the live steps during the decision, also after the POST until the fetch ends", async () => {
    const { result } = await mount(awaiting());
    const posted = deferred<ApprovalView>();
    const fetched = deferred<ConversationView>();
    decideMock.mockReturnValue(posted.promise);
    act(() => {
      void result.current.decide("approve");
    });
    getMock.mockResolvedValueOnce(view({ status: "running", steps: steps(2) }));
    await advance(1000);
    expect(result.current.conversation?.steps).toHaveLength(2);
    expect(result.current.conversation?.status).toBe("running");

    getMock.mockReturnValueOnce(fetched.promise).mockResolvedValue(view({ status: "running", steps: steps(4) }));
    await act(async () => posted.resolve(approved)); // the fetch opens
    await advance(1000); // a poll still goes on while the fetch is open
    expect(result.current.conversation?.steps).toHaveLength(4);
    expect(result.current.working).toBe(true);

    await act(async () => fetched.resolve(view({ steps: steps(6) })));
    expect(result.current.working).toBe(false);
    expect(result.current.conversation?.steps).toHaveLength(6);
  });

  it("discards a poll that was already open when the person clicked, and never has two polls open", async () => {
    const { result } = await mount(awaiting());
    const slow = deferred<ConversationView>();
    getMock.mockReturnValue(slow.promise);
    await advance(3000); // the 3 s poll opens
    expect(getMock).toHaveBeenCalledTimes(1);
    const posted = deferred<ApprovalView>();
    decideMock.mockReturnValue(posted.promise);
    act(() => {
      void result.current.decide("approve");
    });

    await advance(10_000); // the pace is now 1 s, yet the open poll is the only one
    expect(getMock).toHaveBeenCalledTimes(1);

    slow.resolve({ ...awaiting(), steps: steps(4) });
    await advance(0);
    expect(result.current.conversation?.steps).toHaveLength(0);
    expect(result.current.conversation?.status).toBe("running");
    expect(result.current.conversation?.pending_refund).toBeNull();
    expect(result.current.working).toBe(true);
  });

  describe("when the POST fails", () => {
    it("shows the failure, and the wait again, when the same request is still waiting", async () => {
      const { result } = await mount(awaiting());
      decideMock.mockRejectedValue(down());
      getMock.mockResolvedValue(awaiting());

      await act(async () => {
        await result.current.decide("approve");
      });

      expect(getMock).toHaveBeenCalledTimes(1);
      expect(result.current.error).toMatch(/Não foi possível falar/);
      expect(result.current.working).toBe(false);
      expect(result.current.conversation?.status).toBe("awaiting_approval");
      expect(result.current.conversation?.pending_refund?.request_id).toBe("r1");
    });

    it("keeps the failure through 3 s polls that still show the request, and drops it when a poll shows otherwise", async () => {
      const { result } = await mount(awaiting());
      decideMock.mockRejectedValue(down());
      getMock.mockResolvedValue(awaiting());
      await act(async () => {
        await result.current.decide("approve");
      });

      await advance(3000);
      await advance(3000);
      expect(getMock).toHaveBeenCalledTimes(3);
      expect(result.current.error).toMatch(/Não foi possível falar/);

      getMock.mockResolvedValue(view());
      await advance(3000);
      expect(result.current.error).toBeNull();
      expect(result.current.conversation?.status).toBe("active");
    });

    it("shows no error when the fetch shows the request is no longer waiting", async () => {
      const { result } = await mount(awaiting());
      decideMock.mockRejectedValue(new ApiError("approval_not_found", "gone", 404));
      getMock.mockResolvedValue(view());

      await act(async () => {
        await result.current.decide("approve");
      });

      expect(result.current.error).toBeNull();
      expect(result.current.conversation?.status).toBe("active");
    });

    it("shows the POST failure, and the wait again, when the fetch fails too", async () => {
      const { result } = await mount(awaiting());
      decideMock.mockRejectedValue(down());
      getMock.mockRejectedValue(new ApiError("service_unavailable", "db", 503));

      await act(async () => {
        await result.current.decide("approve");
      });

      expect(result.current.error).toMatch(/Não foi possível falar/);
      expect(result.current.conversation?.status).toBe("awaiting_approval");
      expect(result.current.conversation?.pending_refund?.request_id).toBe("r1");
    });

    it("keeps the decision's message when a later poll fails too, and through the poll that works", async () => {
      const { result } = await mount(awaiting());
      decideMock.mockRejectedValue(new ApiError("service_unavailable", "db", 503));
      getMock.mockResolvedValue(awaiting());
      await act(async () => {
        await result.current.decide("approve");
      });
      expect(result.current.error).toMatch(/sem banco de dados/);

      getMock.mockRejectedValueOnce(down()).mockResolvedValue(awaiting());
      await advance(3000); // the poll fails
      expect(result.current.error).toMatch(/sem banco de dados/);
      await advance(3000); // the next one works and the request still waits
      expect(result.current.error).toMatch(/sem banco de dados/);
    });

    it("forgets the failed decision when the person goes to another conversation and back", async () => {
      getMock.mockImplementation(async (id) => ({ ...awaiting(), id }));
      const { result, rerender } = renderHook(({ id }) => useConversation(id), { initialProps: { id: "a" } });
      await advance(0);
      decideMock.mockRejectedValue(down());
      await act(async () => {
        await result.current.decide("approve");
      });
      expect(result.current.error).toMatch(/Não foi possível falar/);

      rerender({ id: "b" });
      await advance(0);
      rerender({ id: "a" });
      await advance(0);
      expect(result.current.error).toBeNull();

      getMock.mockRejectedValueOnce(new ApiError("service_unavailable", "db", 503)).mockImplementation(async (id) => ({ ...awaiting(), id }));
      await advance(3000); // a poll fails: it is shown, nothing of the old decision protects the screen
      expect(result.current.error).toMatch(/sem banco de dados/);
      await advance(3000); // a poll works with the request still waiting
      expect(result.current.error).toBeNull();
    });

    it("clears the failure at the next decision", async () => {
      const { result } = await mount(awaiting());
      decideMock.mockRejectedValueOnce(down());
      getMock.mockResolvedValue(awaiting());
      await act(async () => {
        await result.current.decide("approve");
      });
      expect(result.current.error).not.toBeNull();

      decideMock.mockReturnValue(deferred<ApprovalView>().promise);
      act(() => {
        void result.current.decide("reject");
      });

      expect(result.current.error).toBeNull();
    });
  });

  it("shows the fetch's error when the POST worked and the fetch failed, and the next 3 s poll brings the real state", async () => {
    const { result } = await mount(awaiting());
    decideMock.mockResolvedValue(approved);
    getMock.mockRejectedValueOnce(new ApiError("service_unavailable", "db", 503)).mockResolvedValue(view());

    await act(async () => {
      await result.current.decide("approve");
    });
    expect(result.current.error).toMatch(/sem banco de dados/);
    expect(result.current.working).toBe(false);

    await advance(3000);
    expect(result.current.conversation?.status).toBe("active");
    expect(result.current.error).toBeNull();
  });

  it("belongs to its conversation: another one is not working and can decide, and the first one's failure does not reach it", async () => {
    getMock.mockImplementation(async (id) => ({ ...awaiting(), id }));
    const { result, rerender } = renderHook(({ id }) => useConversation(id), { initialProps: { id: "a" } });
    await advance(0);
    const posted = deferred<ApprovalView>();
    decideMock.mockReturnValueOnce(posted.promise).mockReturnValue(deferred<ApprovalView>().promise);
    act(() => {
      void result.current.decide("approve");
    });

    rerender({ id: "b" });
    await advance(0);
    expect(result.current.working).toBe(false);
    expect(result.current.conversation?.status).toBe("awaiting_approval");
    act(() => {
      void result.current.decide("approve");
    });
    expect(decideMock).toHaveBeenCalledTimes(2);

    await act(async () => posted.reject(down()));
    expect(result.current.error).toBeNull();
    expect(result.current.working).toBe(true);
  });
});
