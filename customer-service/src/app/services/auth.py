from datetime import datetime, timedelta, timezone

import jwt
from fastapi import HTTPException
from pydantic import ValidationError

from src.app.schemas import CurrentUser, Role
from src.common.settings import get_settings


def authorized_user(authorization: str | None, *allowed_roles: str) -> CurrentUser:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(401, "请先登录")
    user = decode_access_token(authorization[7:])
    if user.role not in allowed_roles:
        raise HTTPException(403, "当前角色无权访问")
    return user


def decode_access_token(token: str) -> CurrentUser:
    settings = get_settings()
    try:
        claims = jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm],
                            options={"require": ["exp", "role", "user_id"]})
        return CurrentUser.model_validate(claims)
    except (jwt.InvalidTokenError, ValidationError) as exc:
        raise HTTPException(401, "登录已失效，请重新选择账号") from exc


def encode_access_token(user_id: str, role: Role = "user") -> str:
    settings = get_settings()
    return jwt.encode({"user_id": user_id, "role": role,
                       "exp": datetime.now(timezone.utc) + timedelta(hours=1)},
                      settings.jwt_secret, algorithm=settings.jwt_algorithm)
