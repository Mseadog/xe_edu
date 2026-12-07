"""HTTP contract of the education service deployed on the VM."""
import httpx
from fastapi import HTTPException

from src.common.settings import get_settings


class EducationClient:
    def __init__(self, http: httpx.AsyncClient):
        self.http = http

    async def get(self, path: str, *, user_id: str | None = None, params: dict | None = None):
        settings = get_settings()
        headers = {"X-Internal-Token": settings.edu_service_token}
        if user_id is not None:
            headers["X-User-Id"] = user_id
        try:
            response = await self.http.get(settings.edu_base_url.rstrip("/") + path,
                                           headers=headers, params=params)
        except httpx.RequestError as exc:
            raise HTTPException(502, "教育服务连接失败") from exc
        if response.status_code == 404:
            raise HTTPException(404, "记录不存在或无权查看")
        if response.status_code == 403 and user_id:
            raise HTTPException(403, "无法访问该学员记录")
        if response.status_code != 200:
            raise HTTPException(502, f"教育服务请求失败（HTTP {response.status_code}）")
        try:
            body = response.json()
        except ValueError as exc:
            raise HTTPException(502, "教育服务返回了无效的JSON") from exc
        return body

    async def post(self, path: str, *, user_id: str, payload: dict, operation_id: str):
        settings = get_settings()
        headers = {"X-Internal-Token": settings.edu_service_token,
                   "X-User-Id": user_id, "Idempotency-Key": operation_id}
        try:
            response = await self.http.post(settings.edu_base_url.rstrip("/") + path,
                                            headers=headers, json=payload)
        except httpx.RequestError as exc:
            raise HTTPException(503, "教育服务提交结果未确认，请使用原操作重试") from exc
        try:
            body = response.json()
        except ValueError as exc:
            raise HTTPException(502, "教育服务返回了无效的业务回执") from exc
        code = body.get("code") if isinstance(body, dict) else None
        if response.status_code == 200 and type(code) is int and code == 0:
            return body
        message = body.get("message") if isinstance(body, dict) else None
        if not isinstance(message, str) or not message.strip():
            raise HTTPException(502, "教育服务返回了无效的业务回执")
        if response.status_code == 409 and code in (
            "ORDER_ITEM_NOT_REFUNDABLE", "REFUND_AMOUNT_EXCEEDED", "PAYMENT_NOT_FOUND", "REFUND_IN_PROGRESS",
        ):
            raise HTTPException(409, message)
        if response.status_code in (400, 404, 422) and code in (
            "VALIDATION_ERROR", "INVALID_REFUND_TYPE", "INVALID_REFUND_AMOUNT", "ORDER_ITEM_NOT_FOUND",
            "INVALID_TICKET_TYPE", "INVALID_PRIORITY_LEVEL", "INVALID_TICKET_SOURCE", "INVALID_TITLE",
            "INVALID_CONTENT", "STUDENT_PROFILE_NOT_FOUND", "STUDENT_MISMATCH", "MISSING_REFUND_REQUEST",
            "REFUND_REQUEST_NOT_FOUND", "REFUND_MISMATCH", "INVALID_REFUND_LINK",
        ):
            raise HTTPException(422, message)
        raise HTTPException(502, "教育服务提交结果未确认，请使用原操作重试")
