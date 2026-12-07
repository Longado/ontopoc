import io
import json
import unittest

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


if __name__ == "__main__":
    unittest.main()
