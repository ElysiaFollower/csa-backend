"""
职责范围：提供教师介绍页 JSON 阶段的公开教师列表、详情读取和受保护的同步触发接口。
功能边界：本路由只读取本地 JSON seed，不执行远程爬取、数据库写入、头像托管或管理后台 CRUD。
"""

import json
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field, validator

from misc.auth import login_required_publisher


router = APIRouter()

TEACHERS_DATA_PATH = Path(__file__).resolve().parent.parent / "data" / "teachers.json"
TEACHER_WHITELIST = {"li-song", "du-wenliang", "lin-feng", "shen-dakun"}


class HomepageUrl(BaseModel):
    label: str = ""
    url: str = ""
    type: str = ""


class ProfileSection(BaseModel):
    title: str = ""
    content: str = ""


class TeacherItem(BaseModel):
    id: str
    name: str
    title: str = ""
    affiliation: str = ""
    research_areas: list[str] = Field(default_factory=list)
    summary: str = ""
    bio: str = ""
    email: str = ""
    avatar_url: str = ""
    homepage_urls: list[HomepageUrl] = Field(default_factory=list)
    source_url: str = ""
    source_status: str = "manual_seed"
    last_synced_at: str = ""
    sync_note: str = ""
    profile_sections: list[ProfileSection] = Field(default_factory=list)

    @validator("id")
    def validate_teacher_id(cls, value: str) -> str:
        if value not in TEACHER_WHITELIST:
            raise ValueError("teacher is not in whitelist")
        return value


class TeacherMeta(BaseModel):
    last_synced_at: str = ""
    source_status: str = "manual_seed"
    source_url: str = ""
    sync_note: str = ""


class TeacherListResponse(BaseModel):
    items: list[TeacherItem]
    meta: TeacherMeta


class TeacherDetailResponse(BaseModel):
    item: TeacherItem
    meta: TeacherMeta


class TeacherSyncResponse(TeacherListResponse):
    ok: bool = True


def load_teachers_data() -> TeacherListResponse:
    try:
        raw_data = json.loads(TEACHERS_DATA_PATH.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Teachers seed data not found",
        )
    except json.JSONDecodeError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Teachers seed data is invalid",
        )

    try:
        response = TeacherListResponse(
            items=raw_data.get("items", []),
            meta=raw_data.get("meta", {}),
        )
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Teachers seed data failed validation: {exc}",
        )

    sorted_items = sorted(
        response.items,
        key=lambda item: ["li-song", "du-wenliang", "lin-feng", "shen-dakun"].index(item.id),
    )

    return TeacherListResponse(items=sorted_items, meta=response.meta)


@router.get("/list", response_model=TeacherListResponse)
def get_teacher_list():
    return load_teachers_data()


@router.get("/detail", response_model=TeacherDetailResponse)
def get_teacher_detail(id: str):
    data = load_teachers_data()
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
    data = load_teachers_data()
    meta = data.meta.copy(deep=True)
    meta.sync_note = "JSON seed reloaded; remote source sync is not implemented in this phase."

    return TeacherSyncResponse(ok=True, items=data.items, meta=meta)
