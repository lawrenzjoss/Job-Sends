"""Claude client wrapper: JSON-only calls validated by pydantic, one corrective retry, token/cost tracking."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Callable, Protocol, TypeVar

from loguru import logger
from pydantic import BaseModel, ValidationError

from .config import Settings

T = TypeVar("T", bound=BaseModel)

# USD per million tokens (input, output). Used only for the cost estimate in logs/reports.
PRICES: dict[str, tuple[float, float]] = {
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-sonnet-5": (2.00, 10.00),
    "claude-opus-5-5": (4.00, 20.00),
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-fable-5-2": (8.00, 40.00),
}
FALLBACK_BETA = "server-side-fallback-2026-07-01"


class LLMError(RuntimeError):
    """The model call failed or its output could not be used."""


class LLMRefusal(LLMError):
    """The model declined the request (stop_reason == 'refusal')."""


@dataclass
class Usage:
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    cost_usd: float = 0.0

    def add(self, model: str, usage: Any) -> None:
        if usage is None:
            return
        inp = getattr(usage, "input_tokens", 0) or 0
        out = getattr(usage, "output_tokens", 0) or 0
        cr = getattr(usage, "cache_read_input_tokens", 0) or 0
        cw = getattr(usage, "cache_creation_input_tokens", 0) or 0
        self.calls += 1
        self.input_tokens += inp + cr + cw
        self.output_tokens += out
        self.cache_read_tokens += cr
        self.cache_write_tokens += cw
        pin, pout = PRICES.get(model, (2.00, 10.00))
        self.cost_usd += (inp * pin + cw * pin * 1.25 + cr * pin * 0.10 + out * pout) / 1_000_000


class LLMClient(Protocol):
    usage: Usage

    def complete(self, *, task: str, system: str, messages: list[dict], effort: str,
                 max_tokens: int, meta: dict | None = None) -> str:
        """Return the model's text reply. `meta` carries structured inputs for the mock client."""
        ...


class AnthropicLLM:
    def __init__(self, settings: Settings):
        import anthropic

        env = settings.env
        kwargs: dict[str, Any] = {"max_retries": 4, "timeout": 180.0}
        if env.anthropic_api_key:
            kwargs["api_key"] = env.anthropic_api_key
        # Without an explicit key the SDK uses ANTHROPIC_API_KEY or an `ant auth login` profile.
        self._client = anthropic.Anthropic(**kwargs)
        self._anthropic = anthropic
        self.model = env.claude_model
        self.use_fallback = env.claude_refusal_fallback
        self.usage = Usage()

    def complete(self, *, task: str, system: str, messages: list[dict], effort: str,
                 max_tokens: int, meta: dict | None = None) -> str:
        params: dict[str, Any] = dict(
            model=self.model,
            max_tokens=max_tokens,
            # The system prompt holds the (stable) master CV, so caching it saves cost across jobs.
            system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            messages=messages,
            output_config={"effort": effort},
        )
        try:
            if self.use_fallback:
                resp = self._client.beta.messages.create(**params, betas=[FALLBACK_BETA], fallbacks="default")
            else:
                resp = self._client.messages.create(**params)
        except self._anthropic.RateLimitError as e:
            raise LLMError(f"rate limited after retries: {e.message}") from e
        except self._anthropic.APIStatusError as e:
            raise LLMError(f"API error {e.status_code}: {e.message}") from e
        except self._anthropic.APIConnectionError as e:
            raise LLMError(f"network error: {e}") from e

        self.usage.add(self.model, resp.usage)
        logger.debug("{}: {} in / {} out tokens (request {})", task, resp.usage.input_tokens,
                     resp.usage.output_tokens, getattr(resp, "_request_id", "?"))
        if resp.stop_reason == "refusal":
            details = getattr(resp, "stop_details", None)
            raise LLMRefusal(f"model declined ({getattr(details, 'category', None) or 'no category'})")
        text = "".join(b.text for b in resp.content if getattr(b, "type", "") == "text")
        if resp.stop_reason == "max_tokens":
            logger.warning("{}: reply hit max_tokens ({}); output may be cut off", task, max_tokens)
        return text


def make_llm(settings: Settings) -> LLMClient:
    if settings.mock:
        from .mock_llm import MockLLM
        return MockLLM()
    return AnthropicLLM(settings)


# ---------------------------------------------------------------- JSON helpers

def strip_fences(text: str) -> str:
    """Remove ```json fences and any prose around the outermost JSON object."""
    text = text.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, flags=re.S | re.I)
    if fence:
        text = fence.group(1).strip()
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        text = text[start:end + 1]
    return text


def parse_model(text: str, model_cls: type[T]) -> T:
    return model_cls.model_validate(json.loads(strip_fences(text)))


def complete_json(
    llm: LLMClient,
    model_cls: type[T],
    *,
    task: str,
    system: str,
    user: str,
    effort: str = "low",
    max_tokens: int = 4000,
    extra_check: Callable[[T], list[str]] | None = None,
    attempts: int = 2,
    meta: dict | None = None,
) -> T:
    """Ask for JSON, validate it with pydantic (and `extra_check`), retry once with the errors.

    Raises LLMError with the last error if no attempt produces valid output.
    """
    messages: list[dict] = [{"role": "user", "content": user}]
    last_error = ""
    for attempt in range(1, attempts + 1):
        text = llm.complete(task=task, system=system, messages=messages, effort=effort,
                            max_tokens=max_tokens, meta={**(meta or {}), "attempt": attempt})
        try:
            obj = parse_model(text, model_cls)
            problems = extra_check(obj) if extra_check else []
            if not problems:
                return obj
            last_error = "; ".join(problems)
        except (json.JSONDecodeError, ValidationError) as e:
            last_error = f"invalid JSON for the required schema: {str(e)[:800]}"
        logger.warning("{}: attempt {} rejected: {}", task, attempt, last_error[:300])
        messages = messages + [
            {"role": "assistant", "content": text or "(empty)"},
            {"role": "user", "content": (
                "Your previous reply was rejected for these reasons:\n"
                f"{last_error}\n\nReturn a corrected reply: one JSON object only, no markdown, no commentary.")},
        ]
    raise LLMError(f"{task}: no valid output after {attempts} attempts: {last_error}")
