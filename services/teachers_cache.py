"""
职责范围：定义教师介绍的公开数据、后台维护数据、审核草稿契约和 JSON 缓存读写。
功能边界：本模块不请求远程源站、不处理 FastAPI 路由权限，也不负责前端展示逻辑。
"""

import json
import re
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, validator


TEACHERS_DATA_PATH = Path(__file__).resolve().parent.parent / "data" / "teachers.json"
TEACHERS_DATA_COMMENT = (
    "职责范围：为教师介绍 API 和后台管理提供教师公开资料、来源配置和待审核同步草稿；"
    "功能边界：本文件不负责远程同步实现、数据库迁移或旧 gallery 资源。"
)


class TeacherCacheError(Exception):
    """Raised when the teacher JSON cache cannot be read or validated."""


class HomepageUrl(BaseModel):
    label: str = ""
    url: str = ""
    type: str = "profile"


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
    source_status: str = "published"
    last_synced_at: str = ""
    sync_note: str = ""
    profile_sections: list[ProfileSection] = Field(default_factory=list)

    @validator("id")
    def validate_teacher_id(cls, value: str) -> str:
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,63}", value):
            raise ValueError("teacher id must be a lowercase slug")
        return value

    @validator("research_areas", pre=True)
    def normalize_research_areas(cls, value):
        if isinstance(value, str):
            return [part.strip() for part in re.split(r"[、，,;；]+", value) if part.strip()]
        return value or []


class TeacherMeta(BaseModel):
    last_synced_at: str = ""
    source_status: str = "published"
    source_url: str = ""
    sync_note: str = ""


class PublicTeacherItem(BaseModel):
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
    last_synced_at: str = ""
    profile_sections: list[ProfileSection] = Field(default_factory=list)


class PublicTeacherMeta(BaseModel):
    last_synced_at: str = ""


class PublicTeacherListResponse(BaseModel):
    items: list[PublicTeacherItem]
    meta: PublicTeacherMeta


class PublicTeacherDetailResponse(BaseModel):
    item: PublicTeacherItem
    meta: PublicTeacherMeta


class TeacherSourceConfig(BaseModel):
    standard_homepage_url: str = ""
    external_links: list[HomepageUrl] = Field(default_factory=list)


class TeacherDraftChange(BaseModel):
    field: str
    label: str = ""
    current: Any = None
    proposed: Any = None


class TeacherDraft(BaseModel):
    status: str = "idle"
    fetched_at: str = ""
    source_url: str = ""
    message: str = ""
    extracted: dict[str, Any] = Field(default_factory=dict)
    changes: list[TeacherDraftChange] = Field(default_factory=list)


class TeacherAdminRecord(BaseModel):
    id: str
    enabled: bool = True
    sort_order: int = 0
    published: TeacherItem
    source_config: TeacherSourceConfig = Field(default_factory=TeacherSourceConfig)
    field_sources: dict[str, str] = Field(default_factory=dict)
    draft: TeacherDraft = Field(default_factory=TeacherDraft)
    updated_at: str = ""

    @validator("id")
    def validate_record_id(cls, value: str) -> str:
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,63}", value):
            raise ValueError("teacher id must be a lowercase slug")
        return value


class TeacherStore(BaseModel):
    items: list[TeacherAdminRecord]
    meta: TeacherMeta = Field(default_factory=TeacherMeta)


class TeacherAdminResponse(TeacherStore):
    pass


class TeacherSyncResponse(BaseModel):
    ok: bool = True
    items: list[TeacherAdminRecord]
    meta: TeacherMeta


def load_teacher_store(path: Path = TEACHERS_DATA_PATH) -> TeacherStore:
    try:
        raw_data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise TeacherCacheError("Teachers data not found") from exc
    except json.JSONDecodeError as exc:
        raise TeacherCacheError("Teachers data is invalid") from exc

    try:
        if _is_legacy_payload(raw_data):
            return normalize_teacher_store(_migrate_legacy_payload(raw_data))

        return normalize_teacher_store(
            TeacherStore(
                items=raw_data.get("items", []),
                meta=raw_data.get("meta", {}),
            )
        )
    except Exception as exc:
        raise TeacherCacheError(f"Teachers data failed validation: {exc}") from exc


def write_teacher_store(data: TeacherStore, path: Path = TEACHERS_DATA_PATH) -> None:
    store = normalize_teacher_store(data)
    payload = {
        "_comment": TEACHERS_DATA_COMMENT,
        "meta": _model_dump(store.meta),
        "items": [_model_dump(item) for item in store.items],
    }

    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_name(f"{path.name}.tmp")
    temp_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    temp_path.replace(path)


def load_teachers_data(path: Path = TEACHERS_DATA_PATH) -> PublicTeacherListResponse:
    return public_response_from_store(load_teacher_store(path))


def public_response_from_store(store: TeacherStore) -> PublicTeacherListResponse:
    public_items = []
    for record in normalize_teacher_store(store).items:
        if not record.enabled:
            continue

        item = record.published.copy(deep=True)
        item.id = record.id
        item.homepage_urls = record.source_config.external_links
        item.source_url = _public_source_url(record)
        public_item_data = _model_dump(item)
        public_item_data.pop("source_status", None)
        public_item_data.pop("sync_note", None)
        public_items.append(PublicTeacherItem(**public_item_data))

    return PublicTeacherListResponse(
        items=public_items,
        meta=PublicTeacherMeta(last_synced_at=store.meta.last_synced_at),
    )


def normalize_teacher_store(data: TeacherStore) -> TeacherStore:
    normalized_items = []
    seen_ids: set[str] = set()

    for index, record in enumerate(data.items):
        if record.id in seen_ids:
            continue

        seen_ids.add(record.id)
        normalized_items.append(normalize_admin_record(record, fallback_order=index))

    normalized_items.sort(key=lambda item: (item.sort_order, item.published.name, item.id))
    return TeacherStore(items=normalized_items, meta=data.meta)


def normalize_admin_record(record: TeacherAdminRecord, fallback_order: int = 0) -> TeacherAdminRecord:
    normalized = record.copy(deep=True)
    normalized.published.id = normalized.id
    normalized.published.homepage_urls = normalized.source_config.external_links
    normalized.published.source_url = _public_source_url(normalized)

    if normalized.sort_order == 0:
        normalized.sort_order = fallback_order + 1

    return normalized


def _is_legacy_payload(raw_data: dict[str, Any]) -> bool:
    items = raw_data.get("items", [])
    if not items:
        return False

    first_item = items[0]
    return isinstance(first_item, dict) and "published" not in first_item


def _migrate_legacy_payload(raw_data: dict[str, Any]) -> TeacherStore:
    legacy_items = raw_data.get("items", [])
    legacy_meta = TeacherMeta(**raw_data.get("meta", {}))
    meta = TeacherMeta(
        last_synced_at=legacy_meta.last_synced_at,
        source_status="published",
        source_url="",
        sync_note="教师资料已迁移为后台维护数据；公开页读取已发布资料。",
    )
    records = []

    for index, raw_item in enumerate(legacy_items):
        item = TeacherItem(**raw_item)
        item.source_status = "published"
        item.sync_note = "历史资料已作为已发布内容迁移。"
        source_config = TeacherSourceConfig(
            standard_homepage_url=_standard_homepage_url_from_item(item),
            external_links=item.homepage_urls,
        )
        records.append(
            TeacherAdminRecord(
                id=item.id,
                enabled=True,
                sort_order=index + 1,
                published=item,
                source_config=source_config,
                field_sources=_manual_field_sources(),
                draft=TeacherDraft(),
                updated_at=item.last_synced_at,
            )
        )

    return TeacherStore(items=records, meta=meta)


def _standard_homepage_url_from_item(item: TeacherItem) -> str:
    urls = [item.source_url, *[link.url for link in item.homepage_urls]]
    return next((url for url in urls if is_standard_homepage_url(url)), "")


def is_standard_homepage_url(url: str) -> bool:
    return bool(re.match(r"^https?://person\.zju\.edu\.cn/[^/?#]+/?$", url.strip()))


def _manual_field_sources() -> dict[str, str]:
    return {
        "name": "manual",
        "title": "manual",
        "affiliation": "manual",
        "research_areas": "manual",
        "summary": "manual",
        "bio": "manual",
        "email": "manual",
        "avatar_url": "manual",
    }


def _public_source_url(record: TeacherAdminRecord) -> str:
    if record.source_config.standard_homepage_url:
        return record.source_config.standard_homepage_url

    first_link = next((link.url for link in record.source_config.external_links if link.url), "")
    return first_link or record.published.source_url


def _model_dump(model: BaseModel) -> dict[str, Any]:
    if hasattr(model, "model_dump"):
        return model.model_dump()

    return model.dict()
