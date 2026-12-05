"""Репозиторий подменяет внешнего клиента без знания о роутере и сервисе."""
import asyncio
from unittest.mock import AsyncMock, Mock

from src.app.features.chat.repository import SubscriberRepository
from src.app.lib.stand_client import StandClient


def test_repository_delegates_to_stand_client():
    stand = Mock(spec=StandClient)
    stand.profile = AsyncMock(return_value={'owner': {'msisdn': '9000000001'}})
    stand.kb_search = AsyncMock(return_value={'results': [{'text': 'Факт из базы'}]})
    repo = SubscriberRepository(stand)

    async def run():
        assert await repo.profile() == {'owner': {'msisdn': '9000000001'}}
        assert await repo.kb_search('роуминг') == {'results': [{'text': 'Факт из базы'}]}

    asyncio.run(run())
    stand.profile.assert_awaited_once_with()
    stand.kb_search.assert_awaited_once_with('роуминг')
