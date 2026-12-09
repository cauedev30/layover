import { useSyncExternalStore } from "react";

/** The width where the page goes from one column to two (the same 900 px as the `min-[900px]` classes). */
const QUERY = "(min-width: 900px)";

function subscribe(listener: () => void): () => void {
  if (typeof window.matchMedia !== "function") return () => {};
  const query = window.matchMedia(QUERY);
  query.addEventListener("change", listener);
  return () => query.removeEventListener("change", listener);
}

function read(): boolean {
  // jsdom has no `matchMedia`: tests see the computer layout.
  return typeof window.matchMedia !== "function" || window.matchMedia(QUERY).matches;
}

/** True on a computer-width window. The panel is rendered once, in the place that fits the window. */
export function useIsDesktop(): boolean {
  return useSyncExternalStore(subscribe, read, () => true);
}
