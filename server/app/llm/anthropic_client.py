"""Claude, behind the one call the agent needs: a structured answer to a prompt.

Uses structured outputs (``messages.parse`` with a Pydantic ``output_format``), so the
answer is validated JSON with a ``code`` field, not prose with a code block to dig out.
"""

from __future__ import annotations

import logging
import threading
from typing import TypeVar

import anthropic
from pydantic import BaseModel

from app.core.errors import LLMError, LLMRefusalError

logger = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)
MAX_TOKENS = 16000


class AnthropicLLM:
    def __init__(
        self,
        *,
        model: str,
        effort: str = "high",
        api_key: str | None = None,
        max_concurrency: int = 4,
    ) -> None:
        # api_key=None lets the SDK read ANTHROPIC_API_KEY from the environment.
        self._client = anthropic.Anthropic(api_key=api_key)
        self.model = model
        self._effort = effort
        self._slots = threading.Semaphore(max_concurrency)

    def structured(self, *, system: str, prompt: str, schema: type[T]) -> T:
        with self._slots:
            try:
                response = self._client.messages.parse(
                    model=self.model,
                    max_tokens=MAX_TOKENS,
                    output_format=schema,
                    output_config={"effort": self._effort},
                    system=system,
                    messages=[{"role": "user", "content": prompt}],
                )
            except anthropic.AuthenticationError as exc:
                raise LLMError(
                    "Anthropic rejected the API key. Set ANTHROPIC_API_KEY in server/.env, "
                    "or set LLM_PROVIDER=fake to run the recorded demo."
                ) from exc
            except anthropic.RateLimitError as exc:
                raise LLMError("Rate limited by Anthropic; lower MAX_CONCURRENCY.") from exc
            except anthropic.APIStatusError as exc:
                raise LLMError(f"Anthropic API error {exc.status_code}: {exc.message}") from exc
            except anthropic.APIConnectionError as exc:
                raise LLMError("Could not reach the Anthropic API; check your network.") from exc

        if response.stop_reason == "refusal":
            raise LLMRefusalError("Claude declined this request.")
        if response.stop_reason == "max_tokens":
            logger.warning("Response %s hit max_tokens and may be truncated", response.id)
        parsed = response.parsed_output
        if parsed is None:
            raise LLMError(f"Claude returned no {schema.__name__} (request {response.id}).")
        usage = response.usage
        logger.info(
            "%s: %s in / %s out tokens", schema.__name__, usage.input_tokens, usage.output_tokens
        )
        return parsed
