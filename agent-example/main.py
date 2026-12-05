"""Совместимая точка входа: uvicorn main:app."""
from src.app.main import app

__all__ = ['app']
