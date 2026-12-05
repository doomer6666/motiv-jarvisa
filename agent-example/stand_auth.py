"""Use the team's stand credentials for the browser's subscriber login."""

import logging
import os
from urllib.parse import parse_qs

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response


router = APIRouter()
_LOG = logging.getLogger("uvicorn.error")
_GRANT_FIELDS = {
    "password": {"grant_type", "username", "password"},
    "refresh_token": {"grant_type", "refresh_token"},
}
_HEADERS = {"Cache-Control": "no-store"}


def _error(status: int, message: str) -> JSONResponse:
    return JSONResponse({"message": message}, status_code=status, headers=_HEADERS)


@router.post("/oauth/token")
async def subscriber_token(request: Request) -> Response:
    try:
        form = parse_qs((await request.body()).decode("utf-8"), max_num_fields=3, strict_parsing=True)
    except ValueError:
        return _error(400, "Проверьте параметры входа.")
    grant = form.get("grant_type", [""])[0]
    if set(form) != _GRANT_FIELDS.get(grant) or any(len(values) != 1 for values in form.values()):
        return _error(400, "Проверьте параметры входа.")

    stand_url = os.getenv("STAND_URL", "").rstrip("/")
    client_id = os.getenv("CLIENT_ID", "")
    client_secret = os.getenv("CLIENT_SECRET", "")
    if not stand_url or not client_id or not client_secret:
        return _error(503, "Вход временно недоступен.")
    _LOG.info("stand login: POST /oauth/token")
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            response = await client.post(
                f"{stand_url}/oauth/token",
                data={key: values[0] for key, values in form.items()},
                auth=(client_id, client_secret),
            )
    except (httpx.RequestError, httpx.InvalidURL):
        return _error(502, "Не удалось связаться со стендом.")
    if "application/json" not in response.headers.get("content-type", ""):
        return _error(502, "Стенд вернул неожиданный ответ.")
    return Response(
        response.content,
        status_code=response.status_code,
        media_type="application/json",
        headers=_HEADERS,
    )
