"""HTTP-контракт чата: валидация запроса и сериализация SSE."""
import json
import logging

from fastapi import APIRouter, Depends, Header, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import StreamingResponse

from src.app.dependencies import get_chat_service
from src.app.lib.stand_client import StandError
from src.app.shared.guard import GuardError
from .schemas import ChatRequest, event_adapter
from .service import ChatService

router = APIRouter()
logger = logging.getLogger(__name__)


def _sse(event: dict) -> str:
    data = event_adapter.validate_python(event).model_dump(exclude_none=True)
    return f'data: {json.dumps(data, ensure_ascii=False)}\n\n'


@router.post('/chat')
async def chat(body: ChatRequest, service: ChatService = Depends(get_chat_service)):
    async def stream():
        try:
            async for event in service.events(body):
                yield _sse(event)
        except StandError as exc:
            yield _sse({'type': 'error', 'text': exc.user_message})
        except GuardError as exc:
            yield _sse({'type': 'error', 'text': str(exc)})
        except Exception as exc:
            # В лог не попадают текст исключения, токены и данные абонента.
            logger.error('Ошибка обработки запроса агента: %s', type(exc).__name__)
            yield _sse({'type': 'error', 'text': 'Не удалось обработать запрос. Попробуйте позже.'})

    return StreamingResponse(stream(), media_type='text/event-stream',
                             headers={'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no'})


async def validation_error(request: Request, error: RequestValidationError):
    if request.url.path != '/chat':
        return await request_validation_exception_handler(request, error)

    async def stream():
        yield _sse({'type': 'error', 'text': 'Проверьте формат сообщения и повторите отправку.'})

    return StreamingResponse(stream(), media_type='text/event-stream',
                             headers={'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no'})


@router.post('/chat/proactive')
async def proactive(authorization: str = Header(...)):
    return None
