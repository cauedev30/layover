// The polling loop both screens share: a chain of timeouts that sleeps while the tab is hidden.
// A forgotten tab would otherwise keep the container and the database awake (measured 2026-12-12).

/**
 * Calls `run`, waits `delayMs` after it ended, calls it again, and so on: never two at once.
 * `run` resolves with `false` to stop for good, and must not throw (it reports its own errors).
 *
 * While `document.visibilityState` is `"hidden"` nothing is scheduled; when the tab shows again `run` is called
 * at once. With `immediate` the first call is made now, hidden tab or not (the screen's first load); without it
 * the first call comes after `delayMs`. A run already in flight is never interrupted. Returns the function that
 * stops everything (timer and listener).
 */
export function pollWhileVisible(
  run: () => Promise<boolean>,
  delayMs: number,
  { immediate = false }: { immediate?: boolean } = {},
): () => void {
  let cancelled = false;
  let done = false;
  let running = false;
  let timer: ReturnType<typeof setTimeout> | undefined;

  const isHidden = () => document.visibilityState === "hidden";

  const schedule = () => {
    // Hidden: the `visibilitychange` listener starts the next run.
    if (!isHidden()) timer = setTimeout(tick, delayMs);
  };

  async function tick() {
    timer = undefined;
    running = true;
    let again = true;
    try {
      again = await run();
    } catch {
      // `run` handles its own errors; if one slips out, the chain keeps going.
    } finally {
      running = false;
    }
    if (!again) done = true;
    if (!cancelled && !done) schedule();
  }

  const onVisibilityChange = () => {
    if (cancelled || done) return;
    if (isHidden()) {
      clearTimeout(timer);
      timer = undefined;
    } else if (!running && timer === undefined) {
      void tick();
    }
  };

  document.addEventListener("visibilitychange", onVisibilityChange);
  if (immediate) void tick();
  else schedule();

  return () => {
    cancelled = true;
    clearTimeout(timer);
    timer = undefined;
    document.removeEventListener("visibilitychange", onVisibilityChange);
  };
}
