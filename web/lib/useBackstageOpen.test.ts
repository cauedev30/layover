// @vitest-environment jsdom
import { act, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { BACKSTAGE_STORAGE_KEY, useBackstageOpen } from "./useBackstageOpen";

afterEach(() => window.localStorage.clear());

describe("useBackstageOpen", () => {
  it("starts open when nothing was chosen", () => {
    const { result } = renderHook(() => useBackstageOpen());
    expect(result.current[0]).toBe(true);
  });

  it("remembers the choice in localStorage", () => {
    const { result } = renderHook(() => useBackstageOpen());
    act(() => result.current[1]());
    expect(result.current[0]).toBe(false);
    expect(window.localStorage.getItem(BACKSTAGE_STORAGE_KEY)).toBe("0");

    act(() => result.current[1]());
    expect(result.current[0]).toBe(true);
    expect(window.localStorage.getItem(BACKSTAGE_STORAGE_KEY)).toBe("1");
  });

  it("reads a stored closed choice on mount", () => {
    window.localStorage.setItem(BACKSTAGE_STORAGE_KEY, "0");
    const { result } = renderHook(() => useBackstageOpen());
    expect(result.current[0]).toBe(false);
  });
});
