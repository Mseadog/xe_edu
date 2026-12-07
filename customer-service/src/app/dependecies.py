"""
负责将业务组件统一实例化和管理
"""
from typing import Annotated
from secrets import compare_digest

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
import httpx
from fastapi import Depends, Header, HTTPException, Request

from src.app.schemas import CurrentUser
from src.app.services.admin import AdminService
from src.app.services.auth import authorized_user
from src.app.services.chat import ChatService
from src.infrastructure.db import get_async_session, AsyncSessionFactory
from src.infrastructure.education import EducationClient
from src.app.services.education import EducationService
from src.common.settings import get_settings

SessionDep = Annotated[AsyncSession, Depends(get_async_session)]


def required_user_role(authorization: Annotated[str | None, Header()] = None) -> CurrentUser:
    return authorized_user(authorization, "user")


def get_chat_service(session: SessionDep) -> ChatService:
    return ChatService(session=session)


def get_admin_service(session: SessionDep):
    return AdminService(session=session)


def required_staff_role(authorization: Annotated[str | None, Header()] = None) -> CurrentUser:
    return authorized_user(authorization, "staff")


def required_admin_role(authorization: Annotated[str | None, Header()] = None) -> CurrentUser:
    return authorized_user(authorization, "admin")


UserRoleDep = Annotated[CurrentUser, Depends(required_user_role)]
ChatServiceDep = Annotated[ChatService, Depends(get_chat_service)]
StaffRoleDep = Annotated[CurrentUser, Depends(required_staff_role)]
AdminRoleDep = Annotated[CurrentUser, Depends(required_admin_role)]
AdminServiceDep = Annotated[AdminService, Depends(get_admin_service)]


async def get_education_service():
    async with httpx.AsyncClient(timeout=8, trust_env=False) as http:
        yield EducationService(EducationClient(http))


EducationServiceDep = Annotated[EducationService, Depends(get_education_service)]


def require_local_demo(request: Request):
    settings = get_settings()
    loopback = {"127.0.0.1", "::1", "localhost"}
    origin = request.headers.get("origin")
    if (not settings.demo_login_enabled or settings.api_host not in loopback
            or request.client is None or request.client.host not in loopback
            or request.url.hostname not in loopback
            or (origin is not None and origin not in settings.cors_origins)):
        raise HTTPException(403, "演示登录仅供本机使用")


def get_event_sessions():
    return AsyncSessionFactory


EventSessionsDep = Annotated[async_sessionmaker[AsyncSession], Depends(get_event_sessions)]


def require_internal_service(x_internal_service_token: Annotated[str | None, Header()] = None):
    if not x_internal_service_token or not compare_digest(x_internal_service_token.encode(), get_settings().internal_service_token.encode()):
        raise HTTPException(403, 'Invalid internal credential')
