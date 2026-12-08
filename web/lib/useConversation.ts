// The chat screen's whole relationship with the API: load, send, start, and poll while the
// conversation waits for something the passenger cannot speed up.

import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, describeError, getConversation, sendMessage, startConversation } from "./api";
import type { ConversationView } from "./api";
import { shouldPoll, withOptimisticMessage } from "./conversation";

/** Pause between the end of one poll and the start of the next. */
const POLL_MS = 3000;
/** How long the first request may take before the screen says the demo is waking up. */
const WAKING_AFTER_MS = 3000;

type ScopedError = { scope: string | null; message: string | null };

export function useConversation(conversationId: string | null) {
  const [loaded, setLoaded] = useState<ConversationView | null>(null);
  const [sending, setSending] = useState(false);
  const [waking, setWaking] = useState(false);
  // An error belongs to the conversation (or to the picker, scope null) it happened in, so it
  // disappears by itself when the passenger moves to another one.
  const [scopedError, setScopedError] = useState<ScopedError>({ scope: null, message: null });

  // `latest` is what the screen shows right now, also in the gap between `start()` resolving and
  // the page putting the new id in the URL. `activeId` lets a late answer see it is out of date.
  const latest = useRef<ConversationView | null>(null);
  const activeId = useRef<string | null>(conversationId);
  const sendingNow = useRef(false);
  const firstRequestSeen = useRef(false);

  const commit = useCallback((view: ConversationView) => {
    latest.current = view;
    setLoaded(view);
  }, []);

  const fail = useCallback((scope: string | null, message: string | null) => {
    setScopedError({ scope, message });
  }, []);

  /** Watches only the first request the page makes: a cold API can take a while to wake up. */
  const watchFirst = useCallback(<T,>(request: Promise<T>): Promise<T> => {
    if (firstRequestSeen.current) return request;
    firstRequestSeen.current = true;
    const timer = setTimeout(() => setWaking(true), WAKING_AFTER_MS);
    const done = () => {
      clearTimeout(timer);
      setWaking(false);
    };
    request.then(done, done);
    return request;
  }, []);

  // Load the conversation the URL names, unless `start()` already put it on screen.
  useEffect(() => {
    activeId.current = conversationId;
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

  const conversation = loaded !== null && loaded.id === conversationId ? loaded : null;
  const polling = conversation !== null && shouldPoll(conversation.status);

  // Poll only while the conversation waits. A timeout chain instead of an interval, so the
  // next request starts 3 s after the previous one ended and two are never in flight.
  useEffect(() => {
    if (!polling || conversationId === null) return;

    let cancelled = false;
    let timer: ReturnType<typeof setTimeout>;
    const tick = async () => {
      try {
        const view = await getConversation(conversationId);
        if (cancelled) return;
        commit(view);
        fail(conversationId, null);
      } catch (error) {
        if (cancelled) return;
        fail(conversationId, describeError(error));
        if (error instanceof ApiError && error.status === 404) return;
      }
      timer = setTimeout(tick, POLL_MS);
    };
    timer = setTimeout(tick, POLL_MS);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [conversationId, polling, commit, fail]);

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

  /** Resolves with `null` when the message went through, or with the text to put back. */
  const send = useCallback(
    async (text: string): Promise<string | null> => {
      const before = latest.current;
      const id = activeId.current;
      if (before === null || id === null || sendingNow.current) return text;

      sendingNow.current = true;
      setSending(true);
      fail(id, null);
      commit(withOptimisticMessage(before, text));
      try {
        const answer = await sendMessage(id, text);
        if (activeId.current === id) commit(answer);
        return null;
      } catch (error) {
        if (activeId.current === id) {
          fail(id, describeError(error));
          if (error instanceof ApiError && error.code === "conversation_busy") {
            // Another request holds the conversation: wait for it, do not resend.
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
        sendingNow.current = false;
        setSending(false);
      }
    },
    [commit, fail],
  );

  const error = scopedError.scope === conversationId ? scopedError.message : null;

  return { conversation, sending, waking, error, start, send };
}
