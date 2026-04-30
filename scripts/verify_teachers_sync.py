"""
职责范围：验证教师同步器的白名单解析、缓存合并和同步失败回退行为。
功能边界：本脚本使用本地 HTML fixture 和 fake session，不请求真实源站、不修改缓存文件、不验证登录权限。
"""

import sys
from pathlib import Path

import requests


PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

import routes.teachers as teachers_route
from services.teachers_cache import TEACHER_ORDER, TEACHERS_DATA_PATH, load_teachers_data
from services.teachers_sync import (
    ICS_ROSTER_URL,
    PROFILE_SOURCES,
    FetchAttempt,
    TeacherSyncError,
    parse_ics_roster,
    sync_teacher_roster,
)


ICS_FIXTURE = """
<html><body>
  <p>其他教师</p><p>，教授</p><p>研究方向：不应进入结果</p>
  <p>杜文亮</p><p>，</p><p>求是讲席教授</p><p>ACM/IEEE Fellow</p>
  <p>研究方向：网络系统仿真、互联网、无线移动网、车联网、工控网</p>
  <p>林峰</p><p>，百人计划研究员，</p><p>博导</p>
  <p>研究方向：物联网安全、智能网联车安全、人工智能安全、无线感知</p>
  <p>李松</p><p>，百人计划研究员，</p><p>博导</p>
  <p>研究方向：漏洞挖掘、网络安全、系统安全、程序分析</p>
  <p>申大坤</p><p>，研究员</p><p>研究方向：</p><p>系统安全、</p><p>IoT 安全、软件供应链</p>
  <p>后续教师</p><p>，研究员</p><p>研究方向：不应拼接</p>
</body></html>
"""

SONG_LI_FIXTURE = """
<html><body>
  <p>李松，浙江大学百人计划研究员，博导。主要研究方向为程序分析、漏洞挖掘、应用安全等。</p>
</body></html>
"""

DU_WENLIANG_FIXTURE = """
<html><body>
  <p>Wenliang Du</p><p>博士</p><p>求是讲席教授</p><p>|</p><p>博士生导师</p>
  <p>单位</p><p>计算机科学与技术学院</p>
  <p>邮箱</p><p>wenliangdu@zju.edu.cn</p>
  <p>研究方向</p><p>网络空间安全，系统安全，网络仿真</p>
</body></html>
"""

LIN_FENG_FIXTURE = """
<html><body>
  <p>林峰</p><p>博士</p><p>百人计划研究员</p><p>|</p><p>博士生导师</p>
  <p>单位</p><p>计算机科学与技术学院</p>
  <p>邮箱</p><p>flin@zju.edu.cn</p>
  <p>研究方向</p><p>智能网联车安全，物联网安全，人工智能安全，无线感知攻防，生物识别身份认证</p>
</body></html>
"""


class FakeResponse:
    def __init__(self, text: str) -> None:
        self.text = text
        self.status_code = 200
        self.encoding = "utf-8"
        self.apparent_encoding = "utf-8"

    def raise_for_status(self) -> None:
        return None


class FixtureSession:
    def __init__(self, responses: dict[str, str]) -> None:
        self.responses = responses

    def get(self, url: str, **kwargs):
        if url not in self.responses:
            raise requests.ConnectionError(f"missing fixture for {url}")

        return FakeResponse(self.responses[url])


class FailingSession:
    def get(self, url: str, **kwargs):
        raise requests.ConnectionError("forced offline")


def main():
    cached_data = load_teachers_data()

    parsed_records = parse_ics_roster(ICS_FIXTURE)
    assert list(parsed_records.keys()) == TEACHER_ORDER
    assert parsed_records["shen-dakun"].research_areas == ["系统安全", "IoT 安全", "软件供应链"]
    assert "其他教师" not in [record.name for record in parsed_records.values()]

    fixture_session = FixtureSession(
        {
            ICS_ROSTER_URL: ICS_FIXTURE,
            PROFILE_SOURCES["li-song"]: SONG_LI_FIXTURE,
            PROFILE_SOURCES["du-wenliang"]: DU_WENLIANG_FIXTURE,
            PROFILE_SOURCES["lin-feng"]: LIN_FENG_FIXTURE,
        }
    )
    sync_result = sync_teacher_roster(cached_data, session=fixture_session)
    assert [item.id for item in sync_result.data.items] == TEACHER_ORDER
    assert sync_result.data.meta.source_status == "synced"
    assert all(item.source_status == "synced" for item in sync_result.data.items)
    assert sync_result.data.items[1].email == "wenliangdu@zju.edu.cn"
    assert "ACM/IEEE Fellow" in sync_result.data.items[1].title
    assert "车联网安全" not in sync_result.data.items[1].research_areas
    assert "无线感知攻防" in sync_result.data.items[2].research_areas
    assert "无线感知" not in sync_result.data.items[2].research_areas

    try:
        sync_teacher_roster(cached_data, session=FailingSession())
    except TeacherSyncError as exc:
        assert exc.attempts[0].status == "blocked"
        assert exc.attempts[0].blocker_category == "network"
    else:
        raise AssertionError("network failure should raise TeacherSyncError")

    original_sync = teachers_route.sync_teacher_roster
    before = TEACHERS_DATA_PATH.read_bytes()

    def fail_sync(_data):
        raise TeacherSyncError(
            "forced failure",
            attempts=[
                FetchAttempt(
                    url=ICS_ROSTER_URL,
                    status="blocked",
                    mechanism="fixture",
                    blocker_category="network",
                    evidence="forced failure",
                )
            ],
        )

    try:
        teachers_route.sync_teacher_roster = fail_sync
        response = teachers_route.sync_teachers_json()
    finally:
        teachers_route.sync_teacher_roster = original_sync

    after = TEACHERS_DATA_PATH.read_bytes()
    assert response.ok is False
    assert response.meta.source_status == "failed"
    assert before == after

    print("teachers sync verification passed")


if __name__ == "__main__":
    main()
