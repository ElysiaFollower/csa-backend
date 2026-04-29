"""
职责范围：提供教师介绍页公开教师列表、详情读取和受保护的同步触发接口。
功能边界：本路由只处理 HTTP 入参、响应和权限，不直接实现缓存读写、远程爬取或教师数据编辑。
"""

from fastapi import APIRouter, Depends, HTTPException, status

from misc.auth import login_required_publisher
from services.teachers_cache import (
    TeacherCacheError,
    TeacherDetailResponse,
    TeacherListResponse,
    TeacherSyncResponse,
    load_teachers_data,
)


router = APIRouter()

def load_teachers_or_503() -> TeacherListResponse:
    try:
        return load_teachers_data()
    except TeacherCacheError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc


@router.get("/list", response_model=TeacherListResponse)
def get_teacher_list():
    return load_teachers_or_503()


@router.get("/detail", response_model=TeacherDetailResponse)
def get_teacher_detail(id: str):
    data = load_teachers_or_503()
    teacher = next((item for item in data.items if item.id == id), None)

    if teacher is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Teacher not found",
        )

    return TeacherDetailResponse(item=teacher, meta=data.meta)


@router.post(
    "/sync",
    response_model=TeacherSyncResponse,
    dependencies=[Depends(login_required_publisher)],
)
def sync_teachers_json():
    data = load_teachers_or_503()
    meta = data.meta.copy(deep=True)
    meta.sync_note = "JSON seed reloaded; remote source sync is not implemented in this phase."

    return TeacherSyncResponse(ok=True, items=data.items, meta=meta)
