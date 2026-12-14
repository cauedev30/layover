"""The real chat model, and what its tokens cost."""

from langchain_core.language_models import BaseChatModel

from layover.config import Settings

SUPPORTED_PROVIDERS = ("openai",)


def build_chat_model(settings: Settings) -> BaseChatModel:
    """The chat model named by `settings.chat_model`, written `provider:model`.

    OpenAI's `gpt-6-luna` is a reasoning model that calls tools only on the Responses API, so
    that API is chosen explicitly. With reasoning off (`none`) it accepts `temperature`, so 0 is
    set; with reasoning on it refuses any temperature, so none is sent.
    """
    return _build_model(settings, settings.chat_reasoning_effort)


def build_judge_model(settings: Settings) -> BaseChatModel:
    """The model that grades the evals: the agent's model with its own reasoning effort.

    Same provider, model, limits and timeouts as `build_chat_model` (the project has one chat
    model); only the effort differs, from `settings.judge_reasoning_effort`, so the agent is
    untouched.
    """
    return _build_model(settings, settings.judge_reasoning_effort)


def _build_model(settings: Settings, reasoning_effort: str) -> BaseChatModel:
    provider, _, name = settings.chat_model.partition(":")
    if provider not in SUPPORTED_PROVIDERS or not name:
        raise ValueError(
            f"chat model {settings.chat_model!r} is not in the form provider:model with a "
            f"supported provider (supported: {', '.join(SUPPORTED_PROVIDERS)})"
        )
    if settings.openai_api_key is None or not settings.openai_api_key.get_secret_value().strip():
        raise ValueError("the OpenAI chat model needs the OPENAI_API_KEY environment variable")
    from langchain_openai import ChatOpenAI

    return ChatOpenAI(
        model=name,
        api_key=settings.openai_api_key,
        use_responses_api=True,
        reasoning_effort=reasoning_effort,
        temperature=0 if reasoning_effort == "none" else None,
        max_tokens=settings.chat_max_output_tokens,
        timeout=settings.openai_timeout_seconds,
        max_retries=settings.openai_max_retries,
    )


# The `code` OpenAI puts on a 429 when the account has no credit left (or has reached its monthly
# limit), as opposed to `rate_limit_exceeded`, which passes in seconds.
INSUFFICIENT_QUOTA = "insufficient_quota"


def is_quota_exhausted(error: BaseException) -> bool:
    """Whether `error` is OpenAI's 429 for an account with no credit: `insufficient_quota`.

    What arrives from `ChatOpenAI.invoke` is `langchain_openai`'s `OpenAIRateLimitError`, a subclass
    of `openai.RateLimitError`: an `APIStatusError` with `status_code` 429 and the error body's
    `code` and `type` (both are `insufficient_quota` in this case; an ordinary rate limit has
    `rate_limit_exceeded`). The attributes are read instead of the class so that the scripted
    demo and the evals, which never need the SDK, do not import it through this module.
    """
    if getattr(error, "status_code", None) != 429:
        return False
    return INSUFFICIENT_QUOTA in (getattr(error, "code", None), getattr(error, "type", None))


def cost_usd(input_tokens: int, output_tokens: int, settings: Settings) -> float:
    """What the tokens cost, in US dollars.

    `output_tokens` already includes the reasoning tokens (OpenAI bills them as output). Every
    input token is priced as a fresh one: cached tokens are not tracked yet, so the number is a
    slight over-estimate.
    """
    return (
        input_tokens * settings.price_input_usd_per_mtok
        + output_tokens * settings.price_output_usd_per_mtok
    ) / 1_000_000
