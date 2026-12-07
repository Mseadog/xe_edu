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
