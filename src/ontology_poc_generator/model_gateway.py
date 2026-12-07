from __future__ import annotations

import json
from http.client import HTTPException
from typing import Callable
from urllib.request import Request, urlopen

from ontology_poc_generator.recognition import ModelCompletion, RecognitionError


class OpenAICompatibleGateway:
    """Minimal JSON-mode adapter for an OpenAI-compatible chat endpoint."""

    def __init__(
        self,
        *,
        api_base: str,
        api_key: str,
        model: str,
        timeout_seconds: float = 60,
        opener: Callable[..., object] = urlopen,
        temperature: float | None = None,
    ) -> None:
        for field, value in (
            ("api_base", api_base),
            ("api_key", api_key),
            ("model", model),
        ):
            if not isinstance(value, str) or not value.strip():
                raise RecognitionError(f"{field} is required")
        if not isinstance(timeout_seconds, (int, float)) or timeout_seconds <= 0:
            raise RecognitionError("timeout_seconds must be positive")
        self._api_base = api_base.strip().rstrip("/")
        self._api_key = api_key.strip()
        self._model = model.strip()
        self._timeout_seconds = timeout_seconds
        self._opener = opener
        self._temperature = temperature

    @property
    def model(self) -> str:
        return self._model

    def complete_json(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        timeout_seconds: float | None = None,
        max_tokens: int | None = None,
    ) -> ModelCompletion:
        """One JSON-mode completion. `max_tokens`: this call's own limit on the reply's length (left to the provider when None). A failure carries the body
        as received (`raw`, at most RAW_KEPT characters), the `finish_reason` and the token `usage`, for a script's own record; its message stays short."""
        payload = {
            "model": self._model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "response_format": {"type": "json_object"},
        }
        if self._temperature is not None:
            payload["temperature"] = self._temperature
        if max_tokens is not None:
            payload["max_tokens"] = max_tokens
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        text, finish_reason, usage = None, None, None
        try:
            request = Request(
                f"{self._api_base}/chat/completions",
                data=body,
                headers={
                    "Authorization": f"Bearer {self._api_key}",
                    "Content-Type": "application/json",
                },
                method="POST",
            )
            with self._opener(request, timeout=timeout_seconds or self._timeout_seconds) as response:   # a call may ask for its own limit
                text = response.read().decode("utf-8")
            payload = json.loads(text)
            if isinstance(payload, dict):
                usage = payload.get("usage") if isinstance(payload.get("usage"), dict) else None
            choice = payload["choices"][0]
            finish_reason = choice.get("finish_reason") if isinstance(choice.get("finish_reason"), str) else None
            content = choice["message"]["content"]
            served_model = payload.get("model", self._model)
            if not isinstance(content, str) or not content.strip():
                raise TypeError("content")
            if not isinstance(served_model, str) or not served_model.strip():
                served_model = self._model
        except (
            OSError,
            UnicodeError,
            ValueError,
            HTTPException,
            json.JSONDecodeError,
        ) as exc:
            raise _detailed(RecognitionError(f"model request failed: {exc}"), text, finish_reason, usage) from exc
        except (KeyError, IndexError, TypeError, AttributeError) as exc:
            raise _detailed(RecognitionError(_invalid(payload if text is not None else None, finish_reason)), text, finish_reason, usage) from exc
        return ModelCompletion(
            provider="openai_compatible",
            model=served_model,
            content=content,
            finish_reason=finish_reason,
            usage=usage,
        )


RAW_KEPT = 20000   # characters of a failed reply's body kept with the failure


def _invalid(payload: object, finish_reason: str | None) -> str:
    """The short reason for a reply with nothing to read: why the provider stopped, or the error it sent in place of a reply."""
    if finish_reason:
        return f"invalid model response (finish_reason: {finish_reason})"
    error = payload.get("error") if isinstance(payload, dict) else None
    said = error.get("message") if isinstance(error, dict) else error
    if isinstance(said, str) and said.strip():
        return f"invalid model response (error: {said.strip()[:120]})"
    return "invalid model response"


def _detailed(exc: RecognitionError, text: str | None, finish_reason: str | None, usage: dict | None) -> RecognitionError:
    exc.raw = text[:RAW_KEPT] if text is not None else None
    exc.finish_reason, exc.usage = finish_reason, usage
    return exc
