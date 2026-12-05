"""Chat routing and SSE transport for the MOTIV agent."""

import json
import logging
import os
import re
from collections.abc import AsyncIterator, Awaitable, Callable

import httpx
from fastapi import FastAPI, Header, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

import guard
import llm
from stand_auth import router as stand_auth_router


STAND_URL = os.getenv("STAND_URL", "http://localhost:8080").rstrip("/")
_LOG = logging.getLogger("uvicorn.error")
_GREETING = re.compile(
    r"(?:здравствуйте|привет|добрый день|специалист|помогите(?:,? пожалуйста)?)[.!?\s]*",
    re.IGNORECASE,
)
_MISTAKEN_PAYMENT = re.compile(r"(?:верните|вернуть|возврат) ошибочн(?:ый|ого) плат[её]ж(?:а)?[.!?\s]*", re.IGNORECASE)

app = FastAPI(title="Агент поддержки Мотива")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
app.include_router(stand_auth_router)


class ChatIn(BaseModel):
    message: str
    history: list[dict] = Field(default_factory=list)


# Intent handlers register here. They receive the masked message and a
# guarded stand reader already bound to the current subscriber's session.
StandReader = Callable[..., Awaitable[dict]]
RuleHandler = Callable[[ChatIn, StandReader], Awaitable[dict | None]]
RULE_HANDLERS: dict[str, RuleHandler] = {}


def sse(event: dict) -> str:
    return f"data: {json.dumps(event, ensure_ascii=False)}\n\n"


def stream_response(events: AsyncIterator[str]) -> StreamingResponse:
    return StreamingResponse(
        events,
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


async def stand(method: str, path: str, token: str, *, params: dict | None = None) -> dict:
    guard.check_stand_call(method, path, params)
    auth = guard.require_bearer(token)
    async with httpx.AsyncClient(base_url=STAND_URL, timeout=15) as client:
        response = await client.request(method, path, params=params, headers={"Authorization": auth})
        response.raise_for_status()
        return response.json()


def clarify() -> dict:
    return {
        "type": "message",
        "text": "Чем помочь?",
        "buttons": [
            {"kind": "reply", "label": "Интернет", "text": "Не работает интернет"},
            {"kind": "reply", "label": "Баланс", "text": "Проверить баланс"},
            {"kind": "reply", "label": "Списания", "text": "Почему списали деньги?"},
        ],
    }


async def handle(msg: ChatIn, token: str | None) -> AsyncIterator[dict]:
    auth = guard.require_bearer(token)
    guard.check_subscriber(msg.message, auth)
    yield {"type": "status", "label": "Разбираю ваш запрос…"}

    text = guard.redact_numbers(msg.message.strip())
    history = [
        {"role": item["role"], "content": guard.redact_numbers(item["content"])}
        for item in msg.history
        if item.get("role") in ("user", "assistant") and isinstance(item.get("content"), str)
    ]
    mistaken_payment = bool(_MISTAKEN_PAYMENT.fullmatch(text))
    if not text or _GREETING.fullmatch(text):
        classification = {"topic": "unclear", "intent": None}
    elif mistaken_payment:
        classification = {"topic": "on_topic", "intent": None}
    else:
        classification = await llm.classify(text, history)

    if classification["topic"] == "off_topic":
        yield {
            "type": "message",
            "text": "Я помогаю с услугами Мотива. Могу подсказать по связи, тарифу или списаниям.",
        }
        return
    if classification["topic"] == "unclear":
        yield clarify()
        return

    intent = classification["intent"]
    async def reader(method: str, path: str, *, params: dict | None = None) -> dict:
        return await stand(method, path, auth, params=params)

    rule = RULE_HANDLERS.get(intent) if intent else None
    if rule:
        yield {"type": "status", "label": "Проверяю данные по обращению…"}
        event = await rule(ChatIn(message=text, history=history), reader)
        if event is not None:
            yield event
            return

    yield {"type": "status", "label": "Готовлю обращение оператору…"}
    profile = await reader("GET", "/profile")
    owner = profile.get("owner") or {}
    region = owner.get("region")
    if isinstance(region, dict):
        region = region.get("name")
    reason = (
        "Возврат ошибочного платежа требует проверки оператором."
        if mistaken_payment else "Вопрос по услугам Мотива требует проверки оператором."
    )
    summary = f"{reason} Вопрос абонента: {text}"
    if region:
        summary += f" Регион: {region}."
    yield {
        "type": "handoff",
        "summary": summary,
        "question": text,
        "checked": ["Профиль абонента"],
        "intent": intent,
    }


@app.exception_handler(RequestValidationError)
async def invalid_request(request: Request, error: RequestValidationError):
    if request.url.path != "/chat":
        return await request_validation_exception_handler(request, error)

    async def events():
        yield sse({"type": "error", "text": "Проверьте формат сообщения и повторите отправку."})

    return stream_response(events())


@app.post("/chat")
async def chat(body: ChatIn, authorization: str | None = Header(default=None)):
    async def events():
        try:
            async for event in handle(body, authorization):
                yield sse(event)
            return
        except (guard.GuardError, llm.LLMError) as exc:
            text = str(exc)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code in (401, 403):
                text = "Сессия абонента недоступна. Войдите в приложение снова."
            else:
                text = "Стенд временно недоступен. Попробуйте ещё раз."
        except httpx.RequestError:
            text = "Не удалось связаться со стендом. Попробуйте ещё раз."
        except Exception as exc:
            _LOG.error("chat failed: %s", type(exc).__name__)
            text = "Не удалось обработать сообщение. Попробуйте ещё раз."
        yield sse({"type": "error", "text": text})

    return stream_response(events())


@app.post("/chat/proactive")
async def proactive(authorization: str = Header(...)):
    return None


@app.get("/health")
def health():
    return {"ok": True}
