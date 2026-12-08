// "The demo is waking up": a free-tier API sleeps, so the first request a visitor's browser makes
// can take a few seconds. Both the scenario list and the conversation hook watch their first one.

import { useCallback, useRef, useState } from "react";

/** How long the first request may take before the screen says the demo is waking up. */
export const WAKING_AFTER_MS = 3000;

export function useWaking() {
  const [waking, setWaking] = useState(false);
  const watched = useRef(false);

  /** Passes the request through; only the first one it sees is timed. */
  const watch = useCallback(<T,>(request: Promise<T>): Promise<T> => {
    if (watched.current) return request;
    watched.current = true;
    const timer = setTimeout(() => setWaking(true), WAKING_AFTER_MS);
    const done = () => {
      clearTimeout(timer);
      setWaking(false);
    };
    request.then(done, done);
    return request;
  }, []);

  return { waking, watch };
}
