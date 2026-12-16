from __future__ import annotations

import base64
import copy
import json
from http.client import HTTPException
from typing import Callable
from urllib.parse import urlsplit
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
        reads_images: bool | None = None,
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
        self._reads_images = reads_images

    @property
    def model(self) -> str:
        return self._model

    def with_model(self, name: str) -> "OpenAICompatibleGateway":
        """The same endpoint and key asking another model (an admin's choice for one place): a copy, so this gateway is not changed."""
        if not isinstance(name, str) or not name.strip():
            raise RecognitionError("model is required")
        other = copy.copy(self)
        other._model = name.strip()
        return other

    @property
    def provider(self) -> str | None:
        """Who serves the endpoint, where a caller's limits differ by it ("openrouter", "deepseek"); None for any other."""
        return PROVIDER_HOSTS.get(urlsplit(self._api_base).hostname or "")

    @property
    def default_reasoning(self) -> dict | None:
        """The thinking setting a call sends when it names none of its own: reasoning_for this endpoint's provider and this model."""
        return reasoning_for(self.provider, self._model)

    @property
    def reads_images(self) -> bool:
        """Whether the model reads images (a figure of a document): as the service was told (EIP_MODEL_IMAGES), else by IMAGES_BY_MODEL."""
        if self._reads_images is not None:
            return self._reads_images
        name = self._model.lower()
        return any(self.provider == at and name.startswith(prefix) for at, prefix in IMAGES_BY_MODEL)

    @property
    def takes_reasoning(self) -> bool:
        """Whether this endpoint is told how much the model may think: OpenRouter's `reasoning` field."""
        return self.provider == "openrouter"

    def complete_json(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        timeout_seconds: float | None = None,
        max_tokens: int | None = None,
        reasoning: dict | None = None,
        images: list[dict] | None = None,
    ) -> ModelCompletion:
        """One JSON-mode completion. `max_tokens`: this call's own limit on the reply's length, thinking included (left to the provider when None).
        `reasoning`: a cap on the model's thinking, sent as OpenRouter documents it (`reasoning: {"max_tokens": N}` or `{"effort": "low"}`) and only to
        OpenRouter: another endpoint's way is not known here, so it gets none. The completion and a failure say what was `sent` of the two. A failure
        also carries the body as received (`raw`, at most RAW_KEPT characters, after any blank padding), the `finish_reason` and the token `usage`, for a
        script's own record; its message stays short. `images`: [{id, mime, data}], each sent after the request as a text part naming it ("Figure fig-1:")
        and an image part (a data URL), in the OpenAI-compatible way; only a gateway that reads_images is handed any (the callers check), and without them the
        request is as it always was."""
        user = user_prompt
        if images:
            user = [{"type": "text", "text": user_prompt}]
            for image in images:
                user.append({"type": "text", "text": f"Figure {image['id']}:"})
                user.append({"type": "image_url", "image_url": {"url": f"data:{image['mime']};base64,{base64.b64encode(image['data']).decode()}"}})
        payload = {
            "model": self._model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user},
            ],
            "response_format": {"type": "json_object"},
        }
        if self._temperature is not None:
            payload["temperature"] = self._temperature
        if max_tokens is not None:
            payload["max_tokens"] = max_tokens
        if reasoning and self.takes_reasoning:
            payload["reasoning"] = reasoning
        sent = {k: payload[k] for k in ("max_tokens", "reasoning") if k in payload}
        if images:
            sent["images"] = len(images)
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
            raise _detailed(RecognitionError(f"model request failed: {exc}"), text, finish_reason, usage, sent) from exc
        except (KeyError, IndexError, TypeError, AttributeError) as exc:
            raise _detailed(RecognitionError(_invalid(payload if text is not None else None, finish_reason)), text, finish_reason, usage, sent) from exc
        return ModelCompletion(
            provider="openai_compatible",
            model=served_model,
            content=content,
            finish_reason=finish_reason,
            usage=usage,
            sent=sent,
        )


RAW_KEPT = 20000   # characters of a failed reply's body kept with the failure
PROVIDER_HOSTS = {"openrouter.ai": "openrouter", "api.deepseek.com": "deepseek"}
# The thinking setting by provider and model name prefix, first match wins; None: the provider takes none. Measured on OpenRouter (2026-12-07):
# deepseek/deepseek-v4.1-flash does not honour reasoning.max_tokens (a cap of 1000 used 1846 tokens, a cap of 3000 used all 16000), while
# effort "low" cut the thinking by about 40% and enabled false to none.
REASONING_BY_MODEL = (
    ("openrouter", "deepseek/", {"effort": "low"}),
    ("openrouter", "", {"max_tokens": 3000}),
)


# Which models read images, by provider and model name prefix (EIP_MODEL_IMAGES=1 or 0 says so for any other endpoint or model). DeepSeek's models read none.
IMAGES_BY_MODEL = (
    ("openrouter", "anthropic/"),
    ("openrouter", "openai/"),
    ("openrouter", "google/"),
)


def reasoning_for(provider: str | None, model: str | None) -> dict | None:
    """The `reasoning` a call to `model` at `provider` sends by default (a copy), or None where the provider takes no thinking control."""
    name = (model or "").strip().lower()
    for at, prefix, setting in REASONING_BY_MODEL:
        if provider == at and name.startswith(prefix):
            return dict(setting)
    return None


def _invalid(payload: object, finish_reason: str | None) -> str:
    """The short reason for a reply with nothing to read: why the provider stopped, or the error it sent in place of a reply."""
    if finish_reason:
        return f"invalid model response (finish_reason: {finish_reason})"
    error = payload.get("error") if isinstance(payload, dict) else None
    said = error.get("message") if isinstance(error, dict) else error
    if isinstance(said, str) and said.strip():
        return f"invalid model response (error: {said.strip()[:120]})"
    return "invalid model response"


def _detailed(exc: RecognitionError, text: str | None, finish_reason: str | None, usage: dict | None, sent: dict) -> RecognitionError:
    exc.raw = text.strip()[:RAW_KEPT] if text is not None else None   # OpenRouter pads a slow reply with blank lines before the JSON
    exc.finish_reason, exc.usage, exc.sent = finish_reason, usage, sent
    return exc


def model_missing(gateway) -> str | None:
    """'no_model_key' when the service runs with no model (no key was set when it started: ontology_server.gateway_from_env), else None. The one check every
    route that asks the model refuses with (503, no_key) and the readiness answer (readiness.py) make."""
    return 'no_model_key' if gateway is None else None
