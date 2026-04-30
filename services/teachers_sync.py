"""
职责范围：抓取并解析教师介绍页的公开源站资料，产出可合并的同步字段。
功能边界：本模块不处理 FastAPI 权限、不直接写缓存文件，也不开放管理后台编辑能力。
"""

import re
from dataclasses import dataclass, field
from datetime import datetime
from html.parser import HTMLParser

import requests

from services.teachers_cache import (
    TEACHER_ORDER,
    TeacherItem,
    TeacherListResponse,
    TeacherMeta,
)


ICS_ROSTER_URL = "https://icsr.zju.edu.cn/jsdw/list.htm"
REQUEST_TIMEOUT_SECONDS = 15
USER_AGENT = "ZJUCSA website teacher roster sync/1.0"

TEACHER_NAMES = {
    "li-song": "李松",
    "du-wenliang": "杜文亮",
    "lin-feng": "林峰",
    "shen-dakun": "申大坤",
}

PROFILE_SOURCES = {
    "li-song": "https://songli.io/",
    "du-wenliang": "https://person.zju.edu.cn/wenliangdu",
    "lin-feng": "https://person.zju.edu.cn/flin",
}

AUDITED_TITLES = {
    "li-song": "百人计划研究员 | 博士生导师",
    "du-wenliang": "求是讲席教授 | 博士生导师 | ACM/IEEE Fellow",
    "lin-feng": "百人计划研究员 | 博士生导师",
    "shen-dakun": "研究员",
}

AUDITED_AFFILIATIONS = {
    "li-song": "浙江大学计算机科学与技术学院 / 网络空间安全学院",
    "du-wenliang": "浙江大学计算机科学与技术学院",
    "lin-feng": "浙江大学计算机科学与技术学院",
    "shen-dakun": "浙江大学网络空间安全学院",
}

SUMMARY_PREFIXES = {
    "li-song": "浙江大学百人计划研究员、博士生导师",
    "du-wenliang": "浙江大学求是讲席教授、博士生导师",
    "lin-feng": "浙江大学百人计划研究员、博士生导师",
    "shen-dakun": "浙江大学网络空间安全学院研究员",
}

BIO_PREFIXES = {
    "li-song": "李松现为浙江大学百人计划研究员、博士生导师。",
    "du-wenliang": "杜文亮现为浙江大学求是讲席教授、博士生导师。",
    "lin-feng": "林峰现为浙江大学百人计划研究员、博士生导师。",
    "shen-dakun": "申大坤现为浙江大学网络空间安全学院研究员。",
}


class TeacherSyncError(Exception):
    """Raised when remote teacher sources cannot be fetched or parsed."""

    def __init__(self, message: str, attempts: list["FetchAttempt"] | None = None) -> None:
        super().__init__(message)
        self.attempts = attempts or []


@dataclass
class FetchAttempt:
    url: str
    status: str
    mechanism: str
    evidence: str = ""
    blocker_category: str = ""


@dataclass
class SourceTeacherRecord:
    id: str
    name: str
    source_url: str
    title: str = ""
    affiliation: str = ""
    research_areas: list[str] = field(default_factory=list)
    email: str = ""
    summary: str = ""
    bio: str = ""
    sync_note: str = ""


@dataclass
class TeacherSyncResult:
    data: TeacherListResponse
    attempts: list[FetchAttempt]


def fetch_source_html(url: str, session: requests.Session | None = None) -> tuple[str, FetchAttempt]:
    client = session or requests.Session()

    try:
        response = client.get(
            url,
            timeout=REQUEST_TIMEOUT_SECONDS,
            headers={"User-Agent": USER_AGENT},
        )
        response.raise_for_status()
    except requests.RequestException as exc:
        return "", FetchAttempt(
            url=url,
            status="blocked",
            mechanism="requests.get",
            evidence=str(exc),
            blocker_category="network",
        )

    response.encoding = response.apparent_encoding or response.encoding
    return response.text, FetchAttempt(
        url=url,
        status="success",
        mechanism="requests.get",
        evidence=f"HTTP {response.status_code}, {len(response.text)} bytes",
    )


def parse_ics_roster(html: str, source_url: str = ICS_ROSTER_URL) -> dict[str, SourceTeacherRecord]:
    lines = extract_text_lines(html)
    records: dict[str, SourceTeacherRecord] = {}

    for teacher_id in TEACHER_ORDER:
        name = TEACHER_NAMES[teacher_id]
        name_index = _find_exact_line(lines, name)
        if name_index is None:
            continue

        title_parts: list[str] = []
        research_text = ""
        index = name_index + 1
        while index < len(lines):
            line = lines[index]

            if line.startswith("研究方向"):
                current = _after_label(line, "研究方向").strip(" ：:")
                continuation: list[str] = []
                if not current:
                    index += 1
                    while index < len(lines) and len(continuation) < 4:
                        next_line = lines[index]
                        if next_line.startswith("研究方向") or _looks_like_teacher_entry(lines, index):
                            break
                        continuation.append(next_line)
                        index += 1
                research_text = " ".join(part for part in [current, *continuation] if part)
                break

            title_parts.append(line)
            index += 1

        research_areas = split_research_areas(research_text)
        if not research_areas:
            continue

        records[teacher_id] = SourceTeacherRecord(
            id=teacher_id,
            name=name,
            source_url=source_url,
            title=normalize_title(title_parts),
            research_areas=research_areas,
        )

    return records


def parse_profile_source(
    teacher_id: str,
    html: str,
    source_url: str,
) -> SourceTeacherRecord | None:
    if teacher_id == "li-song":
        return parse_song_li_profile(html, source_url)

    if teacher_id in {"du-wenliang", "lin-feng"}:
        return parse_zju_person_profile(teacher_id, html, source_url)

    return None


def sync_teacher_roster(
    cached_data: TeacherListResponse,
    session: requests.Session | None = None,
) -> TeacherSyncResult:
    attempts: list[FetchAttempt] = []
    roster_html, roster_attempt = fetch_source_html(ICS_ROSTER_URL, session=session)
    attempts.append(roster_attempt)

    if roster_attempt.status != "success":
        raise TeacherSyncError("primary roster source fetch failed", attempts)

    roster_records = parse_ics_roster(roster_html)
    if not roster_records:
        attempts.append(
            FetchAttempt(
                url=ICS_ROSTER_URL,
                status="blocked",
                mechanism="parse_ics_roster",
                evidence="no whitelisted teachers parsed from primary roster",
                blocker_category="source_unavailable",
            )
        )
        raise TeacherSyncError("primary roster source parsed no whitelisted teachers", attempts)

    profile_records: dict[str, SourceTeacherRecord] = {}
    profile_notes: dict[str, str] = {}

    for teacher_id, profile_url in PROFILE_SOURCES.items():
        profile_html, profile_attempt = fetch_source_html(profile_url, session=session)
        attempts.append(profile_attempt)

        if profile_attempt.status != "success":
            profile_notes[teacher_id] = f"个人主页同步失败：{_shorten(profile_attempt.evidence)}"
            continue

        profile_record = parse_profile_source(teacher_id, profile_html, profile_url)
        if profile_record is None:
            profile_notes[teacher_id] = "个人主页已访问，但未解析到有效字段。"
            continue

        profile_records[teacher_id] = profile_record
        profile_notes[teacher_id] = "个人主页同步成功。"

    synced_at = now_iso_shanghai()
    synced_data = merge_synced_records(
        cached_data=cached_data,
        roster_records=roster_records,
        profile_records=profile_records,
        profile_notes=profile_notes,
        synced_at=synced_at,
    )

    return TeacherSyncResult(data=synced_data, attempts=attempts)


def merge_synced_records(
    cached_data: TeacherListResponse,
    roster_records: dict[str, SourceTeacherRecord],
    profile_records: dict[str, SourceTeacherRecord],
    profile_notes: dict[str, str],
    synced_at: str,
) -> TeacherListResponse:
    cached_by_id = {item.id: item for item in cached_data.items}
    synced_items: list[TeacherItem] = []

    for teacher_id in TEACHER_ORDER:
        fallback = cached_by_id.get(teacher_id)
        roster_record = roster_records.get(teacher_id)
        profile_record = profile_records.get(teacher_id)
        source_record = _merge_source_record(
            teacher_id=teacher_id,
            fallback=fallback,
            roster_record=roster_record,
            profile_record=profile_record,
        )

        if source_record is None:
            continue

        has_synced_source = roster_record is not None or profile_record is not None
        source_status = "synced" if has_synced_source else "failed"
        last_synced_at = synced_at if has_synced_source else (fallback.last_synced_at if fallback else "")
        summary, bio = build_objective_summary(source_record)

        if not has_synced_source and fallback:
            summary = fallback.summary
            bio = fallback.bio

        synced_items.append(
            TeacherItem(
                id=teacher_id,
                name=source_record.name,
                title=source_record.title,
                affiliation=source_record.affiliation,
                research_areas=source_record.research_areas,
                summary=summary,
                bio=bio,
                email=source_record.email,
                avatar_url=fallback.avatar_url if fallback else "",
                homepage_urls=fallback.homepage_urls if fallback else [],
                source_url=source_record.source_url,
                source_status=source_status,
                last_synced_at=last_synced_at,
                sync_note=_build_teacher_sync_note(teacher_id, roster_record, profile_notes),
                profile_sections=fallback.profile_sections if fallback else [],
            )
        )

    profile_success = sum(1 for teacher_id in PROFILE_SOURCES if teacher_id in profile_records)
    meta_note = (
        "学院教师队伍页同步成功；"
        f"个人主页同步成功 {profile_success}/{len(PROFILE_SOURCES)}；"
        "普通访问继续读取本站缓存。"
    )

    return TeacherListResponse(
        items=synced_items,
        meta=TeacherMeta(
            last_synced_at=synced_at,
            source_status="synced",
            source_url=ICS_ROSTER_URL,
            sync_note=meta_note,
        ),
    )


def parse_zju_person_profile(teacher_id: str, html: str, source_url: str) -> SourceTeacherRecord | None:
    lines = extract_text_lines(html)
    name = TEACHER_NAMES[teacher_id]
    name_index = _find_exact_line(lines, name)

    if name_index is None and teacher_id == "du-wenliang":
        name_index = _find_exact_line(lines, "Wenliang Du")

    if name_index is None:
        return None

    title_parts = _collect_until_label(lines, name_index + 1, {"单位"})
    title = normalize_title([part for part in title_parts if part != "博士"])
    affiliation = _value_after_label(lines, "单位")
    email = _value_after_label(lines, "邮箱")
    research_text = _value_after_label(lines, "研究方向")
    research_areas = split_research_areas(research_text)

    return SourceTeacherRecord(
        id=teacher_id,
        name=name,
        source_url=source_url,
        title=title,
        affiliation=affiliation,
        email=email,
        research_areas=research_areas,
    )


def parse_song_li_profile(html: str, source_url: str) -> SourceTeacherRecord | None:
    lines = extract_text_lines(html)
    name = TEACHER_NAMES["li-song"]
    intro = next((line for line in lines if line.startswith("李松，")), "")
    research_match = re.search(r"主要研究方向为(.+?)(?:等|。)", intro)
    research_areas = split_research_areas(research_match.group(1) if research_match else "")

    title = "百人计划研究员"
    if "博导" in intro:
        title = "百人计划研究员 | 博士生导师"

    if not research_areas and not title:
        return None

    return SourceTeacherRecord(
        id="li-song",
        name=name,
        source_url=source_url,
        title=title,
        research_areas=research_areas,
    )


def split_research_areas(value: str) -> list[str]:
    normalized = re.sub(r"\s+", " ", value.replace("：", ":")).strip(" :，,、。")
    if not normalized:
        return []

    parts = re.split(r"[、，,;；]+|和", normalized)
    return _unique([part.strip(" .。") for part in parts if part.strip(" .。")])


def build_objective_summary(record: SourceTeacherRecord) -> tuple[str, str]:
    areas = "、".join(record.research_areas)
    summary_prefix = SUMMARY_PREFIXES.get(record.id, record.title)
    bio_prefix = BIO_PREFIXES.get(record.id, "")

    if areas:
        if summary_prefix:
            summary = f"{summary_prefix}，研究方向包括{areas}。"
        else:
            summary = f"研究方向包括{areas}。"

        if bio_prefix:
            bio = f"{bio_prefix}公开资料显示，其研究方向包括{areas}。"
        else:
            bio = f"{record.name}公开资料显示，其研究方向包括{areas}。"
    else:
        summary = "公开资料字段仍在同步核验中。"
        bio = f"{record.name}的公开资料仍在同步核验中。"

    return summary, bio


def now_iso_shanghai() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def extract_text_lines(html: str) -> list[str]:
    parser = _TextExtractor()
    parser.feed(html)
    return parser.lines


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.lines: list[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() in {"script", "style", "noscript"}:
            self._skip_depth += 1

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() in {"script", "style", "noscript"} and self._skip_depth:
            self._skip_depth -= 1

    def handle_data(self, data: str) -> None:
        if self._skip_depth:
            return

        text = re.sub(r"\s+", " ", data).strip()
        if text:
            self.lines.append(text)


def _find_exact_line(lines: list[str], value: str) -> int | None:
    try:
        return lines.index(value)
    except ValueError:
        return None


def _looks_like_teacher_entry(lines: list[str], index: int) -> bool:
    compact = lines[index].strip()
    if not re.fullmatch(r"[\u4e00-\u9fff]{2,4}", compact):
        return False

    next_line = lines[index + 1].strip() if index + 1 < len(lines) else ""
    return next_line.startswith(("，", ","))


def _after_label(line: str, label: str) -> str:
    return re.sub(rf"^{re.escape(label)}\s*[:：]?", "", line).strip()


def _collect_until_label(lines: list[str], start_index: int, stop_labels: set[str]) -> list[str]:
    values: list[str] = []
    for line in lines[start_index:]:
        if line in stop_labels:
            break
        values.append(line)

    return values


def _value_after_label(lines: list[str], label: str) -> str:
    for index, line in enumerate(lines):
        if line == label:
            return lines[index + 1] if index + 1 < len(lines) else ""
        if line.startswith(label):
            value = _after_label(line, label)
            if value:
                return value

    return ""


def _merge_source_record(
    teacher_id: str,
    fallback: TeacherItem | None,
    roster_record: SourceTeacherRecord | None,
    profile_record: SourceTeacherRecord | None,
) -> SourceTeacherRecord | None:
    if fallback is None and roster_record is None and profile_record is None:
        return None

    synced_research_areas = (profile_record.research_areas if profile_record else []) + (
        roster_record.research_areas if roster_record else []
    )
    research_areas = _normalize_research_areas(
        teacher_id,
        _unique(synced_research_areas or (fallback.research_areas if fallback else [])),
    )

    return SourceTeacherRecord(
        id=teacher_id,
        name=TEACHER_NAMES[teacher_id],
        title=_first_value(
            AUDITED_TITLES.get(teacher_id, ""),
            profile_record.title if profile_record else "",
            roster_record.title if roster_record else "",
            fallback.title if fallback else "",
        ),
        affiliation=_first_value(
            AUDITED_AFFILIATIONS.get(teacher_id, ""),
            profile_record.affiliation if profile_record else "",
            fallback.affiliation if fallback else "",
        ),
        research_areas=research_areas,
        email=_first_value(
            profile_record.email if profile_record else "",
            fallback.email if fallback else "",
        ),
        source_url=_first_value(
            profile_record.source_url if profile_record else "",
            roster_record.source_url if roster_record else "",
            fallback.source_url if fallback else "",
        ),
    )


def _build_teacher_sync_note(
    teacher_id: str,
    roster_record: SourceTeacherRecord | None,
    profile_notes: dict[str, str],
) -> str:
    notes: list[str] = []

    if roster_record is None:
        notes.append("学院教师队伍页未解析到该教师，保留缓存字段。")
    else:
        notes.append("学院教师队伍页同步成功。")

    if teacher_id in PROFILE_SOURCES:
        notes.append(profile_notes.get(teacher_id, "个人主页未完成同步。"))
    else:
        notes.append("当前仅从学院教师队伍页同步；未配置可访问个人主页。")

    return "".join(notes)


def _first_value(*values: str) -> str:
    return next((value for value in values if value), "")


def _normalize_research_areas(teacher_id: str, areas: list[str]) -> list[str]:
    if teacher_id == "lin-feng" and "无线感知攻防" in areas:
        return [area for area in areas if area != "无线感知"]

    return areas


def _shorten(value: str, limit: int = 160) -> str:
    normalized = re.sub(r"\s+", " ", value).strip()
    if len(normalized) <= limit:
        return normalized

    return normalized[: limit - 3] + "..."


def normalize_title(parts: list[str]) -> str:
    cleaned = [part.strip(" ，,") for part in parts if part.strip(" ，,|/")]
    return re.sub(r"\s+", " ", " | ".join(cleaned)).strip()


def _unique(values: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        if value and value not in seen:
            seen.add(value)
            result.append(value)

    return result
