"""Контракты двух разрешённых OAuth grant_type, без лишних полей."""
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter


class PasswordGrant(BaseModel):
    model_config = ConfigDict(extra='forbid')

    grant_type: Literal['password']
    username: str = Field(min_length=1, max_length=256)
    password: str = Field(min_length=1, max_length=1024, repr=False)


class RefreshGrant(BaseModel):
    model_config = ConfigDict(extra='forbid')

    grant_type: Literal['refresh_token']
    refresh_token: str = Field(min_length=1, max_length=4096, repr=False)


TokenGrant = Annotated[PasswordGrant | RefreshGrant, Field(discriminator='grant_type')]
token_grant_adapter = TypeAdapter(TokenGrant)
