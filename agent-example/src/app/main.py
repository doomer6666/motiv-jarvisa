"""Создание FastAPI-приложения."""
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware

from .features.auth.router import router as auth_router
from .features.chat.router import router as chat_router, validation_error


def create_app() -> FastAPI:
    application = FastAPI(title='Агент поддержки Мотив')
    application.add_middleware(CORSMiddleware, allow_origins=['*'], allow_methods=['*'], allow_headers=['*'])
    application.include_router(chat_router)
    application.include_router(auth_router)
    application.add_exception_handler(RequestValidationError, validation_error)

    @application.get('/health')
    def health():
        return {'ok': True}

    return application


app = create_app()
