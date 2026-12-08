// @vitest-environment jsdom
import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError, decide as decideCall, listApprovals } from "./api";
import type { ApprovalView, RefundStatusName } from "./api";
import { useApprovals } from "./useApprovals";

vi.mock("./api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("./api")>();
  return { ...actual, listApprovals: vi.fn(), decide: vi.fn() };
});

const listMock = vi.mocked(listApprovals);
const decideMock = vi.mocked(decideCall);

function approval(overrides: Partial<ApprovalView> = {}): ApprovalView {
  return {
    id: "r1",
    conversation_id: "c1",
    tool_call_id: "t1",
    passenger_name: "Helena Duarte",
    booking_code: "LAY001",
    amount_cents: 124000,
    delay_minutes: 300,
    article: "Art. 21, I",
    basis: "DELAY",
    recommendation: "Aprovar.",
    status: "PENDING",
    created_at: "2026-12-07T17:20:00Z",
    decided_at: null,
    decision_note: null,
    executed_at: null,
    ...overrides,
  };
}

/** The server: `pending` and `all` are what the next lists answer. */
let server: { pending: ApprovalView[]; all: ApprovalView[] };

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

const calls = () => listMock.mock.calls.length;

beforeEach(() => {
  vi.useFakeTimers();
  server = { pending: [approval()], all: [approval()] };
  listMock.mockReset();
  listMock.mockImplementation((status?: RefundStatusName) =>
    Promise.resolve(status === "pending" ? server.pending : server.all),
  );
  decideMock.mockReset();
});

afterEach(() => {
  vi.useRealTimers();
});

describe("useApprovals loading and polling", () => {
  it("loads the pending and the decided lists at once", async () => {
    server.pending = [
      approval({ id: "late", created_at: "2026-12-07T18:00:00Z" }),
      approval({ id: "early" }),
    ];
    server.all = [
      ...server.pending,
      approval({ id: "done", status: "REJECTED", decided_at: "2026-12-07T16:05:00Z" }),
      approval({ id: "auto", status: "AUTO_APPROVED" }),
    ];
    const { result } = renderHook(() => useApprovals());
    expect(result.current.loaded).toBe(false);
    await advance(0);

    expect(listMock).toHaveBeenCalledWith("pending");
    expect(listMock).toHaveBeenCalledWith();
    expect(result.current.loaded).toBe(true);
    expect(result.current.pending.map((r) => r.id)).toEqual(["early", "late"]);
    expect(result.current.decided.map((r) => r.id)).toEqual(["done"]);
    expect(result.current.error).toBeNull();
  });

  it("polls every 5 seconds", async () => {
    renderHook(() => useApprovals());
    await advance(0);
    expect(calls()).toBe(2);

    await advance(4999);
    expect(calls()).toBe(2);
    await advance(1);
    expect(calls()).toBe(4);
    await advance(5000);
    expect(calls()).toBe(6);
  });

  it("never has two polls in flight: the next one starts 5 s after the previous ended", async () => {
    const slow = deferred<ApprovalView[]>();
    listMock.mockReset();
    listMock.mockImplementation(() => slow.promise);
    renderHook(() => useApprovals());
    await advance(0);
    expect(calls()).toBe(2);

    await advance(20000);
    expect(calls()).toBe(2);

    listMock.mockImplementation((status) =>
      Promise.resolve(status === "pending" ? server.pending : server.all),
    );
    slow.resolve([]);
    await advance(0);
    await advance(4999);
    expect(calls()).toBe(2);
    await advance(1);
    expect(calls()).toBe(4);
  });

  it("stops polling on unmount", async () => {
    const { unmount } = renderHook(() => useApprovals());
    await advance(0);
    unmount();
    await advance(30000);
    expect(calls()).toBe(2);
  });

  it("shows a poll error and keeps the lists it had, then recovers", async () => {
    const { result } = renderHook(() => useApprovals());
    await advance(0);

    listMock.mockImplementation(() => Promise.reject(new ApiError("network_error", "down", 0)));
    await advance(5000);
    expect(result.current.error).toMatch(/Não foi possível falar com o atendimento/);
    expect(result.current.pending).toHaveLength(1);

    listMock.mockImplementation((status) =>
      Promise.resolve(status === "pending" ? server.pending : server.all),
    );
    await advance(5000);
    expect(result.current.error).toBeNull();
  });
});

describe("useApprovals decide", () => {
  it("sends one request for a double click and keeps the id in `deciding` meanwhile", async () => {
    const pending = deferred<ApprovalView>();
    decideMock.mockReturnValue(pending.promise);
    const { result } = renderHook(() => useApprovals());
    await advance(0);

    await act(async () => {
      void result.current.decide("r1", "approve", "ok");
      void result.current.decide("r1", "approve", "ok");
    });
    expect(decideMock).toHaveBeenCalledTimes(1);
    expect(decideMock).toHaveBeenCalledWith("r1", "approve", "ok");
    expect(result.current.deciding.has("r1")).toBe(true);

    server.pending = [];
    server.all = [
      approval({
        status: "EXECUTED",
        decided_at: "2026-12-07T17:31:00Z",
        executed_at: "2026-12-07T17:32:00Z",
      }),
    ];
    await act(async () => {
      pending.resolve(server.all[0]);
    });
    await advance(0);
    expect(result.current.deciding.size).toBe(0);
  });

  it("sends an empty note as null", async () => {
    decideMock.mockResolvedValue(approval({ status: "REJECTED" }));
    const { result } = renderHook(() => useApprovals());
    await advance(0);
    await act(async () => {
      await result.current.decide("r1", "reject", "   ");
    });
    expect(decideMock).toHaveBeenCalledWith("r1", "reject", null);
  });

  it("refreshes the lists at once after a decision", async () => {
    decideMock.mockResolvedValue(
      approval({ status: "APPROVED", decided_at: "2026-12-07T17:31:00Z" }),
    );
    const { result } = renderHook(() => useApprovals());
    await advance(0);
    expect(result.current.pending).toHaveLength(1);

    server.pending = [];
    server.all = [approval({ status: "APPROVED", decided_at: "2026-12-07T17:31:00Z" })];
    const before = calls();
    await act(async () => {
      await result.current.decide("r1", "approve", "");
    });

    expect(calls()).toBe(before + 2);
    expect(result.current.pending).toHaveLength(0);
    expect(result.current.decided.map((r) => r.status)).toEqual(["APPROVED"]);
    expect(result.current.deciding.size).toBe(0);
    expect(result.current.error).toBeNull();
  });

  it("on error shows the message, refreshes anyway, and keeps the message through the refresh", async () => {
    decideMock.mockRejectedValue(new ApiError("approval_not_found", "gone", 404));
    const { result } = renderHook(() => useApprovals());
    await advance(0);

    // Meanwhile another tab decided it.
    server.pending = [];
    server.all = [approval({ status: "REJECTED", decided_at: "2026-12-07T17:31:00Z" })];
    const before = calls();
    await act(async () => {
      await result.current.decide("r1", "approve", "");
    });

    expect(calls()).toBe(before + 2);
    expect(result.current.error).toBe("Este pedido não existe mais.");
    expect(result.current.pending).toHaveLength(0);
    expect(result.current.deciding.size).toBe(0);
  });

  it("clears a failed decision's message once a later poll shows the request gone", async () => {
    decideMock.mockRejectedValue(new ApiError("approval_not_found", "gone", 404));
    const { result } = renderHook(() => useApprovals());
    await advance(0);

    server.pending = [];
    server.all = [approval({ status: "REJECTED", decided_at: "2026-12-07T17:31:00Z" })];
    await act(async () => {
      await result.current.decide("r1", "approve", "");
    });
    expect(result.current.error).toBe("Este pedido não existe mais.");

    await advance(5000);
    expect(result.current.error).toBeNull();
  });

  it("keeps a failed decision's message while the request is still waiting", async () => {
    decideMock.mockRejectedValue(new ApiError("internal_error", "boom", 500));
    const { result } = renderHook(() => useApprovals());
    await advance(0);

    await act(async () => {
      await result.current.decide("r1", "approve", "");
    });
    const message = result.current.error;
    expect(message).not.toBeNull();

    await advance(5000);
    expect(result.current.error).toBe(message);
  });

  it("shows a poll error once the decision's message is gone", async () => {
    decideMock.mockRejectedValue(new ApiError("approval_not_found", "gone", 404));
    const { result } = renderHook(() => useApprovals());
    await advance(0);
    server.pending = [];
    server.all = [];
    await act(async () => {
      await result.current.decide("r1", "approve", "");
    });

    await advance(5000);
    expect(result.current.error).toBeNull();

    listMock.mockImplementation(() => Promise.reject(new ApiError("network_error", "down", 0)));
    await advance(5000);
    expect(result.current.error).toMatch(/Não foi possível falar com o atendimento/);
  });

  it("a decision that arrives while a poll is in flight still ends with a fresh list", async () => {
    const stale = deferred<ApprovalView[]>();
    const { result } = renderHook(() => useApprovals());
    await advance(0);

    // The next poll starts and hangs, holding the old (pre-decision) answer.
    listMock
      .mockImplementationOnce(() => stale.promise)
      .mockImplementationOnce(() => stale.promise);
    await advance(5000);

    decideMock.mockResolvedValue(
      approval({ status: "REJECTED", decided_at: "2026-12-07T17:31:00Z" }),
    );
    server.pending = [];
    server.all = [approval({ status: "REJECTED", decided_at: "2026-12-07T17:31:00Z" })];
    let done = false;
    await act(async () => {
      void result.current.decide("r1", "reject", "").then(() => {
        done = true;
      });
    });
    expect(done).toBe(false);

    await act(async () => {
      stale.resolve([approval()]);
    });
    await advance(0);
    expect(done).toBe(true);
    expect(result.current.pending).toHaveLength(0);
  });
});
