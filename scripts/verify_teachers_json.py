"""
职责范围：验证教师 JSON 缓存能被后端教师 API 读取，并满足公开投影和后台维护数据的基础契约。
功能边界：本脚本只做本地缓存的可重复校验，不启动服务、不请求远程源站、不验证管理员登录流程。
"""

import sys
from pathlib import Path

from fastapi import HTTPException


PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from routes.teachers import get_teacher_detail
from services.teachers_cache import load_teacher_store, load_teachers_data


EXPECTED_IDS = ["li-song", "du-wenliang", "lin-feng", "shen-dakun"]


def main():
    store = load_teacher_store()
    assert all(record.published.id == record.id for record in store.items)
    assert all(record.source_config.external_links == record.published.homepage_urls for record in store.items)

    data = load_teachers_data()
    ids = [item.id for item in data.items]

    assert ids == EXPECTED_IDS, f"unexpected teacher ids: {ids}"
    assert data.meta.source_status

    for teacher_id in EXPECTED_IDS:
        detail = get_teacher_detail(teacher_id)
        assert detail.item.id == teacher_id
        assert detail.item.name
        assert detail.item.title
        assert detail.item.source_url

    try:
        get_teacher_detail("not-found")
    except HTTPException as exc:
        assert exc.status_code == 404
    else:
        raise AssertionError("missing teacher detail should return 404")

    print("teachers json verification passed")


if __name__ == "__main__":
    main()
