"""Правила подключения прокси входа к доверенному адресу стенда."""
from urllib.parse import urlsplit

from .errors import TokenProxyError
from .repository import TokenRepository, TokenResponse
from .schemas import PasswordGrant, RefreshGrant


def _valid_stand_url(value: str) -> bool:
    try:
        url = urlsplit(value)
        return bool(url.scheme in ('http', 'https') and url.hostname and not url.username
                    and not url.password and not url.query and not url.fragment)
    except ValueError:
        return False


class TokenService:
    def __init__(self, repository: TokenRepository):
        self.repository = repository

    async def issue(self, grant: PasswordGrant | RefreshGrant) -> TokenResponse:
        if (not self.repository.client_id or not self.repository.client_secret
                or not _valid_stand_url(self.repository.stand_url)):
            raise TokenProxyError(503, 'Вход временно недоступен.')
        return await self.repository.exchange(grant)
