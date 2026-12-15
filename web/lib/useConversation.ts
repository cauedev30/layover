// The chat screen's whole relationship with the API: load, send, decide, start, and poll. The API answers a
// send or a decision only when the graph stops, so while one of ours runs a faster poll brings the steps saved so
// far; while the conversation waits for something the passenger cannot speed up, a slower one brings all of it.

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ApiError,
  decide as decideRequest,
  describeError,
  getConversation,
  sendMessage,
  startConversation,
} from "./api";
import type { ConversationView } from "./api";
import { shouldPoll, withOptimisticMessage } from "./conversation";
import { pollWhileVisible } from "./pollWhileVisible";
import { useWaking } from "./useWaking";

/** Pause between the end of one poll and the start of the next while a human has to decide. */
export const CONVERSATION_POLL_MS = 3000;
/** The same pause while the agent works (ours or not): the steps take about 2 s, so 1 s shows each soon after it ends. */
export const LIVE_POLL_MS = 1000;
/** How long a send refused with `conversation_busy` waits before the one automatic resend. */
const RESEND_AFTER_MS = 1000;

/** Failures that do not say whether the message was accepted: the server may have it and be answering. */
const UNCERTAIN: ReadonlySet<ApiError["code"]> = new Set([
  "network_error",
  "http_error",
  "service_unavailable",
  "internal_error",
]);

const passengerMessages = (view: ConversationView) =>
  view.messages.filter((message) => message.role === "passenger").length;

type ScopedError = { scope: string | null; message: string | null };

/**
 * A send or a decision of ours. It belongs to the conversation it started in: in any other one it is invisible.
 * `polling` is false only while a refused send waits to be resent: a poll takes the conversation's lease when it is free.
 */
type Operation = { seq: number; kind: "send" | "decide"; conversationId: string; polling: boolean };

/** How the next poll behaves: ours (steps only), a request that is not ours (all of it, 1 s) or a human decision (all of it, 3 s). */
type PollMode = "ours" | "running" | "awaiting";

/** The failed decision whose error stays on screen for as long as that same request keeps waiting. */
type StickyError = { scope: string; requestId: string };

export function useConversation(conversationId: string | null) {
  const [loaded, setLoaded] = useState<ConversationView | null>(null);
  const [operation, setOperation] = useState<Operation | null>(null);
  // An error belongs to the conversation (or to the picker, scope null) it happened in, so it
  // disappears by itself when the passenger moves to another one.
  const [scopedError, setScopedError] = useState<ScopedError>({ scope: null, message: null });

  // `latest` is what the screen shows right now, also in the gap between `start()` resolving and
  // the page putting the new id in the URL. `activeId` lets a late answer see it is out of date.
  const latest = useRef<ConversationView | null>(null);
  const activeId = useRef<string | null>(conversationId);
  const alive = useRef(true);
  // The operation in flight (the state above mirrors it for rendering), and a counter that grows at every start and
  // end of an operation and at every change of conversation: a poll that sees it changed knows its answer is old.
  const current = useRef<Operation | null>(null);
  const operations = useRef(0);
  const epoch = useRef(0);
  const pollInFlight = useRef<Promise<void> | null>(null);
  const sticky = useRef<StickyError | null>(null);
  const { waking, watch: watchFirst } = useWaking();

  const commit = useCallback((view: ConversationView) => {
    latest.current = view;
    setLoaded(view);
  }, []);

  const fail = useCallback((scope: string | null, message: string | null) => {
    setScopedError({ scope, message });
  }, []);

  useEffect(() => {
    alive.current = true;
    return () => {
      alive.current = false;
    };
  }, []);

  // Load the conversation the URL names, unless `start()` already put it on screen.
  useEffect(() => {
    activeId.current = conversationId;
    epoch.current += 1;
    // A failed decision's message is not on screen any more once the passenger changes conversation.
    sticky.current = null;
    if (conversationId === null) {
      latest.current = null;
      return;
    }
    if (latest.current?.id === conversationId) return;

    let cancelled = false;
    watchFirst(getConversation(conversationId)).then(
      (view) => {
        if (cancelled) return;
        commit(view);
        fail(conversationId, null);
      },
      (error: unknown) => {
        if (!cancelled) fail(conversationId, describeError(error));
      },
    );
    return () => {
      cancelled = true;
    };
  }, [conversationId, commit, fail, watchFirst]);

  // The operation counts here only when it started in the conversation on screen.
  const ours = operation !== null && operation.conversationId === conversationId ? operation : null;
  const stored = loaded !== null && loaded.id === conversationId ? loaded : null;

  // What the screen sees while something of ours runs: the agent is working, nothing waits for a human. Only the returned
  // value is masked; the stored conversation keeps its real status, so a failed decision goes back to waiting by itself.
  const conversation = useMemo(
    () =>
      stored !== null && ours !== null ? { ...stored, status: "running" as const, pending_refund: null } : stored,
    [stored, ours],
  );
  const working = ours !== null || stored?.status === "running";

  const mode: PollMode | null =
    stored === null
      ? null
      : ours !== null
        ? ours.polling
          ? "ours"
          : null
        : shouldPoll(stored.status)
          ? stored.status === "running"
            ? "running"
            : "awaiting"
          : null;

  const beginOperation = useCallback((kind: Operation["kind"], id: string): Operation => {
    operations.current += 1;
    epoch.current += 1;
    const started = { seq: operations.current, kind, conversationId: id, polling: true };
    current.current = started;
    setOperation(started);
    return started;
  }, []);

  const updateOperation = useCallback((seq: number, patch: Partial<Operation>) => {
    if (current.current?.seq !== seq) return;
    current.current = { ...current.current, ...patch };
    setOperation(current.current);
  }, []);

  const endOperation = useCallback((seq: number) => {
    if (current.current?.seq !== seq) return;
    epoch.current += 1;
    current.current = null;
    setOperation(null);
  }, []);

  /** Whether the operation is still the one in flight and the passenger is still where it started. */
  const stillHere = useCallback(
    (started: Operation) =>
      alive.current && activeId.current === started.conversationId && current.current?.seq === started.seq,
    [],
  );

  /** A poll or load that worked clears the error, except a failed decision's while that request still waits. */
  const settleError = useCallback(
    (id: string, view: ConversationView) => {
      const kept = sticky.current;
      if (kept !== null && kept.scope === id && view.pending_refund?.request_id === kept.requestId) return;
      sticky.current = null;
      fail(id, null);
    },
    [fail],
  );

  // One poll, judged when it returns. It is old when the conversation changed or an operation started or ended since it
  // opened (the answer final or the steps it carries are then already on screen or no longer wanted): discard it whole.
  const pollOnce = useCallback(
    async (id: string, how: PollMode): Promise<boolean> => {
      // The pace may have changed with a slow poll still open: wait for it instead of opening a second one.
      const open = pollInFlight.current;
      if (open !== null) {
        await open;
        return true;
      }

      const startedAt = epoch.current;
      const request = getConversation(id);
      pollInFlight.current = request.then(
        () => undefined,
        () => undefined,
      );
      let view: ConversationView | null = null;
      let failure: unknown = null;
      try {
        view = await request;
      } catch (error) {
        failure = error;
      }
      pollInFlight.current = null;

      if (!alive.current || activeId.current !== id || epoch.current !== startedAt) return true;
      if (how === "ours") {
        // Silent on failure: the send or the decision reports its own. Only steps, and never fewer than on screen.
        const onScreen = latest.current;
        if (view !== null && onScreen !== null && onScreen.id === id && view.steps.length > onScreen.steps.length) {
          commit({ ...onScreen, steps: view.steps });
        }
        return true;
      }
      if (view !== null) {
        commit(view);
        settleError(id, view);
        return true;
      }
      // A failed decision's message stays until a poll shows its request decided: a failing poll must not replace it.
      if (sticky.current?.scope !== id) fail(id, describeError(failure));
      return !(failure instanceof ApiError && failure.status === 404);
    },
    [commit, fail, settleError],
  );

  // A timeout chain instead of an interval, so the next request starts after the previous one ended. It restarts when the
  // mode or the operation changes, which also makes the first live poll come a full second after the send or the click.
  const operationSeq = ours?.seq ?? null;
  useEffect(() => {
    if (mode === null || conversationId === null) return;
    return pollWhileVisible(
      () => pollOnce(conversationId, mode),
      mode === "awaiting" ? CONVERSATION_POLL_MS : LIVE_POLL_MS,
    );
  }, [conversationId, mode, operationSeq, pollOnce]);

  const start = useCallback(
    async (scenarioId: string): Promise<string> => {
      fail(activeId.current, null);
      try {
        const view = await watchFirst(startConversation(scenarioId));
        commit(view);
        return view.id;
      } catch (error) {
        fail(activeId.current, describeError(error));
        throw error;
      }
    },
    [commit, fail, watchFirst],
  );

  /** A send or decision of ours is already running in the conversation on screen. */
  const busyHere = useCallback(
    (id: string) => current.current !== null && current.current.conversationId === id,
    [],
  );

  /**
   * After a failure that does not say whether the message was accepted: the view to go on with when it was, or `null`.
   * Giving the text back would then invite the passenger to send the same message twice.
   */
  const acceptedAnyway = useCallback(
    async (id: string, before: ConversationView): Promise<ConversationView | null> => {
      try {
        const view = await getConversation(id);
        return passengerMessages(view) > passengerMessages(before) ? view : null;
      } catch {
        // Still no connection, but a step that arrived during the send is proof: go on polling until it comes back.
        const shown = latest.current;
        return shown !== null && shown.id === id && shown.steps.length > before.steps.length
          ? { ...shown, status: "running" }
          : null;
      }
    },
    [],
  );

  /** Resolves with `null` when the message went through, or with the text to put back. */
  const send = useCallback(
    async (text: string): Promise<string | null> => {
      const before = latest.current;
      const id = activeId.current;
      if (before === null || id === null || busyHere(id)) return text;

      sticky.current = null;
      fail(id, null);
      const started = beginOperation("send", id);
      commit(withOptimisticMessage(before, text));
      try {
        let answer: ConversationView;
        try {
          answer = await sendMessage(id, text);
        } catch (error) {
          if (!(error instanceof ApiError && error.code === "conversation_busy")) throw error;
          // The 409 says the message was not accepted, so one resend cannot duplicate it. No poll meanwhile: a poll
          // takes the conversation's lease when it is free, and the resend would then be refused again.
          updateOperation(started.seq, { polling: false });
          await new Promise((resolve) => setTimeout(resolve, RESEND_AFTER_MS));
          if (!stillHere(started)) return text;
          updateOperation(started.seq, { polling: true });
          answer = await sendMessage(id, text);
        }
        if (activeId.current === id) commit(answer);
        return null;
      } catch (error) {
        if (error instanceof ApiError && UNCERTAIN.has(error.code) && stillHere(started)) {
          const accepted = await acceptedAnyway(id, before);
          if (accepted !== null) {
            if (stillHere(started)) commit(accepted);
            return null;
          }
        }
        if (activeId.current === id) {
          fail(id, describeError(error));
          if (error instanceof ApiError && error.code === "conversation_busy") {
            // Another request holds the conversation: wait for it, do not resend again.
            commit({ ...before, status: "running" });
          } else {
            commit(before);
            if (error instanceof ApiError && error.code === "awaiting_approval") {
              await getConversation(id).then(
                (view) => {
                  if (activeId.current === id) commit(view);
                },
                () => undefined,
              );
            }
          }
        }
        return text;
      } finally {
        endOperation(started.seq);
      }
    },
    [acceptedAnyway, beginOperation, busyHere, commit, endOperation, fail, stillHere, updateOperation],
  );

  /**
   * Sends the human decision for the refund waiting in the conversation on screen, then fetches the conversation.
   * The operation lasts until that fetch ends, so the live polls go on until the real state is on screen.
   */
  const decide = useCallback(
    async (decision: "approve" | "reject"): Promise<void> => {
      const view = latest.current;
      const id = activeId.current;
      if (view === null || id === null || view.id !== id || busyHere(id)) return;
      const request = view.pending_refund;
      if (request === null) return;

      sticky.current = null;
      fail(id, null);
      const started = beginOperation("decide", id);
      let decisionFailure: unknown = null;
      try {
        try {
          await decideRequest(request.request_id, decision, null);
        } catch (error) {
          decisionFailure = error;
        }
        // After success and failure alike: someone else may have decided in the other tab.
        let fresh: ConversationView | null = null;
        let fetchFailure: unknown = null;
        try {
          fresh = await getConversation(id);
        } catch (error) {
          fetchFailure = error;
        }
        if (activeId.current !== id || !alive.current) return;

        if (fresh !== null) commit(fresh);
        const stillWaiting = fresh === null || fresh.pending_refund?.request_id === request.request_id;
        if (decisionFailure !== null && stillWaiting) {
          sticky.current = { scope: id, requestId: request.request_id };
          fail(id, describeError(decisionFailure));
        } else if (decisionFailure === null && fetchFailure !== null) {
          fail(id, describeError(fetchFailure));
        } else {
          fail(id, null);
        }
      } finally {
        endOperation(started.seq);
      }
    },
    [beginOperation, busyHere, commit, endOperation, fail],
  );

  const error = scopedError.scope === conversationId ? scopedError.message : null;
  const sending = ours?.kind === "send";

  return { conversation, working, sending, waking, error, start, send, decide };
}
