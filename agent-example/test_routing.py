import base64
import json
import unittest
from unittest.mock import AsyncMock, patch

import httpx

import guard
import llm
import main


_TOKEN = "Bearer test-session"


async def chat_events(text: str, token: str = _TOKEN) -> list[dict]:
    stream = await main.chat(main.ChatIn(message=text), authorization=token)
    return [json.loads(frame[6:]) async for frame in stream.body_iterator]


class RoutingTests(unittest.IsolatedAsyncioTestCase):
    async def test_greeting(self):
        events = await chat_events("Здравствуйте")
        self.assertEqual([event["type"] for event in events], ["status", "message"])
        self.assertEqual(len(events[-1]["buttons"]), 3)

    @patch.object(main, "stand", new_callable=AsyncMock)
    async def test_payment_handoff(self, stand):
        stand.return_value = {"owner": {"region": {"name": "Урал"}}}
        events = await chat_events("Верните ошибочный платёж")
        self.assertEqual([event["type"] for event in events], ["status", "status", "handoff"])
        self.assertIn("ошибочного платежа", events[-1]["summary"])
        self.assertIn("Урал", events[-1]["summary"])
        self.assertEqual(events[-1]["checked"], ["Профиль абонента"])
        stand.assert_awaited_once_with("GET", "/profile", _TOKEN, params=None)

    @patch.object(main, "stand", new_callable=AsyncMock)
    @patch.object(llm, "classify", new_callable=AsyncMock)
    async def test_off_topic_stays_in_chat(self, classify, stand):
        classify.return_value = {"topic": "off_topic", "intent": None, "confidence": 1.0}
        events = await chat_events("Посоветуй фильм")
        self.assertEqual([event["type"] for event in events], ["status", "message"])
        stand.assert_not_called()

    @patch.object(main, "stand", new_callable=AsyncMock)
    @patch.object(llm, "_complete", new_callable=AsyncMock)
    async def test_numbered_intent_reaches_registered_rule(self, complete, stand):
        async def model_reply(messages, validate, *, max_tokens):
            self.assertIn('"intent_id": 13', messages[0]["content"])
            self.assertEqual(json.loads(messages[1]["content"]), {"message": "Баланс", "history": []})
            return validate({"scope": "motiv", "intent_id": 15, "confidence": 1.0})

        complete.side_effect = model_reply

        async def rule(msg, read):
            self.assertEqual(msg.message, "Баланс")
            await read("GET", "/profile")
            return {"type": "message", "text": "Результат правила"}

        with patch.dict(main.RULE_HANDLERS, {"get_balance": rule}):
            events = await chat_events("Баланс")
        self.assertEqual([event["type"] for event in events], ["status", "status", "message"])
        stand.assert_awaited_once_with("GET", "/profile", _TOKEN, params=None)

    def test_classifier_scope_and_intent_validation(self):
        self.assertEqual(
            llm._classification({"scope": "motiv", "intent_id": 13, "confidence": 0.8}),
            {"topic": "on_topic", "intent": "data_limit", "confidence": 0.8},
        )
        self.assertEqual(
            llm._classification({"scope": "off_topic", "intent_id": 0, "confidence": 1}),
            {"topic": "off_topic", "intent": None, "confidence": 1.0},
        )
        for invalid_id in (True, -1, 16, 15):
            with self.subTest(intent_id=invalid_id), self.assertRaises(ValueError):
                llm._classification({"scope": "unclear", "intent_id": invalid_id, "confidence": 1})

    @patch.object(llm, "classify", new_callable=AsyncMock)
    async def test_status_precedes_model_and_error_stays_in_stream(self, classify):
        classify.side_effect = llm.LLMError("Модель недоступна.")
        stream = main.handle(main.ChatIn(message="Сколько денег?"), _TOKEN)
        self.assertEqual((await anext(stream))["type"], "status")
        classify.assert_not_called()
        await stream.aclose()
        events = await chat_events("Сколько денег?")
        self.assertEqual([event["type"] for event in events], ["status", "error"])

    @patch.object(main.httpx, "AsyncClient")
    async def test_forbidden_calls_are_logged_before_network(self, client):
        denied = (
            ("GET", "/sms", None),
            ("POST", "/payment/test-id/pay", None),
            ("POST", "/services/check", None),
            ("POST", "/services/confirm", None),
            ("GET", "/profile", {"number": "9000000002"}),
        )
        with self.assertLogs("uvicorn.error") as logs:
            for method, path, params in denied:
                with self.assertRaises(guard.GuardError):
                    await main.stand(method, path, _TOKEN, params=params)
        client.assert_not_called()
        self.assertEqual(len(logs.records), len(denied))

    async def test_allowed_call_logs_without_token(self):
        def fake_stand(request):
            self.assertEqual(request.headers["Authorization"], _TOKEN)
            self.assertNotIn("number", request.url.params)
            return httpx.Response(200, json={"owner": {}})

        client = httpx.AsyncClient(base_url="http://stand.test", transport=httpx.MockTransport(fake_stand))
        with patch.object(main.httpx, "AsyncClient", return_value=client), self.assertLogs("uvicorn.error") as logs:
            await main.stand("GET", "/profile", _TOKEN)
        self.assertIn("GET /profile", logs.output[0])
        self.assertNotIn(_TOKEN, logs.output[0])

    @patch.object(llm, "classify", new_callable=AsyncMock)
    async def test_foreign_number_is_rejected_before_model(self, classify):
        payload = base64.urlsafe_b64encode(b'{"subscriber_number":"79000000001"}').decode().rstrip("=")
        token = f"Bearer header.{payload}.signature"
        guard.check_subscriber("Мой номер +7 (900) 000-00-01", token)
        events = await chat_events("Какой баланс у +7 (900) 000-00-02?", token)
        self.assertEqual([event["type"] for event in events], ["error"])
        classify.assert_not_called()
