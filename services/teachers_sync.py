"""
职责范围：抓取并解析教师介绍页的公开源站资料，产出可合并的同步字段。
功能边界：本模块不处理 FastAPI 权限、不直接写缓存文件，也不开放管理后台编辑能力。
"""

import re
from dataclasses import dataclass, field
from datetime import datetime
from html.parser import HTMLParser

import requests

from services.teachers_cache import TEACHER_ORDER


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


class TeacherSyncError(Exception):
    """Raised when remote teacher sources cannot be fetched or parsed."""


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
    title_text = f"{record.title}，" if record.title else ""

    if areas:
        summary = f"公开来源列出的研究方向包括{areas}。"
        bio = f"{record.name}为{title_text}公开来源列出的研究方向包括{areas}。"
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
