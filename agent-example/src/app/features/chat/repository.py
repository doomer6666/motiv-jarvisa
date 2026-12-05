"""Доступ чата к профилю абонента и базе знаний стенда."""
from src.app.lib.stand_client import StandClient


class SubscriberRepository:
    def __init__(self, client: StandClient):
        self.client = client

    async def profile(self) -> dict:
        return await self.client.profile()

    async def kb_search(self, query: str) -> dict:
        return await self.client.kb_search(query)
