from typing import Any

import httpx

from src.app.services.auth import decode_token
from src.common.settings import get_settings


COURSE = "seriesId seriesName deliveryModeCode saleStatusCode avgScore reviewCount"
COHORT = "cohortId cohortName salePrice campusName startDate endDate maxStudentCount currentStudentCount"
MY_COHORT = "cohortId cohortName seriesName enrollStatusCode enrollAt"
ORDER = "orderNo orderStatusCode payableAmount paidAmount createdAt"
PROGRESS = {
    "attendance": "totalSessions presentCount absentCount",
    "video": "totalVideos playedVideos completedVideos watchedSeconds",
    "homework": "totalHomeworks submittedCount correctedCount expiredUnsubmittedCount",
    "exam": "totalExams submittedCount absentCount averageScore",
}


def _fields(row: dict, names: str) -> dict:
    # Only scalar business facts may cross the tool boundary.
    return {name: row[name] for name in names.split()
            if name in row and isinstance(row[name], (str, int, float, bool, type(None)))}


def _page(data: dict, fields: str) -> dict:
    return {"list": [_fields(row, fields) for row in data["list"]],
            "pageNo": data["pageNo"], "pageSize": data["pageSize"], "total": data["total"]}


class EducationNotFound(Exception):
    pass


class EducationClient:
    def __init__(self, access_token: str):
        user = decode_token(access_token)
        if user.role != "user" or not user.user_id:
            raise ValueError("仅支持已认证学员")
        self.user_id = user.user_id
        settings = get_settings()
        if not settings.edu_base_url or not settings.edu_service_token:
            raise RuntimeError("教育服务配置不完整")
        self.http = httpx.AsyncClient(
            base_url=settings.edu_base_url.rstrip("/") + "/api/v1/",
            headers={"X-Internal-Token": settings.edu_service_token},
            timeout=settings.edu_timeout_seconds,
            trust_env=False,
        )

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        await self.http.aclose()

    async def _get(self, path: str, *, mine: bool = False, **params) -> Any:
        headers = {"X-User-Id": self.user_id} if mine else None
        response = await self.http.get(path, headers=headers, params=params)
        if response.status_code == 404 or (mine and response.status_code == 403):
            raise EducationNotFound
        response.raise_for_status()
        body = response.json()
        if not isinstance(body, dict) or body.get("code") != 0 or not isinstance(body.get("data"), (dict, list)):
            raise ValueError("教育服务返回了无效的业务结果")
        return body["data"]

    async def search_courses(self, query: str, page: int, size: int) -> dict:
        data = await self._get("series", keyword=query.strip(), pageNo=page, pageSize=size)
        return _page(data, COURSE)

    async def get_course(self, series_id: int) -> dict:
        path = f"series/{series_id}"
        course = await self._get(path)
        cohorts = await self._get(f"{path}/cohorts")
        return {**_fields(course, COURSE + " description"),
                "cohorts": [_fields(row, COHORT) for row in cohorts]}

    async def get_cohort(self, cohort_id: int) -> dict:
        data = await self._get(f"cohorts/{cohort_id}")
        return {
            **_fields(data, COHORT),
            "modules": [_fields(row, "moduleName stageNo lessonCount") for row in data["modules"]],
            "sessions": [_fields(row, "sessionTitle teachingDate startTime endTime") for row in data["sessions"]],
        }

    async def list_my_cohorts(self, page: int, size: int) -> dict:
        data = await self._get("me/cohorts", mine=True, pageNo=page, pageSize=size)
        return _page(data, MY_COHORT)

    async def get_progress(self, cohort_id: int) -> dict:
        data = await self._get(f"me/cohorts/{cohort_id}/progress", mine=True)
        return {"cohortId": cohort_id, **_fields(data, "enrollStatusCode"),
                **{group: _fields(data[group], fields) for group, fields in PROGRESS.items()}}

    async def list_orders(self, page: int, size: int) -> dict:
        data = await self._get("orders", mine=True, pageNo=page, pageSize=size)
        return _page(data, ORDER)

    async def get_order(self, order_no: str) -> dict:
        order_no = order_no.strip()
        if not order_no.startswith("ORD") or len(order_no) == 3:
            raise EducationNotFound
        page = 1
        while True:
            data = await self._get("orders", mine=True, pageNo=page, pageSize=20)
            for row in data["list"]:
                if row["orderNo"] == order_no:
                    detail = await self._get(f"orders/{int(row['orderId'])}", mine=True)
                    if detail["orderNo"] != order_no:
                        raise ValueError("教育服务返回的订单号与查询不一致")
                    return {
                        **_fields(detail, "orderNo orderStatusCode totalAmount discountAmount payableAmount paidAmount"),
                        "paymentSummary": _fields(detail["paymentSummary"] or {}, "paymentStatusCode paidAt"),
                        "items": [_fields(item, "cohortId itemName orderItemStatusCode payableAmount")
                                  for item in detail["items"]],
                    }
            if data["pageNo"] != page or data["pageSize"] <= 0:
                raise ValueError("教育服务返回了无效的订单分页")
            if page * data["pageSize"] >= data["total"]:
                raise EducationNotFound
            page += 1
