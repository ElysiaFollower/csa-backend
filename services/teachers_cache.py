"""
职责范围：定义教师介绍数据契约、白名单排序和 JSON 缓存读写。
功能边界：本模块不请求远程源站、不处理 FastAPI 路由权限，也不负责前端展示逻辑。
"""

import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, validator


TEACHERS_DATA_PATH = Path(__file__).resolve().parent.parent / "data" / "teachers.json"
TEACHER_ORDER = ["li-song", "du-wenliang", "lin-feng", "shen-dakun"]
TEACHER_WHITELIST = set(TEACHER_ORDER)
TEACHERS_DATA_COMMENT = (
    "职责范围：为教师介绍 API 提供四位白名单教师缓存数据；"
    "功能边界：本文件不负责远程同步实现、数据库迁移、旧 gallery 资源或非白名单教师资料。"
)


class TeacherCacheError(Exception):
    """Raised when the teacher JSON cache cannot be read or validated."""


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


def load_teachers_data(path: Path = TEACHERS_DATA_PATH) -> TeacherListResponse:
    try:
        raw_data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise TeacherCacheError("Teachers seed data not found") from exc
    except json.JSONDecodeError as exc:
        raise TeacherCacheError("Teachers seed data is invalid") from exc

    try:
        response = TeacherListResponse(
            items=raw_data.get("items", []),
            meta=raw_data.get("meta", {}),
        )
    except Exception as exc:
        raise TeacherCacheError(f"Teachers seed data failed validation: {exc}") from exc

    return normalize_teachers_response(response)


def write_teachers_data(data: TeacherListResponse, path: Path = TEACHERS_DATA_PATH) -> None:
    response = normalize_teachers_response(data)
    payload = {
        "_comment": TEACHERS_DATA_COMMENT,
        "meta": _model_dump(response.meta),
        "items": [_model_dump(item) for item in response.items],
    }

    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_name(f"{path.name}.tmp")
    temp_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    temp_path.replace(path)


def normalize_teachers_response(data: TeacherListResponse) -> TeacherListResponse:
    items_by_id = {item.id: item for item in data.items if item.id in TEACHER_WHITELIST}
    sorted_items = [items_by_id[teacher_id] for teacher_id in TEACHER_ORDER if teacher_id in items_by_id]
    return TeacherListResponse(items=sorted_items, meta=data.meta)


def _model_dump(model: BaseModel) -> dict[str, Any]:
    if hasattr(model, "model_dump"):
        return model.model_dump()

    return model.dict()
