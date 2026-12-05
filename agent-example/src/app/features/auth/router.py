"""HTTP-контракт прокси входа: только form-urlencoded, password и refresh_token."""
from urllib.parse import parse_qs

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, Response
from pydantic import ValidationError

from src.app.dependencies import get_token_service
from .errors import TokenProxyError
from .schemas import token_grant_adapter
from .service import TokenService

router = APIRouter()
_HEADERS = {'Cache-Control': 'no-store', 'Pragma': 'no-cache', 'X-Content-Type-Options': 'nosniff'}
_MAX_FORM_BYTES = 8 * 1024


def _error(status: int, message: str) -> JSONResponse:
    return JSONResponse({'message': message}, status_code=status, headers=_HEADERS)


@router.post('/oauth/token')
async def subscriber_token(request: Request, service: TokenService = Depends(get_token_service)) -> Response:
    try:
        content_type = request.headers.get('content-type', '').split(';', 1)[0].strip().lower()
        if content_type != 'application/x-www-form-urlencoded':
            raise ValueError('Неизвестный формат')
        data = bytearray()
        async for chunk in request.stream():
            if len(data) + len(chunk) > _MAX_FORM_BYTES:
                raise ValueError('Слишком большая форма')
            data.extend(chunk)
        form = parse_qs(data.decode('utf-8'), keep_blank_values=True, strict_parsing=True,
                        max_num_fields=3, errors='strict')
        if any(len(values) != 1 for values in form.values()):
            raise ValueError('Повторное поле')
        grant = token_grant_adapter.validate_python({key: values[0] for key, values in form.items()})
    except (ValueError, ValidationError):
        return _error(400, 'Проверьте параметры входа.')

    try:
        result = await service.issue(grant)
    except TokenProxyError as exc:
        return _error(exc.status, exc.message)
    return Response(result.content, status_code=result.status, media_type='application/json', headers=_HEADERS)
