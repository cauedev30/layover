// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { pollWhileVisible } from "./pollWhileVisible";
import { resetVisibility, setVisibility } from "./testVisibility";

beforeEach(() => {
  vi.useFakeTimers();
  resetVisibility();
});

afterEach(() => {
  vi.useRealTimers();
  resetVisibility();
});

describe("pollWhileVisible", () => {
  it("runs after the delay, and again a delay after each run ended", async () => {
    const run = vi.fn().mockResolvedValue(true);
    const stop = pollWhileVisible(run, 1000);

    await vi.advanceTimersByTimeAsync(999);
    expect(run).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(1);
    expect(run).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(1000);
    expect(run).toHaveBeenCalledTimes(2);
    stop();
  });

  it("runs at once when asked to, before any delay", async () => {
    const run = vi.fn().mockResolvedValue(true);
    const stop = pollWhileVisible(run, 1000, { immediate: true });
    await vi.advanceTimersByTimeAsync(0);
    expect(run).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(1000);
    expect(run).toHaveBeenCalledTimes(2);
    stop();
  });

  it("stops for good when a run says it is done", async () => {
    const run = vi.fn().mockResolvedValue(false);
    pollWhileVisible(run, 1000);
    await vi.advanceTimersByTimeAsync(1000);
    await vi.advanceTimersByTimeAsync(30_000);
    expect(run).toHaveBeenCalledTimes(1);

    setVisibility("hidden");
    setVisibility("visible");
    await vi.advanceTimersByTimeAsync(0);
    expect(run).toHaveBeenCalledTimes(1);
  });

  it("stops scheduling while the tab is hidden and runs at once when it is visible again", async () => {
    const run = vi.fn().mockResolvedValue(true);
    const stop = pollWhileVisible(run, 1000);
    await vi.advanceTimersByTimeAsync(1000);
    expect(run).toHaveBeenCalledTimes(1);

    setVisibility("hidden");
    await vi.advanceTimersByTimeAsync(60_000);
    expect(run).toHaveBeenCalledTimes(1);

    setVisibility("visible");
    await vi.advanceTimersByTimeAsync(0);
    expect(run).toHaveBeenCalledTimes(2);
    await vi.advanceTimersByTimeAsync(1000);
    expect(run).toHaveBeenCalledTimes(3);
    stop();
  });

  it("cancels the timer that was already waiting when the tab is hidden", async () => {
    const run = vi.fn().mockResolvedValue(true);
    pollWhileVisible(run, 1000);
    await vi.advanceTimersByTimeAsync(500);
    setVisibility("hidden");
    await vi.advanceTimersByTimeAsync(10_000);
    expect(run).not.toHaveBeenCalled();
  });

  it("lets a run that was in flight when the tab was hidden finish, and does not chain after it", async () => {
    let finish!: (again: boolean) => void;
    const run = vi.fn(() => new Promise<boolean>((resolve) => (finish = resolve)));
    pollWhileVisible(run, 1000);
    await vi.advanceTimersByTimeAsync(1000);
    expect(run).toHaveBeenCalledTimes(1);

    setVisibility("hidden");
    finish(true);
    await vi.advanceTimersByTimeAsync(60_000);
    expect(run).toHaveBeenCalledTimes(1);
  });

  it("never has two runs at once: becoming visible while one is in flight starts nothing", async () => {
    let finish!: (again: boolean) => void;
    const run = vi.fn(() => new Promise<boolean>((resolve) => (finish = resolve)));
    pollWhileVisible(run, 1000);
    await vi.advanceTimersByTimeAsync(1000);

    setVisibility("hidden");
    setVisibility("visible");
    await vi.advanceTimersByTimeAsync(5000);
    expect(run).toHaveBeenCalledTimes(1);

    finish(true);
    await vi.advanceTimersByTimeAsync(1000);
    expect(run).toHaveBeenCalledTimes(2);
  });

  it("waits for the tab when it starts hidden, and runs at once when it shows", async () => {
    setVisibility("hidden");
    const run = vi.fn().mockResolvedValue(true);
    pollWhileVisible(run, 1000);
    await vi.advanceTimersByTimeAsync(60_000);
    expect(run).not.toHaveBeenCalled();

    setVisibility("visible");
    await vi.advanceTimersByTimeAsync(0);
    expect(run).toHaveBeenCalledTimes(1);
  });

  it("makes the first run even in a hidden tab when asked to run at once", async () => {
    setVisibility("hidden");
    const run = vi.fn().mockResolvedValue(true);
    pollWhileVisible(run, 1000, { immediate: true });
    await vi.advanceTimersByTimeAsync(0);
    expect(run).toHaveBeenCalledTimes(1);

    await vi.advanceTimersByTimeAsync(60_000);
    expect(run).toHaveBeenCalledTimes(1);
  });

  it("removes its listener and its timer when stopped, even with a run in flight", async () => {
    const remove = vi.spyOn(document, "removeEventListener");
    let finish!: (again: boolean) => void;
    const run = vi.fn(() => new Promise<boolean>((resolve) => (finish = resolve)));
    const stop = pollWhileVisible(run, 1000);
    await vi.advanceTimersByTimeAsync(1000);

    stop();
    expect(remove).toHaveBeenCalledWith("visibilitychange", expect.any(Function));
    finish(true);
    await vi.advanceTimersByTimeAsync(60_000);
    setVisibility("hidden");
    setVisibility("visible");
    await vi.advanceTimersByTimeAsync(0);
    expect(run).toHaveBeenCalledTimes(1);
    remove.mockRestore();
  });
});
