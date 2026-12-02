"""AC3：note 为空返回 422。

覆盖：
- 缺 note 字段 -> 422
- note 为空串 -> 422
- note 只有空白字符 -> 422
- 错误体指明字段 note
- 1 个字 note -> 通过
- note 超过 500 字 -> 422
"""

from __future__ import annotations

import uuid

import pytest

from app.services import NoteRequired, confirm, normalize_note
from tests.factories import make_opportunity


def test_missing_note_returns_422(client):
    opp_id = uuid.uuid4()
    resp = client.post(
        f"/api/opps/{opp_id}/confirm", json={"party": "employee", "channel": "phone"}
    )
    assert resp.status_code == 422
    body = resp.json()
    assert any("note" in str(d.get("loc", "")) for d in body["detail"])


def test_empty_note_returns_422(client):
    resp = client.post(
        f"/api/opps/{uuid.uuid4()}/confirm",
        json={"party": "employee", "channel": "phone", "note": ""},
    )
    assert resp.status_code == 422


def test_blank_note_returns_422(client):
    resp = client.post(
        f"/api/opps/{uuid.uuid4()}/confirm",
        json={"party": "employee", "channel": "phone", "note": "   \t\n  "},
    )
    assert resp.status_code == 422


def test_error_body_points_to_note_field(client):
    resp = client.post(
        f"/api/opps/{uuid.uuid4()}/confirm",
        json={"party": "employee", "channel": "phone", "note": ""},
    )
    assert resp.status_code == 422
    detail = resp.json()["detail"]
    assert any(item.get("loc", [None])[-1] == "note" for item in detail)


def test_single_character_note_is_accepted(client, db):
    opp = make_opportunity(db)
    resp = client.post(
        f"/api/opps/{opp.id}/confirm",
        json={"party": "employee", "channel": "phone", "note": "可"},
    )
    assert resp.status_code == 200
    assert resp.json()["party"] == "employee"


def test_note_over_500_chars_returns_422(client):
    resp = client.post(
        f"/api/opps/{uuid.uuid4()}/confirm",
        json={"party": "employee", "channel": "phone", "note": "沟" * 501},
    )
    assert resp.status_code == 422


def test_note_exactly_500_chars_is_accepted(client, db):
    opp = make_opportunity(db)
    resp = client.post(
        f"/api/opps/{opp.id}/confirm",
        json={"party": "employee", "channel": "phone", "note": "沟" * 500},
    )
    assert resp.status_code == 200


def test_service_layer_rejects_blank_note(db):
    opp = make_opportunity(db)
    with pytest.raises(NoteRequired) as excinfo:
        confirm(db, opp_id=opp.id, party="employee", channel="phone", note="   ")
    assert excinfo.value.status_code == 422
    assert excinfo.value.detail["field"] == "note"


def test_normalize_note_strips_whitespace():
    assert normalize_note("  会员确认愿意洽谈  ") == "会员确认愿意洽谈"


def test_unknown_opportunity_returns_404(client):
    resp = client.post(
        f"/api/opps/{uuid.uuid4()}/confirm",
        json={"party": "employee", "channel": "phone", "note": "员工确认"},
    )
    assert resp.status_code == 404
