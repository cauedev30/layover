import { useCallback, useSyncExternalStore } from "react";

/** The visitor's choice (open or closed) is kept here; "1" is open, "0" is closed. */
export const BACKSTAGE_STORAGE_KEY = "layover.backstage.open";

const listeners = new Set<() => void>();
// Only used when the browser refuses `localStorage` (a private window, say): the choice then lasts until reload.
let unsaved: boolean | null = null;

function subscribe(listener: () => void): () => void {
  listeners.add(listener);
  window.addEventListener("storage", listener);
  return () => {
    listeners.delete(listener);
    window.removeEventListener("storage", listener);
  };
}

function read(): boolean {
  if (unsaved !== null) return unsaved;
  try {
    return window.localStorage.getItem(BACKSTAGE_STORAGE_KEY) !== "0";
  } catch {
    return true;
  }
}

/**
 * Whether the Bastidores panel is open on a computer, and a function that flips it. The panel starts open;
 * the stored choice is read after the page mounts (the server snapshot is "open"), so there is no hydration mismatch.
 */
export function useBackstageOpen(): [boolean, () => void] {
  const open = useSyncExternalStore(subscribe, read, () => true);
  const toggle = useCallback(() => {
    const next = !read();
    try {
      window.localStorage.setItem(BACKSTAGE_STORAGE_KEY, next ? "1" : "0");
      unsaved = null;
    } catch {
      unsaved = next;
    }
    listeners.forEach((listener) => listener());
  }, []);
  return [open, toggle];
}
