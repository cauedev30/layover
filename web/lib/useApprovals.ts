// The approvals screen's whole relationship with the API: list the requests every 5 s (one request;
// the waiting and the decided ones come from the same answer) and send the approver's decision.

import { useCallback, useEffect, useRef, useState } from "react";
import { decide as decideRequest, describeError, listApprovals } from "./api";
import type { ApprovalView } from "./api";
import { decidedByHuman, oldestFirst } from "./approvals";
import { pollWhileVisible } from "./pollWhileVisible";
import { useWaking } from "./useWaking";

/** Pause between the end of one poll and the start of the next. */
export const APPROVALS_POLL_MS = 5000;

export function useApprovals() {
  const [pending, setPending] = useState<ApprovalView[]>([]);
  const [decided, setDecided] = useState<ApprovalView[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [deciding, setDeciding] = useState<ReadonlySet<string>>(new Set());
  // Two messages, so a refresh that works does not wipe a decision that failed. The failed
  // decision's message remembers its request: it goes away when a later poll no longer lists
  // that request as waiting (decided in another tab), and stays while the card is still there.
  const [loadError, setLoadError] = useState<string | null>(null);
  const [decideError, setDecideError] = useState<{ id: string; message: string } | null>(null);
  const { waking, watch: watchFirst } = useWaking();

  const alive = useRef(true);
  const inflight = useRef<Promise<void> | null>(null);
  const again = useRef(false);
  const decidingNow = useRef(new Set<string>());

  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);

  const load = useCallback(() => watchFirst(listApprovals()), [watchFirst]);

  /**
   * One request at a time. Asking while one is in flight does not start a second: it asks for
   * one more round when the first ends (what the first saw may predate the change that made us ask),
   * and the returned promise settles only after that round.
   */
  const refresh = useCallback((): Promise<void> => {
    if (inflight.current !== null) {
      again.current = true;
      return inflight.current;
    }
    const run = (async () => {
      try {
        do {
          again.current = false;
          try {
            const all = await load();
            if (!alive.current) return;
            if (again.current) continue; // a fresher answer is already on its way
            const waiting = all.filter((request) => request.status === "PENDING");
            setPending(oldestFirst(waiting));
            setDecided(decidedByHuman(all));
            setLoaded(true);
            setLoadError(null);
            setDecideError((current) =>
              current !== null && waiting.some((request) => request.id === current.id)
                ? current
                : null,
            );
          } catch (error) {
            if (!alive.current) return;
            setLoadError(describeError(error));
          }
        } while (again.current && alive.current);
      } finally {
        inflight.current = null;
      }
    })();
    inflight.current = run;
    return run;
  }, [load]);

  // A timeout chain instead of an interval: the next poll starts 5 s after the previous one ended. A hidden tab
  // does not poll; the first load is made anyway, and the next poll comes when the tab shows again.
  useEffect(
    () =>
      pollWhileVisible(
        async () => {
          await refresh();
          return true;
        },
        APPROVALS_POLL_MS,
        { immediate: true },
      ),
    [refresh],
  );

  const decide = useCallback(
    async (requestId: string, decision: "approve" | "reject", note: string): Promise<void> => {
      if (decidingNow.current.has(requestId)) return;
      decidingNow.current.add(requestId);
      setDeciding(new Set(decidingNow.current));
      setDecideError(null);
      let failure: string | null = null;
      try {
        await decideRequest(requestId, decision, note.trim() === "" ? null : note.trim());
      } catch (error) {
        failure = describeError(error);
      }
      // After success and after failure alike: a request another tab already decided must leave the screen.
      try {
        await refresh();
      } finally {
        decidingNow.current.delete(requestId);
        if (alive.current) {
          setDeciding(new Set(decidingNow.current));
          // Set after the refresh, so that refresh (which may already show the request gone) does not erase it.
          if (failure !== null) setDecideError({ id: requestId, message: failure });
        }
      }
    },
    [refresh],
  );

  return {
    pending,
    decided,
    loaded,
    waking,
    deciding,
    error: decideError?.message ?? loadError,
    decide,
  };
}
