import io
import json
import unittest
from pathlib import Path

from ontology_poc_generator.model_gateway import OpenAICompatibleGateway
from ontology_poc_generator.recognition import RecognitionError


class FakeResponse:
    def __init__(self, payload: dict[str, object]) -> None:
        self.payload = payload

    def __enter__(self) -> "FakeResponse":
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def read(self) -> bytes:
        return json.dumps(self.payload).encode("utf-8")


class OpenAICompatibleGatewayTest(unittest.TestCase):
    def test_posts_json_mode_without_exposing_key_in_body(self) -> None:
        observed: dict[str, object] = {}

        def opener(request: object, timeout: float) -> FakeResponse:
            observed["request"] = request
            observed["timeout"] = timeout
            return FakeResponse(
                {
                    "model": "served-model",
                    "choices": [{"message": {"content": '{"schema":"ok"}'}}],
                }
            )

        gateway = OpenAICompatibleGateway(
            api_base="https://models.example/v1/",
            api_key="secret-value",
            model="configured-model",
            timeout_seconds=12,
            opener=opener,
        )

        completion = gateway.complete_json(
            system_prompt="system",
            user_prompt="user",
        )

        request = observed["request"]
        body = json.loads(request.data.decode("utf-8"))
        self.assertEqual(request.full_url, "https://models.example/v1/chat/completions")
        self.assertEqual(request.headers["Authorization"], "Bearer secret-value")
        self.assertNotIn("secret-value", request.data.decode("utf-8"))
        self.assertEqual(body["response_format"], {"type": "json_object"})
        self.assertEqual(body["model"], "configured-model")
        self.assertEqual(observed["timeout"], 12)
        self.assertEqual(completion.model, "served-model")
        self.assertEqual(completion.content, '{"schema":"ok"}')

    def test_invalid_provider_response_fails_loudly(self) -> None:
        gateway = OpenAICompatibleGateway(
            api_base="https://models.example/v1",
            api_key="secret-value",
            model="configured-model",
            opener=lambda request, timeout: FakeResponse({"choices": []}),
        )

        with self.assertRaisesRegex(RecognitionError, "invalid model response"):
            gateway.complete_json(system_prompt="system", user_prompt="user")

    def test_network_failure_is_wrapped_without_key(self) -> None:
        def failing_opener(request: object, timeout: float) -> object:
            raise OSError("connection refused")

        gateway = OpenAICompatibleGateway(
            api_base="https://models.example/v1",
            api_key="secret-value",
            model="configured-model",
            opener=failing_opener,
        )

        with self.assertRaisesRegex(RecognitionError, "model request failed") as raised:
            gateway.complete_json(system_prompt="system", user_prompt="user")
        self.assertNotIn("secret-value", str(raised.exception))

    def test_invalid_request_url_is_wrapped_as_recognition_error(self) -> None:
        gateway = OpenAICompatibleGateway(
            api_base="https://models.example/invalid\npath",
            api_key="secret-value",
            model="configured-model",
        )

        with self.assertRaisesRegex(RecognitionError, "model request failed") as raised:
            gateway.complete_json(system_prompt="system", user_prompt="user")
        self.assertIs(type(raised.exception), RecognitionError)


class GatewayTemperatureTest(unittest.TestCase):
    """The service builds its gateway with temperature=0 (ontology_server); a gateway built without one leaves the field out."""
    def body(self, **kw) -> dict:
        sent: dict = {}

        def opener(request: object, timeout: float) -> FakeResponse:
            sent.update(json.loads(request.data.decode("utf-8")))
            return FakeResponse({"model": "m", "choices": [{"message": {"content": "{}"}}]})

        OpenAICompatibleGateway(api_base="https://models.example/v1", api_key="k", model="m", opener=opener, **kw) \
            .complete_json(system_prompt="s", user_prompt="u")
        return sent

    def test_temperature_is_sent_only_when_set(self) -> None:
        self.assertNotIn("temperature", self.body())
        self.assertEqual(self.body(temperature=0)["temperature"], 0)
        self.assertEqual(self.body(temperature=0.3)["temperature"], 0.3)


USAGE = {"prompt_tokens": 4120, "completion_tokens": 8192, "total_tokens": 12312}


class ReplyDetailsTest(unittest.TestCase):
    """The first real-model rule-drafter run: two calls came back as "invalid model response" and nothing was kept to read. A call may now set its own
    output limit, and the body as received (at most 20,000 characters), the finish reason and the token usage travel with the failure; the reason a person
    reads stays short."""

    def gateway(self, body: dict, sent: dict | None = None) -> OpenAICompatibleGateway:
        def opener(request: object, timeout: float) -> FakeResponse:
            if sent is not None:
                sent.update(json.loads(request.data.decode("utf-8")))
            return FakeResponse(body)

        return OpenAICompatibleGateway(api_base="https://models.example/v1", api_key="secret-value", model="m", opener=opener)

    def failure(self, body: dict) -> RecognitionError:
        with self.assertRaises(RecognitionError) as raised:
            self.gateway(body).complete_json(system_prompt="s", user_prompt="u")
        return raised.exception

    def test_max_tokens_is_sent_only_when_a_call_asks_for_it(self) -> None:
        ok = {"model": "m", "choices": [{"finish_reason": "stop", "message": {"content": "{}"}}]}
        sent: dict = {}
        self.gateway(ok, sent).complete_json(system_prompt="s", user_prompt="u")
        self.assertNotIn("max_tokens", sent)
        self.gateway(ok, sent).complete_json(system_prompt="s", user_prompt="u", max_tokens=8192)
        self.assertEqual(sent["max_tokens"], 8192)

    def test_an_empty_reply_cut_at_the_token_limit_says_so_and_keeps_the_body(self) -> None:
        for content in (None, "", "\n" * 300):
            with self.subTest(content=content):
                body = {"model": "m", "choices": [{"finish_reason": "length", "message": {"role": "assistant", "content": content}}], "usage": USAGE}
                exc = self.failure(body)
                self.assertIn("invalid model response", str(exc))
                self.assertIn("finish_reason: length", str(exc))
                self.assertLessEqual(len(str(exc)), 200)
                self.assertEqual((exc.finish_reason, exc.usage), ("length", USAGE))
                self.assertEqual(json.loads(exc.raw), body)
                self.assertNotIn("secret-value", exc.raw)

    def test_the_kept_body_is_at_most_20000_characters(self) -> None:
        exc = self.failure({"model": "m", "choices": [{"finish_reason": "length", "message": {"content": " " * 50000}}], "usage": USAGE})
        self.assertEqual(len(exc.raw), 20000)

    def test_an_error_object_in_a_200_body_is_named(self) -> None:
        exc = self.failure({"error": {"message": "Provider returned error", "code": 502}})
        self.assertIn("invalid model response", str(exc))
        self.assertIn("Provider returned error", str(exc))
        self.assertIn("Provider returned error", exc.raw)
        self.assertIsNone(exc.finish_reason)

    def test_a_completion_carries_its_finish_reason_and_usage(self) -> None:
        completion = self.gateway({"model": "m", "choices": [{"finish_reason": "length", "message": {"content": '{"items": ['}}], "usage": USAGE}) \
            .complete_json(system_prompt="s", user_prompt="u")
        self.assertEqual((completion.content, completion.finish_reason, completion.usage), ('{"items": [', "length", USAGE))


class TextResponse(FakeResponse):
    """A body as the endpoint sent it, byte for byte (OpenRouter pads a slow reply with blank lines before the JSON)."""

    def read(self) -> bytes:
        return self.payload.encode("utf-8")


THINKING_CUT = json.loads((Path(__file__).resolve().parent / "fixtures" / "dosing" / "drafter-reply-thinking-cut.json").read_text(encoding="utf-8"))


class ReasoningTest(unittest.TestCase):
    """The second real-model run: one call spent all 8192 of its output tokens thinking. A call may cap the thinking, in OpenRouter's documented way
    (`reasoning: {"max_tokens": N}`); the completion and the failure say what was sent."""

    def call(self, api_base: str, body, **limits):
        sent: dict = {}

        def opener(request: object, timeout: float) -> FakeResponse:
            sent.update(json.loads(request.data.decode("utf-8")))
            return TextResponse(body) if isinstance(body, str) else FakeResponse(body)

        gateway = OpenAICompatibleGateway(api_base=api_base, api_key="secret-value", model="m", opener=opener)
        try:
            return gateway.complete_json(system_prompt="s", user_prompt="u", **limits), sent
        except RecognitionError as exc:
            return exc, sent

    def test_the_thinking_cap_goes_to_openrouter_and_what_was_sent_is_said(self) -> None:
        ok = {"model": "m", "choices": [{"finish_reason": "stop", "message": {"content": "{}"}}]}
        completion, sent = self.call("https://openrouter.ai/api/v1", ok, max_tokens=16000, reasoning={"max_tokens": 3000})
        self.assertEqual((sent["max_tokens"], sent["reasoning"]), (16000, {"max_tokens": 3000}))
        self.assertEqual(completion.sent, {"max_tokens": 16000, "reasoning": {"max_tokens": 3000}})

    def test_an_endpoint_whose_thinking_control_is_not_known_gets_none_and_says_so(self) -> None:
        ok = {"model": "m", "choices": [{"finish_reason": "stop", "message": {"content": "{}"}}]}
        completion, sent = self.call("https://api.deepseek.com", ok, max_tokens=16000, reasoning={"max_tokens": 3000})
        self.assertNotIn("reasoning", sent)
        self.assertEqual(completion.sent, {"max_tokens": 16000})

    def test_a_reply_cut_off_while_thinking_says_what_was_sent_and_keeps_the_body_after_the_padding(self) -> None:
        text = THINKING_CUT["lead"] + json.dumps(THINKING_CUT["body"])
        exc, _ = self.call("https://openrouter.ai/api/v1", text, max_tokens=16000, reasoning={"max_tokens": 3000})
        self.assertIsInstance(exc, RecognitionError)
        self.assertEqual(exc.sent, {"max_tokens": 16000, "reasoning": {"max_tokens": 3000}})
        self.assertEqual(exc.finish_reason, "length")
        self.assertTrue(exc.raw.startswith('{"id"'), exc.raw[:40])   # the padding is not what fills the 20,000 characters kept
        self.assertEqual(exc.usage["completion_tokens_details"], {"reasoning_tokens": 8192})


class ProviderTest(unittest.TestCase):
    def test_the_gateway_names_its_provider_from_the_endpoint(self) -> None:
        named = lambda base: OpenAICompatibleGateway(api_base=base, api_key="k", model="m").provider
        self.assertEqual([named("https://openrouter.ai/api/v1"), named("https://api.deepseek.com"), named("https://api.deepseek.com/v1"), named("https://models.example/v1")],
                         ["openrouter", "deepseek", "deepseek", None])


class ReasoningByModelTest(unittest.TestCase):
    """Measured on OpenRouter: deepseek/deepseek-v4.1-flash does not honour reasoning.max_tokens (a cap of 1000 used 1846, a cap of 3000 used all 16000);
    effort "low" cut the thinking by about 40% and enabled false to none. The default thinking setting is chosen by provider and model."""

    def test_the_thinking_setting_follows_the_provider_and_the_model(self) -> None:
        from ontology_poc_generator.model_gateway import reasoning_for
        self.assertEqual(reasoning_for("openrouter", "deepseek/deepseek-v4.1-flash"), {"effort": "low"})
        self.assertEqual(reasoning_for("openrouter", "DeepSeek/deepseek-chat"), {"effort": "low"})
        self.assertEqual(reasoning_for("openrouter", "anthropic/claude-sonnet-5.5"), {"max_tokens": 3000})
        self.assertIsNone(reasoning_for("deepseek", "deepseek-flash"))   # DeepSeek's own API takes no thinking control
        self.assertIsNone(reasoning_for(None, "deepseek/deepseek-v4.1-flash"))
        self.assertIsNot(reasoning_for("openrouter", "x/y"), reasoning_for("openrouter", "x/y"))   # a copy: a caller may change its own

    def test_a_gateway_says_its_own_default(self) -> None:
        at = lambda base, model: OpenAICompatibleGateway(api_base=base, api_key="k", model=model).default_reasoning
        self.assertEqual(at("https://openrouter.ai/api/v1", "deepseek/deepseek-v4.1-flash"), {"effort": "low"})
        self.assertEqual(at("https://openrouter.ai/api/v1", "anthropic/claude-sonnet-5.5"), {"max_tokens": 3000})
        self.assertIsNone(at("https://api.deepseek.com", "deepseek-flash"))


if __name__ == "__main__":
    unittest.main()
