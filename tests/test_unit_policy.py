"""不依赖数据库的口径单元测试（窗口日历日差、note 归一化、企业对键）。"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from app.services import (
    NoteRequired,
    calendar_days_between,
    enterprise_pair_key,
    normalize_note,
)


def test_calendar_days_between_is_calendar_based():
    base = datetime(2026, 1, 1, 23, 0, tzinfo=timezone.utc)
    assert calendar_days_between(base, base) == 0
    # 23 小时后跨了一个日历日（北京时间 2026-01-02 07:00）
    assert calendar_days_between(datetime(2026, 1, 2, 22, 0, tzinfo=timezone.utc), base) == 1
    # 不足 24 小时但跨了日历日（基准落在上海时区 1 月 1 日 23:00，2 小时后就是 1 月 2 日）
    assert calendar_days_between(datetime(2026, 1, 1, 17, 0, tzinfo=timezone.utc), datetime(2026, 1, 1, 15, 0, tzinfo=timezone.utc)) == 1


def test_enterprise_pair_key_is_order_independent():
    a, b = "11111111-1111-1111-1111-111111111111", "22222222-2222-2222-2222-222222222222"
    assert enterprise_pair_key(a, b) == enterprise_pair_key(b, a)


def test_normalize_note_strips_and_rejects_blank():
    assert normalize_note(" 依据 ") == "依据"
    with pytest.raises(NoteRequired):
        normalize_note("   ")
    with pytest.raises(NoteRequired):
        normalize_note(None)
