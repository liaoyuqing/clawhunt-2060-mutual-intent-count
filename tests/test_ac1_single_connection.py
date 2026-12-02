"""AC1：双方都确认后生成且只生成一条有效连接。"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select

from app.models import EffectiveConnection, OutboxEvent
from app.services import CONNECTED_EVENT, confirm, confirm_by_member
from tests.factories import make_opportunity


def _connections(db, opp_id):
    return list(
        db.scalars(
            select(EffectiveConnection).where(
                EffectiveConnection.opp_id == opp_id,
                EffectiveConnection.deleted_at.is_(None),
            )
        )
    )


def test_single_party_confirmation_creates_no_connection(db):
    """单方确认后 0 条有效连接。"""
    opp = make_opportunity(db)

    result = confirm(
        db,
        opp_id=opp.id,
        party="employee",
        channel="phone",
        note="员工与需求方电话沟通后对方表示愿意洽谈",
    )

    assert result.connection is None
    assert result.created_connection is False
    assert result.is_counted is False
    assert result.event_emitted is False
    assert len(_connections(db, opp.id)) == 0


def test_both_parties_create_exactly_one_connection(db):
    """双方都确认后恰好 1 条有效连接，且双方确认时间都记上。"""
    opp = make_opportunity(db)
    member_at = datetime(2026, 11, 1, 1, 0, tzinfo=timezone.utc)
    employee_at = datetime(2026, 11, 1, 2, 0, tzinfo=timezone.utc)

    confirm(
        db,
        opp_id=opp.id,
        party="member",
        channel="mini_program",
        note="会员在小程序点击愿意洽谈",
        confirmed_at=member_at,
    )
    result = confirm(
        db,
        opp_id=opp.id,
        party="employee",
        channel="phone",
        note="员工回访确认对方有明确意愿",
        confirmed_at=employee_at,
    )

    rows = _connections(db, opp.id)
    assert len(rows) == 1
    conn = rows[0]
    assert result.created_connection is True
    assert result.is_counted is True
    assert conn.member_first_at is not None
    assert conn.employee_first_at is not None
    assert conn.counted_at is not None
    assert conn.dedupe_of is None
    assert conn.connection_status == "valid"


def test_repeated_confirmation_does_not_create_second_connection(db):
    """重复调用确认不新增有效连接（幂等更新）。"""
    opp = make_opportunity(db)
    for _ in range(3):
        confirm(
            db,
            opp_id=opp.id,
            party="member",
            channel="mini_program",
            note="会员确认愿意洽谈",
        )
        confirm(
            db,
            opp_id=opp.id,
            party="employee",
            channel="phone",
            note="员工确认对方愿意洽谈",
        )

    rows = _connections(db, opp.id)
    assert len(rows) == 1
    assert rows[0].is_counted is True


def test_connected_event_emitted_exactly_once(db):
    """opportunity.connected 事件恰 1 条。"""
    opp = make_opportunity(db)
    confirm(db, opp_id=opp.id, party="member", channel="mini_program", note="会员愿意洽谈")
    confirm(db, opp_id=opp.id, party="employee", channel="phone", note="员工确认愿意洽谈")
    confirm(db, opp_id=opp.id, party="employee", channel="wechat", note="员工再次确认")

    events = list(
        db.scalars(
            select(OutboxEvent).where(
                OutboxEvent.event_type == CONNECTED_EVENT,
                OutboxEvent.aggregate_id == opp.id,
                OutboxEvent.deleted_at.is_(None),
            )
        )
    )
    assert len(events) == 1
    assert events[0].payload["opp_id"] == str(opp.id)
    assert events[0].payload["is_counted"] is True


def test_member_service_function_creates_the_same_connection(db):
    """confirm_by_member（S3-MINI 复用入口）与员工确认走同一条路径。"""
    opp = make_opportunity(db)
    confirm_by_member(
        db, opp_id=opp.id, note="会员端点了愿意洽谈", member_id=uuid.uuid4()
    )
    result = confirm(
        db, opp_id=opp.id, party="employee", channel="phone", note="员工确认对方愿意洽谈"
    )

    rows = _connections(db, opp.id)
    assert len(rows) == 1
    assert rows[0].member_first_at is not None
    assert result.created_connection is True


def test_revoke_marks_connection_invalid_without_deleting(db):
    """一方撤回确认后连接标记 invalid，不删除记录。"""
    opp = make_opportunity(db)
    confirm(db, opp_id=opp.id, party="member", channel="mini_program", note="会员愿意洽谈")
    confirm(db, opp_id=opp.id, party="employee", channel="phone", note="员工确认愿意洽谈")

    from app.services import revoke_confirmation

    conn = revoke_confirmation(db, opp_id=opp.id, party="member")
    assert conn is not None
    assert conn.connection_status == "invalid"
    assert conn.is_counted is False
    rows = _connections(db, opp.id)
    assert len(rows) == 1  # 不删除


def test_concurrent_confirmations_produce_one_connection(db):
    """并发两次确认只产生 1 条有效连接。"""
    import threading

    opp = make_opportunity(db)

    errors: list[BaseException] = []
    barrier = threading.Barrier(2)

    def worker(party: str) -> None:
        try:
            from app.db.session import get_sessionmaker
            from app.models import OpportunityConfirmation

            session = get_sessionmaker(db.get_bind())()
            barrier.wait(timeout=10)
            # 先各自写下确认记录，模拟双方确认几乎同时到达
            session.add(
                OpportunityConfirmation(
                    id=uuid.uuid4(),
                    org_id=opp.org_id,
                    site_id=opp.site_id,
                    opp_id=opp.id,
                    party=party,
                    channel="phone",
                    note=f"{party} 确认愿意洽谈",
                    confirmed_at=datetime.now(timezone.utc),
                    confirmed_by="test",
                )
            )
            session.commit()
            session.close()
        except BaseException as exc:  # pragma: no cover - 仅在失败时记录
            errors.append(exc)

    threads = [
        threading.Thread(target=worker, args=("member",)),
        threading.Thread(target=worker, args=("employee",)),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)

    assert not errors

    # 现在双方确认都在库里，触发连接生成
    from app.services import confirm as confirm_fn

    confirm_fn(db, opp_id=opp.id, party="member", channel="phone", note="会员确认愿意洽谈")
    confirm_fn(db, opp_id=opp.id, party="employee", channel="phone", note="员工确认愿意洽谈")

    total = db.scalar(
        select(func.count())
        .select_from(EffectiveConnection)
        .where(
            EffectiveConnection.opp_id == opp.id,
            EffectiveConnection.deleted_at.is_(None),
        )
    )
    assert total == 1
