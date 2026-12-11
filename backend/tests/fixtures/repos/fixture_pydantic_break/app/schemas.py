from __future__ import annotations

from pydantic import BaseModel, BaseSettings


class AppSettings(BaseSettings):
    env: str = "dev"


class UserSchema(BaseModel):
    name: str
    age: int


def serialize_user(user: UserSchema) -> dict:
    return user.dict()
