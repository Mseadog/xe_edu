from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import PositiveInt

from src.app.dependecies import EducationServiceDep, UserRoleDep, require_local_demo
from src.app.schemas import DemoLogin, DemoRoster


demo = APIRouter(prefix="/api/v1", tags=["教育演示登录"], dependencies=[Depends(require_local_demo)])
portal = APIRouter(prefix="/api/v1/edu", tags=["学员门户"])
PageNumber = Annotated[int, Query(alias="pageNo", ge=1)]
PageSize = Annotated[int, Query(alias="pageSize", ge=1, le=100)]


@demo.get("/demo/users")
async def accounts(service: EducationServiceDep) -> DemoRoster:
    return await service.demo_accounts()


@demo.post("/auth/demo-token")
async def login(payload: DemoLogin, service: EducationServiceDep):
    return await service.login(payload.user_id)


@portal.get("/series")
async def courses(_: UserRoleDep, service: EducationServiceDep, keyword: str | None = None,
                  page: PageNumber = 1, size: PageSize = 20):
    return await service.courses(keyword, page, size)


@portal.get("/series/{series_id}")
async def course(series_id: PositiveInt, _: UserRoleDep, service: EducationServiceDep):
    return await service.course(series_id)


@portal.get("/series/{series_id}/cohorts")
async def course_cohorts(series_id: PositiveInt, _: UserRoleDep, service: EducationServiceDep):
    return await service.course_cohorts(series_id)


@portal.get("/cohorts/{cohort_id}")
async def cohort(cohort_id: PositiveInt, _: UserRoleDep, service: EducationServiceDep):
    return await service.cohort(cohort_id)


@portal.get("/me/cohorts")
async def my_cohorts(user: UserRoleDep, service: EducationServiceDep, page: PageNumber = 1, size: PageSize = 20):
    return await service.my_cohorts(user.user_id, page, size)


@portal.get("/me/cohorts/{cohort_id}/progress")
async def progress(cohort_id: PositiveInt, user: UserRoleDep, service: EducationServiceDep):
    return await service.progress(user.user_id, cohort_id)


@portal.get("/orders")
async def orders(user: UserRoleDep, service: EducationServiceDep, page: PageNumber = 1, size: PageSize = 20):
    return await service.orders(user.user_id, page, size)


@portal.get("/orders/{order_id}")
async def order(order_id: PositiveInt, user: UserRoleDep, service: EducationServiceDep):
    return await service.order(user.user_id, order_id)
