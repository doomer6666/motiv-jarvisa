"""Обратная совместимость с upstream; реализация OAuth находится в feature auth."""
from src.app.features.auth.router import router

__all__ = ['router']
