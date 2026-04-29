"""
职责范围：验证教师 JSON 缓存能被后端教师 API 读取并满足四位白名单教师的基础契约。
功能边界：本脚本只做本地缓存的可重复校验，不启动服务、不请求远程源站、不验证管理员登录流程。
"""

import sys
from pathlib import Path

from fastapi import HTTPException


PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from routes.teachers import get_teacher_detail, load_teachers_data


EXPECTED_IDS = ["li-song", "du-wenliang", "lin-feng", "shen-dakun"]


def main():
    data = load_teachers_data()
    ids = [item.id for item in data.items]

    assert ids == EXPECTED_IDS, f"unexpected teacher ids: {ids}"
    assert data.meta.source_status in {"manual_seed", "synced", "failed"}
    assert data.meta.source_url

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
