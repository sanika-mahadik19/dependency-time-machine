from __future__ import annotations

from app.schemas import AppSettings, UserSchema, serialize_user


def test_serialize_user() -> None:
    cfg = AppSettings()
    assert cfg.env == "dev"
    u = UserSchema(name="Ada", age=30)
    assert serialize_user(u) == {"name": "Ada", "age": 30}
