// Test helper: moves the page between visible and hidden, as a browser does when the tab changes.

export function setVisibility(state: "visible" | "hidden"): void {
  Object.defineProperty(document, "visibilityState", { configurable: true, get: () => state });
  document.dispatchEvent(new Event("visibilitychange"));
}

/** Puts the page back to visible without telling anyone (for `afterEach`). */
export function resetVisibility(): void {
  Object.defineProperty(document, "visibilityState", { configurable: true, get: () => "visible" });
}
