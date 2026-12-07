from fastapi import HTTPException
from pydantic import ValidationError

from src.app.schemas import DemoRoster
from src.app.services.auth import encode_access_token
from src.infrastructure.education import EducationClient


class EducationService:
    def __init__(self, client: EducationClient):
        self.client = client

    async def demo_accounts(self) -> DemoRoster:
        body = await self.client.get("/internal/demo-users")
        try:
            return DemoRoster.model_validate(body)
        except ValidationError as exc:
            raise HTTPException(502, "教育演示账号名册格式错误") from exc

    async def login(self, user_id: str) -> dict:
        roster = await self.demo_accounts()
        for account in roster.users:
            if account.id == user_id:
                return {"access_token": encode_access_token(account.id, account.role),
                        "user_id": account.id, "role": account.role}
        raise HTTPException(404, "演示账号不存在")

    async def courses(self, keyword: str | None, page: int, size: int):
        return await self._read("/series", keyword=keyword, pageNo=page, pageSize=size)

    async def course(self, series_id: int):
        return await self._read(f"/series/{series_id}")

    async def course_cohorts(self, series_id: int):
        return await self._read(f"/series/{series_id}/cohorts")

    async def cohort(self, cohort_id: int):
        return await self._read(f"/cohorts/{cohort_id}")

    async def my_cohorts(self, user_id: str, page: int, size: int):
        return await self._read("/me/cohorts", user_id=user_id, pageNo=page, pageSize=size)

    async def progress(self, user_id: str, cohort_id: int):
        return await self._read(f"/me/cohorts/{cohort_id}/progress", user_id=user_id)

    async def orders(self, user_id: str, page: int, size: int):
        return await self._read("/orders", user_id=user_id, pageNo=page, pageSize=size)

    async def order(self, user_id: str, order_id: int):
        return await self._read(f"/orders/{order_id}", user_id=user_id)

    async def _read(self, path: str, *, user_id: str | None = None, **params):
        body = await self.client.get("/api/v1" + path, user_id=user_id,
                                     params={key: value for key, value in params.items() if value is not None})
        if not isinstance(body, dict) or body.get("code") != 0 or not isinstance(body.get("data"), (dict, list)):
            raise HTTPException(502, "教育服务返回了无效的业务结果")
        return body["data"]
