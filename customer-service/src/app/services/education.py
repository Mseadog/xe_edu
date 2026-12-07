from fastapi import HTTPException
from pydantic import ValidationError

from src.app.schemas import DemoRoster, EducationCard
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

    async def resolve_card(self, user_id: str, card: EducationCard) -> dict:
        # 卡片仅保存服务端核准的定位信息。金额和学习进度由Agent在本轮重新查询。
        reference = card.model_dump()
        if card.object_type == 'order':
            detail = await self.order(user_id, card.object_id)
            if detail.get('orderId') != card.object_id or not detail.get('orderNo'):
                raise HTTPException(502, '教育服务返回的订单标识不匹配')
            reference.update(order_no=detail['orderNo'], label=detail['orderNo'])
        else:
            detail = await self.cohort(card.object_id)
            if detail.get('cohortId') != card.object_id or not detail.get('cohortName'):
                raise HTTPException(502, '教育服务返回的班次标识不匹配')
            reference['label'] = detail['cohortName']
        return reference

    async def _read(self, path: str, *, user_id: str | None = None, **params):
        body = await self.client.get("/api/v1" + path, user_id=user_id,
                                     params={key: value for key, value in params.items() if value is not None})
        if not isinstance(body, dict) or body.get("code") != 0 or not isinstance(body.get("data"), (dict, list)):
            raise HTTPException(502, "教育服务返回了无效的业务结果")
        return body["data"]
