"""Tracing in Langfuse: one session per conversation, one trace per graph run.

Langfuse groups traces into a *session*. The conversation's id is the session id, so everything a
conversation did (each passenger message, and the run that continues after a human's decision)
shows up together, with the cost and the latency summed.

Langfuse is imported only when tracing is on, in `build_tracing`. Without both keys the `Tracing`
that comes back is disabled: it has no client, hands out no handlers and its calls do nothing, so
the tests and the scripted demo never touch Langfuse.
"""

import logging
from collections.abc import Callable
from typing import Any, Protocol

from langchain_core.callbacks import BaseCallbackHandler

from layover.config import Settings
from layover.storage.conversations import Conversation

logger = logging.getLogger(__name__)


class _Flushable(Protocol):
    def flush(self) -> None: ...


class Tracing:
    """What the service needs to trace a graph run: handlers, metadata and a flush.

    Built by `build_tracing`; `Tracing()` is the disabled one.
    """

    def __init__(
        self,
        *,
        client: _Flushable | None = None,
        handler_factory: Callable[[], BaseCallbackHandler] | None = None,
    ) -> None:
        self._client = client
        self._handler_factory = handler_factory

    @property
    def enabled(self) -> bool:
        return self._handler_factory is not None

    @property
    def client(self) -> Any:
        """The Langfuse client, or None when tracing is off (the evals' mirror uses it)."""
        return self._client

    def callbacks(self) -> list[BaseCallbackHandler]:
        """A new handler for one graph run.

        Not shared between runs: Langfuse's handler links a run that resumes a paused one (same
        thread) to the paused trace, and here the resume is a trace of its own in the same session.
        """
        if self._handler_factory is None:
            return []
        return [self._handler_factory()]

    def metadata(
        self,
        conversation: Conversation,
        *,
        trace_name: str = "turn",
        approval_wait_seconds: float | None = None,
    ) -> dict[str, Any]:
        """The run's metadata. The `langfuse_*` keys are Langfuse's own: the handler turns them
        into the trace's session, name and tags; the rest stays as the trace's metadata.

        `trace_name` is `turn` for a passenger's message and `resume` for the run after a human's
        decision, which also says how long the conversation waited (`approval_wait_seconds`).
        """
        if not self.enabled:
            return {}
        metadata: dict[str, Any] = {
            "langfuse_session_id": conversation.id,
            "langfuse_trace_name": trace_name,
            "langfuse_tags": [
                f"scenario:{conversation.scenario_id}",
                f"mode:{conversation.mode.value}",
            ],
        }
        if approval_wait_seconds is not None:
            metadata["approval_wait_seconds"] = approval_wait_seconds
        return metadata

    def flush(self) -> None:
        """Send what is still queued (Langfuse sends in the background, every few seconds).

        A failure is logged and swallowed: tracing must never break a conversation.
        """
        if self._client is None:
            return
        try:
            self._client.flush()
        except Exception:
            logger.warning("flushing the Langfuse traces failed", exc_info=True)


def _filled(secret: Any) -> str | None:
    value = secret.get_secret_value().strip() if secret is not None else ""
    return value or None


def build_tracing(settings: Settings) -> Tracing:
    """Tracing on the Langfuse project in `settings`; a disabled `Tracing` without both keys.

    The keys and the address go to the SDK explicitly, from `Settings` (the SDK's own fallback to
    the environment is never needed).
    """
    public_key = _filled(settings.langfuse_public_key)
    secret_key = _filled(settings.langfuse_secret_key)
    if public_key is None or secret_key is None:
        return Tracing()

    from langfuse import Langfuse
    from langfuse.langchain import CallbackHandler

    # The client registers itself by public key; the handler finds it there. Building it opens no
    # connection: the first request happens when a trace is flushed.
    client = Langfuse(
        public_key=public_key,
        secret_key=secret_key,
        base_url=settings.langfuse_base_url.strip() or None,
    )
    return Tracing(client=client, handler_factory=lambda: CallbackHandler(public_key=public_key))
