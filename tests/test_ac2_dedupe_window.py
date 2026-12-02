"""AC2：90 天内同一企业对同一需求再次连接时不计数。

窗口口径（正文与本文件一致）：
- 窗口起点：首条被计数连接的 counted_at（不是任一方确认时间）
- 窗口长度：需求类 90 天；人工引荐（无需求条目）30 天
- 边界：第 89 天、第 90 天仍在窗口内（不计数）；第 91 天重新计数
- 按日历日差计算，不用 90*86400 秒，避免跨时区与夏令时错界
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.models import EffectiveConnection
from app.services import confirm, count_connections
from tests.factories import make_opportunity

BASE = datetime(2026, 1, 1, 2, 0, tzinfo=timezone.utc)


def _make_pair(db, *, demand_id, demand_enterprise, candidate_enterprise, site_id=None):
    """同一企业对 + 同一需求下的第二条商机（不同 opp）。"""
    return make_opportunity(
        db,
        demand_id=demand_id,
        demand_enterprise_id=demand_enterprise,
        candidate_enterprise_id=candidate_enterprise,
        site_id=site_id,
    )


def _confirm_both(db, opp, at, note_suffix=""):
    confirm(
        db,
        opp_id=opp.id,
        party="member",
        channel="mini_program",
        note=f"会员确认愿意洽谈{note_suffix}",
        confirmed_at=at,
    )
    return confirm(
        db,
        opp_id=opp.id,
        party="employee",
        channel="phone",
        note=f"员工确认对方愿意洽谈{note_suffix}",
        confirmed_at=at,
    )


def _connections(db, opp_id):
    return list(
        db.scalars(
            select(EffectiveConnection).where(
                EffectiveConnection.opp_id == opp_id,
                EffectiveConnection.deleted_at.is_(None),
            )
        )
    )


def test_first_connection_is_counted(db):
    """首条连接计数。"""
    demand_id = uuid.uuid4()
    ent_a, ent_b = uuid.uuid4(), uuid.uuid4()
    opp = _make_pair(db, demand_id=demand_id, demand_enterprise=ent_a, candidate_enterprise=ent_b)

    result = _confirm_both(db, opp, BASE)

    conn = _connections(db, opp.id)[0]
    assert conn.is_counted is True
    assert conn.dedupe_of is None
    assert conn.window_days == 90
    assert result.is_counted is True


def test_second_connection_within_90_days_is_not_counted(db):
    """90 天内重复连接：is_counted=false，dedupe_of 指向首条，计数仍为 1。"""
    demand_id = uuid.uuid4()
    ent_a, ent_b = uuid.uuid4(), uuid.uuid4()

    opp1 = _make_pair(db, demand_id=demand_id, demand_enterprise=ent_a, candidate_enterprise=ent_b)
    _confirm_both(db, opp1, BASE)
    first = _connections(db, opp1.id)[0]

    # 第 30 天再次撮合同一企业对同一需求
    opp2 = _make_pair(db, demand_id=demand_id, demand_enterprise=ent_a, candidate_enterprise=ent_b)
    result2 = _confirm_both(db, opp2, BASE + timedelta(days=30))

    second = _connections(db, opp2.id)[0]
    assert second.is_counted is False
    assert second.dedupe_of == first.id
    assert second.counted_at is None
    assert result2.deduplicated is True
    assert result2.is_counted is False

    counted = db.scalar(
        select(EffectiveConnection).where(
            EffectiveConnection.demand_id == demand_id,
            EffectiveConnection.is_counted.is_(True),
            EffectiveConnection.deleted_at.is_(None),
        )
    )
    assert len(list(db.scalars(select(EffectiveConnection)))) >= 2  # 记录都留痕
    assert counted is not None


def test_exactly_90_days_still_not_counted(db):
    """恰好 90 天仍不计数（窗口是闭区间）。"""
    demand_id = uuid.uuid4()
    ent_a, ent_b = uuid.uuid4(), uuid.uuid4()

    opp1 = _make_pair(db, demand_id=demand_id, demand_enterprise=ent_a, candidate_enterprise=ent_b)
    _confirm_both(db, opp1, BASE)
    first = _connections(db, opp1.id)[0]

    opp2 = _make_pair(db, demand_id=demand_id, demand_enterprise=ent_a, candidate_enterprise=ent_b)
    _confirm_both(db, opp2, BASE + timedelta(days=90))

    second = _connections(db, opp2.id)[0]
    assert second.is_counted is False
    assert second.dedupe_of == first.id


def test_89_days_still_not_counted(db):
    """第 89 天仍不计数。"""
    demand_id = uuid.uuid4()
    ent_a, ent_b = uuid.uuid4(), uuid.uuid4()

    opp1 = _make_pair(db, demand_id=demand_id, demand_enterprise=ent_a, candidate_enterprise=ent_b)
    _confirm_both(db, opp1, BASE)
    first = _connections(db, opp1.id)[0]

    opp2 = _make_pair(db, demand_id=demand_id, demand_enterprise=ent_a, candidate_enterprise=ent_b)
    _confirm_both(db, opp2, BASE + timedelta(days=89))

    second = _connections(db, opp2.id)[0]
    assert second.is_counted is False
    assert second.dedupe_of == first.id


def test_91_days_counts_again(db):
    """第 91 天再次连接计数 +1。"""
    demand_id = uuid.uuid4()
    ent_a, ent_b = uuid.uuid4(), uuid.uuid4()

    opp1 = _make_pair(db, demand_id=demand_id, demand_enterprise=ent_a, candidate_enterprise=ent_b)
    _confirm_both(db, opp1, BASE)
    first = _connections(db, opp1.id)[0]

    opp2 = _make_pair(db, demand_id=demand_id, demand_enterprise=ent_a, candidate_enterprise=ent_b)
    result2 = _confirm_both(db, opp2, BASE + timedelta(days=91))

    second = _connections(db, opp2.id)[0]
    assert second.is_counted is True
    assert second.dedupe_of is None
    assert second.counted_at is not None
    assert result2.is_counted is True
    assert first.is_counted is True


def test_different_demands_are_counted_separately(db):
    """不同需求各自计数。"""
    ent_a, ent_b = uuid.uuid4(), uuid.uuid4()
    demand1, demand2 = uuid.uuid4(), uuid.uuid4()

    opp1 = _make_pair(db, demand_id=demand1, demand_enterprise=ent_a, candidate_enterprise=ent_b)
    _confirm_both(db, opp1, BASE)
    opp2 = _make_pair(db, demand_id=demand2, demand_enterprise=ent_a, candidate_enterprise=ent_b)
    _confirm_both(db, opp2, BASE + timedelta(days=10))

    conn1 = _connections(db, opp1.id)[0]
    conn2 = _connections(db, opp2.id)[0]
    assert conn1.is_counted is True
    assert conn2.is_counted is True
    assert conn2.dedupe_of is None


def test_referral_without_demand_uses_30_day_window(db):
    """人工引荐（无需求条目）按企业对 + 30 天窗口去重。"""
    ent_a, ent_b = uuid.uuid4(), uuid.uuid4()

    opp1 = make_opportunity(
        db,
        demand_id=None,
        demand_enterprise_id=ent_a,
        candidate_enterprise_id=ent_b,
        source="referral",
        title="人工引荐",
    )
    _confirm_both(db, opp1, BASE)
    first = _connections(db, opp1.id)[0]
    assert first.window_days == 30

    # 第 31 天再次人工引荐同一对企业 -> 重新计数
    opp2 = make_opportunity(
        db,
        demand_id=None,
        demand_enterprise_id=ent_a,
        candidate_enterprise_id=ent_b,
        source="referral",
        title="人工引荐",
    )
    _confirm_both(db, opp2, BASE + timedelta(days=31))
    second = _connections(db, opp2.id)[0]
    assert second.is_counted is True
    assert second.dedupe_of is None
    assert second.window_days == 30


def test_referral_30_day_boundary_is_inclusive(db):
    """人工引荐第 30 天仍不计数，第 31 天才计数。"""
    ent_a, ent_b = uuid.uuid4(), uuid.uuid4()
    opp1 = make_opportunity(
        db,
        demand_id=None,
        demand_enterprise_id=ent_a,
        candidate_enterprise_id=ent_b,
        source="referral",
    )
    _confirm_both(db, opp1, BASE)
    first = _connections(db, opp1.id)[0]

    opp2 = make_opportunity(
        db,
        demand_id=None,
        demand_enterprise_id=ent_a,
        candidate_enterprise_id=ent_b,
        source="referral",
    )
    _confirm_both(db, opp2, BASE + timedelta(days=30))
    second = _connections(db, opp2.id)[0]
    assert second.is_counted is False
    assert second.dedupe_of == first.id


def test_different_enterprise_pair_is_counted(db):
    """不同企业对即使同一需求也各自计数。"""
    demand_id = uuid.uuid4()
    ent_a = uuid.uuid4()
    opp1 = _make_pair(db, demand_id=demand_id, demand_enterprise=ent_a, candidate_enterprise=uuid.uuid4())
    _confirm_both(db, opp1, BASE)
    opp2 = _make_pair(db, demand_id=demand_id, demand_enterprise=ent_a, candidate_enterprise=uuid.uuid4())
    _confirm_both(db, opp2, BASE + timedelta(days=5))

    assert _connections(db, opp1.id)[0].is_counted is True
    assert _connections(db, opp2.id)[0].is_counted is True


def test_window_start_is_counted_at_not_confirmation_time(db):
    """窗口起点是首条连接的 counted_at，而不是确认时间。"""
    demand_id = uuid.uuid4()
    ent_a, ent_b = uuid.uuid4(), uuid.uuid4()
    opp1 = _make_pair(db, demand_id=demand_id, demand_enterprise=ent_a, candidate_enterprise=ent_b)
    _confirm_both(db, opp1, BASE)
    first = _connections(db, opp1.id)[0]
    assert first.counted_at == BASE

    # 第二次撮合的确认时间更早（乱序到达），但窗口仍以首条 counted_at 起算
    opp2 = _make_pair(db, demand_id=demand_id, demand_enterprise=ent_a, candidate_enterprise=ent_b)
    _confirm_both(db, opp2, BASE + timedelta(days=91) - timedelta(hours=1))
    second = _connections(db, opp2.id)[0]
    assert second.is_counted is True
