"""Контракт HTTP-запроса и событий SSE, не модели хранения данных."""
from typing import Annotated, Literal

from pydantic import BaseModel, Field, TypeAdapter


class ChatRequest(BaseModel):
    message: str = Field(max_length=4000)
    history: list[dict] = Field(default_factory=list)


class StatusEvent(BaseModel):
    type: Literal['status']
    label: str


class MessageEvent(BaseModel):
    type: Literal['message']
    text: str
    buttons: list[dict] | None = None


class Row(BaseModel):
    label: str
    value: str


class CardEvent(BaseModel):
    type: Literal['card']
    title: str
    rows: list[Row]
    buttons: list[dict] | None = None


class HandoffEvent(BaseModel):
    type: Literal['handoff']
    summary: str
    question: str | None = None
    checked: list[str] | None = None
    intent: str | None = None


class ErrorEvent(BaseModel):
    type: Literal['error']
    text: str


ChatEvent = Annotated[
    StatusEvent | MessageEvent | CardEvent | HandoffEvent | ErrorEvent,
    Field(discriminator='type'),
]
event_adapter = TypeAdapter(ChatEvent)
