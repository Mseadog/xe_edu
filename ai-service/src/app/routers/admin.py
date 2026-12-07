from typing import Any

from fastapi import APIRouter, UploadFile

from src.app.dependencies import AdminDep, AdminServiceDep

router = APIRouter(prefix="/api/v1", tags=["管理员端对应的路由"])


@router.post("/knowledge/upload")
async def upload_knowledge_endpoint(_: AdminDep,
                                    file: UploadFile,
                                    service: AdminServiceDep) -> dict[str, Any]:
    file_bytes = await file.read()
    chunks = await service.upload_knowledge(file.filename, file_bytes)
    return {"file_name": file.filename, "chunks": chunks}


@router.get("/knowledge")
async def list_knowledge_endpoint(_: AdminDep,
                                  service: AdminServiceDep) -> list[dict[str, Any]]:
    return await service.list_knowledge()


@router.get("/admin/metrics")
async def get_metric_endpoint(_: AdminDep,
                              service: AdminServiceDep) -> dict[str, Any]:
    return await service.get_metric()


@router.get("/runs")
async def get_metric_runs_endpoint(_: AdminDep,
                                   service: AdminServiceDep) -> list[dict[str, Any]]:
    return await service.get_metric_runs()


# http://47.99.140.26:8080/ai/api/v1/runs/trace_7e9ed7a654674478a37cf35a602516d8

@router.get("/runs/{trace_id}")
async def get_traces_detail_endpoint(
        trace_id: str,
        _: AdminDep,
        service: AdminServiceDep) -> dict[str, Any]:
    return await service.get_traces_detail(trace_id)
