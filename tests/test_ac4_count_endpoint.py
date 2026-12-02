"""AC4：计数接口在虚构数据上的结果与手工计算一致。"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from app.services import confirm, count_connections
from tests.factories import make_deal, make_opportunity

BASE = datetime(2026, 3, 1, 0, 0, tzinfo=timezone.utc)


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
        note=f"员工确认愿意洽谈{note_suffix}",
        confirmed_at=at,
    )


def test_count_matches_manual_calculation(db):
    """7 条候选连接里 5 条计入，站点过滤后 3 条，窗口外 2 条被排除。"""
    site_a = uuid.uuid4()
    site_b = uuid.uuid4()

    for i in range(3):
        opp = make_opportunity(
            db,
            site_id=site_a,
            demand_id=uuid.uuid4(),
            demand_enterprise_id=uuid.uuid4(),
            candidate_enterprise_id=uuid.uuid4(),
        )
        _confirm_both(db, opp, BASE + timedelta(days=i))

    for i in range(2):
        opp = make_opportunity(
            db,
            site_id=site_b,
            demand_id=uuid.uuid4(),
            demand_enterprise_id=uuid.uuid4(),
            candidate_enterprise_id=uuid.uuid4(),
        )
        _confirm_both(db, opp, BASE + timedelta(days=10 + i))

    for i in range(2):
        opp = make_opportunity(
            db,
            site_id=site_a,
            demand_id=uuid.uuid4(),
            demand_enterprise_id=uuid.uuid4(),
            candidate_enterprise_id=uuid.uuid4(),
        )
        _confirm_both(db, opp, BASE - timedelta(days=30 + i))

    window_from = BASE - timedelta(days=1)
    window_to = BASE + timedelta(days=100)

    result = count_connections(db, from_=window_from, to=window_to)
    assert result.count == 5

    site_result = count_connections(
        db, from_=window_from, to=window_to, site_id=site_a
    )
    assert site_result.count == 3

    assert len(result.items) == 5
    assert all(item["counted_at"] for item in result.items)


def test_deal_records_are_not_counted(db):
    """成交记录不计入本表。"""
    site = uuid.uuid4()
    opp = make_opportunity(
        db,
        site_id=site,
        demand_id=uuid.uuid4(),
        demand_enterprise_id=uuid.uuid4(),
        candidate_enterprise_id=uuid.uuid4(),
    )
    _confirm_both(db, opp, BASE)
    make_deal(
        db,
        opp_id=opp.id,
        enterprise_pair="pair-x",
        dealt_at=BASE,
        site_id=site,
    )

    result = count_connections(
        db, from_=BASE - timedelta(days=1), to=BASE + timedelta(days=1)
    )
    assert result.count == 1
    assert result.excluded_deal == 1


def test_count_endpoint_returns_count_and_items(client, db):
    """接口返回含 count 与明细。"""
    site = uuid.uuid4()
    opp = make_opportunity(
        db,
        site_id=site,
        demand_id=uuid.uuid4(),
        demand_enterprise_id=uuid.uuid4(),
        candidate_enterprise_id=uuid.uuid4(),
    )
    _confirm_both(db, opp, BASE)

    resp = client.get(
        "/api/match/connections/count",
        params={
            "from": (BASE - timedelta(days=1)).isoformat(),
            "to": (BASE + timedelta(days=1)).isoformat(),
            "site_id": str(site),
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["count"] == 1
    assert len(body["items"]) == 1
    assert body["items"][0]["demand_id"] is not None
    assert body["items"][0]["member_first_at"] is not None
    assert body["items"][0]["employee_first_at"] is not None


def test_empty_range_returns_zero_not_404(client):
    """空区间返回 0。"""
    resp = client.get(
        "/api/match/connections/count",
        params={
            "from": (BASE - timedelta(days=365)).isoformat(),
            "to": (BASE - timedelta(days=300)).isoformat(),
        },
    )
    assert resp.status_code == 200
    assert resp.json()["count"] == 0


def test_invalid_site_id_returns_422(client):
    """site_id 非法返回 422。"""
    resp = client.get(
        "/api/match/connections/count",
        params={"from": BASE.isoformat(), "to": BASE.isoformat(), "site_id": "not-a-uuid"},
    )
    assert resp.status_code == 422


def test_invalid_time_range_returns_422(client):
    """to 早于 from 返回 422。"""
    resp = client.get(
        "/api/match/connections/count",
        params={"from": BASE.isoformat(), "to": (BASE - timedelta(days=1)).isoformat()},
    )
    assert resp.status_code == 422


def test_manual_table_matches_api_result(db):
    """手算表与接口结果差 0：逐条列出应计入的连接，再与服务结果比对。"""
    site = uuid.uuid4()
    expected = []
    for i in range(4):
        opp = make_opportunity(
            db,
            site_id=site,
            demand_id=uuid.uuid4(),
            demand_enterprise_id=uuid.uuid4(),
            candidate_enterprise_id=uuid.uuid4(),
        )
        at = BASE + timedelta(days=i)
        _confirm_both(db, opp, at)
        expected.append((str(opp.id), at))

    window_from = BASE - timedelta(days=1)
    window_to = BASE + timedelta(days=10)

    manual = [
        (opp_id, at)
        for opp_id, at in expected
        if window_from <= at <= window_to
    ]

    result = count_connections(
        db, from_=window_from, to=window_to, site_id=site
    )

    def _parse(value):
        text = value.replace("Z", "+00:00")
        dt = datetime.fromisoformat(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)

    api_pairs = sorted(
        (item["opp_id"], _parse(item["counted_at"])) for item in result.items
    )
    manual_pairs = sorted((opp_id, at.astimezone(timezone.utc)) for opp_id, at in manual)
    assert result.count == len(manual) == 4
    assert api_pairs == manual_pairs
