"""服务层：confirm / confirm_by_member / 连接计数。

北极星口径（本单核心）
====================
一条有效连接 = 一条需求 + 一个候选方，且双方（会员方 member 与员工方 employee）
都在系统里确认愿意洽谈。

计数规则：
1. 双方都确认时生成且只生成一条有效连接（opp_id 唯一约束 + 事务内 upsert）。
2. 同一企业对就同一条需求 90 天内只计一次：窗口内重复的连接记录
   is_counted=false 且 dedupe_of 指向首条连接（留痕，不丢弃）。
   - 人工引荐（无需求条目）按企业对 + 30 天窗口去重。
3. 窗口起点是首条连接的 counted_at（不是确认时间）。
4. 窗口按日历日算：第 89 天、第 90 天仍不计数，第 91 天才允许 +1。
   （按时间戳秒差会在跨时区/夏令时下错界，故用日历日差。）
5. 成交单独计数，不写入 effective_connection，也不计入本表。
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import WindowPolicy
from app.models import (
    EffectiveConnection,
    Opportunity,
    OpportunityConfirmation,
    OpportunityDeal,
    OutboxEvent,
)

CONNECTED_EVENT = "opportunity.connected"

PARTY_MEMBER = "member"
PARTY_EMPLOYEE = "employee"
VALID_PARTIES = (PARTY_MEMBER, PARTY_EMPLOYEE)


class ServiceError(Exception):
    """业务异常基类。"""

    status_code = 400
    code = "service_error"

    def __init__(self, message: str, *, detail: object | None = None):
        super().__init__(message)
        self.message = message
        self.detail = detail


class OpportunityNotFound(ServiceError):
    status_code = 404
    code = "opportunity_not_found"


class NoteRequired(ServiceError):
    """note 为空 / 空白 -> 422。"""

    status_code = 422
    code = "note_required"


class InvalidParty(ServiceError):
    status_code = 422
    code = "invalid_party"


class InvalidDateRange(ServiceError):
    status_code = 422
    code = "invalid_date_range"


def normalize_note(note: str | None) -> str:
    """note 落库前 strip；为空则 422。"""
    if note is None:
        raise NoteRequired("note 为必填项，需要写明确认依据", detail={"field": "note"})
    stripped = note.strip()
    if not stripped:
        raise NoteRequired("note 为必填项，需要写明确认依据", detail={"field": "note"})
    return stripped


def enterprise_pair_key(a: uuid.UUID | str, b: uuid.UUID | str) -> str:
    """规范化企业对键：与顺序无关。"""
    sa, sb = sorted([str(a), str(b)])
    return sa + "|" + sb


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def calendar_days_between(later: datetime, earlier: datetime) -> int:
    """日历日差：later 与 earlier 各自按业务时区（Asia/Shanghai）折算日期后相减。

    按日历日而不是 90*86400 秒，避免跨时区与夏令时错界。
    """
    from zoneinfo import ZoneInfo

    tz = ZoneInfo("Asia/Shanghai")
    d_later = _as_utc(later).astimezone(tz).date()
    d_earlier = _as_utc(earlier).astimezone(tz).date()
    return (d_later - d_earlier).days


@dataclass(frozen=True)
class ConfirmResult:
    """确认结果。"""

    opp_id: uuid.UUID
    party: str
    confirmed_at: datetime
    connection: EffectiveConnection | None
    created_connection: bool
    deduplicated: bool
    is_counted: bool
    event_emitted: bool
    idempotent: bool

    @property
    def connection_id(self) -> uuid.UUID | None:
        return self.connection.id if self.connection else None


def confirm(
    db: Session,
    *,
    opp_id: uuid.UUID,
    party: str,
    channel: str,
    note: str,
    confirmed_by: str = "system",
    confirmed_at: datetime | None = None,
    policy: WindowPolicy | None = None,
    emit_event: bool = True,
) -> ConfirmResult:
    """员工与一方确认愿意洽谈后记录确认时间与方式。

    - note 必填确认依据（空/空白 -> 422）
    - 双方都确认时生成且只生成一条有效连接，并发出 opportunity.connected
    - 同一企业对 + 同一需求 90 天内重复连接不计数（is_counted=false, dedupe_of 指向首条）
    """
    policy = policy or WindowPolicy()
    if party not in VALID_PARTIES:
        raise InvalidParty(
            "party 只能是 member 或 employee", detail={"party": party}
        )

    stripped_note = normalize_note(note)

    opp = db.get(Opportunity, opp_id)
    if opp is None or opp.deleted_at is not None:
        raise OpportunityNotFound(f"商机 {opp_id} 不存在")

    now = _as_utc(confirmed_at or datetime.now(timezone.utc))

    # 1) 写确认记录（同一 party 二次确认幂等：更新原记录，不新增）
    confirmation = db.scalar(
        select(OpportunityConfirmation).where(
            OpportunityConfirmation.opp_id == opp_id,
            OpportunityConfirmation.party == party,
            OpportunityConfirmation.deleted_at.is_(None),
        )
    )
    idempotent = confirmation is not None
    if confirmation is None:
        confirmation = OpportunityConfirmation(
            id=uuid.uuid4(),
            org_id=opp.org_id,
            site_id=opp.site_id,
            opp_id=opp_id,
            party=party,
            channel=channel,
            note=stripped_note,
            confirmed_at=now,
            confirmed_by=confirmed_by,
        )
        db.add(confirmation)
    else:
        confirmation.channel = channel
        confirmation.note = stripped_note
        confirmation.confirmed_at = now
        confirmation.confirmed_by = confirmed_by

    db.flush()

    # 2) 双方是否都已确认
    parties = {
        row.party: row
        for row in db.scalars(
            select(OpportunityConfirmation).where(
                OpportunityConfirmation.opp_id == opp_id,
                OpportunityConfirmation.deleted_at.is_(None),
            )
        )
    }
    both_confirmed = PARTY_MEMBER in parties and PARTY_EMPLOYEE in parties

    if not both_confirmed:
        db.commit()
        return ConfirmResult(
            opp_id=opp_id,
            party=party,
            confirmed_at=now,
            connection=None,
            created_connection=False,
            deduplicated=False,
            is_counted=False,
            event_emitted=False,
            idempotent=idempotent,
        )

    member_at = parties[PARTY_MEMBER].confirmed_at
    employee_at = parties[PARTY_EMPLOYEE].confirmed_at

    # 3) 生成有效连接（opp_id 唯一：并发下靠唯一约束 + 事务重试保证只有一条）
    connection = db.scalar(
        select(EffectiveConnection).where(
            EffectiveConnection.opp_id == opp_id,
            EffectiveConnection.deleted_at.is_(None),
        )
    )
    created_connection = False
    if connection is None:
        pair = enterprise_pair_key(opp.demand_enterprise_id, opp.candidate_enterprise_id)
        connection = EffectiveConnection(
            id=uuid.uuid4(),
            org_id=opp.org_id,
            site_id=opp.site_id,
            opp_id=opp_id,
            demand_id=opp.demand_id,
            enterprise_a=opp.demand_enterprise_id,
            enterprise_b=opp.candidate_enterprise_id,
            enterprise_pair=pair,
            member_first_at=_as_utc(member_at),
            employee_first_at=_as_utc(employee_at),
            is_counted=False,
            counted_at=None,
            dedupe_of=None,
            window_days=policy.days_for(opp.demand_id),
            connection_status="valid",
        )
        try:
            # savepoint：并发唯一冲突只回滚这一段，不影响本次确认记录
            with db.begin_nested():
                db.add(connection)
                db.flush()
            created_connection = True
        except IntegrityError:
            # 并发：另一事务已插入同 opp 的连接，重查已存在的连接
            connection = db.scalar(
                select(EffectiveConnection).where(
                    EffectiveConnection.opp_id == opp_id,
                    EffectiveConnection.deleted_at.is_(None),
                )
            )
            if connection is None:
                raise
            db.commit()
            return ConfirmResult(
                opp_id=opp_id,
                party=party,
                confirmed_at=now,
                connection=connection,
                created_connection=False,
                deduplicated=not connection.is_counted,
                is_counted=bool(connection.is_counted),
                event_emitted=False,
                idempotent=True,
            )

    # 4) 去重窗口判定：窗口起点是首条连接的 counted_at
    window_days = policy.days_for(opp.demand_id)
    connection.window_days = window_days
    connection.member_first_at = _as_utc(member_at)
    connection.employee_first_at = _as_utc(employee_at)

    deduplicated = False
    if not connection.is_counted:
        prior = _find_prior_counted_connection(
            db,
            pair=connection.enterprise_pair,
            demand_id=opp.demand_id,
            exclude_id=connection.id,
        )
        if prior is None:
            connection.is_counted = True
            connection.counted_at = now
            connection.dedupe_of = None
        else:
            elapsed = calendar_days_between(now, prior.counted_at)
            # 窗口是闭区间：第 window_days 天仍属窗口内（不计数），第 window_days+1 天才重新计数。
            if elapsed <= window_days:
                # 窗口内重复：不计数，指向首条
                connection.is_counted = False
                connection.counted_at = None
                connection.dedupe_of = prior.id
                deduplicated = True
            else:
                # 超出窗口：本次重新计数
                connection.is_counted = True
                connection.counted_at = now
                connection.dedupe_of = None

    # 5) 事件：双方都确认时发出 opportunity.connected（幂等：同一 opp 只发一条）
    event_emitted = False
    if emit_event:
        already = db.scalar(
            select(OutboxEvent).where(
                OutboxEvent.event_type == CONNECTED_EVENT,
                OutboxEvent.aggregate_id == opp_id,
                OutboxEvent.deleted_at.is_(None),
            )
        )
        if already is None:
            db.add(
                OutboxEvent(
                    id=uuid.uuid4(),
                    org_id=opp.org_id,
                    site_id=opp.site_id,
                    event_type=CONNECTED_EVENT,
                    aggregate_type="opportunity",
                    aggregate_id=opp_id,
                    payload={
                        "opp_id": str(opp_id),
                        "demand_id": str(opp.demand_id) if opp.demand_id else None,
                        "enterprise_pair": connection.enterprise_pair,
                        "connection_id": str(connection.id),
                        "member_first_at": connection.member_first_at.isoformat()
                        if connection.member_first_at
                        else None,
                        "employee_first_at": connection.employee_first_at.isoformat()
                        if connection.employee_first_at
                        else None,
                        "is_counted": bool(connection.is_counted),
                        "dedupe_of": str(connection.dedupe_of) if connection.dedupe_of else None,
                        "window_days": window_days,
                    },
                )
            )
            event_emitted = True

    db.commit()
    db.refresh(connection)
    return ConfirmResult(
        opp_id=opp_id,
        party=party,
        confirmed_at=now,
        connection=connection,
        created_connection=created_connection,
        deduplicated=deduplicated,
        is_counted=bool(connection.is_counted),
        event_emitted=event_emitted,
        idempotent=idempotent,
    )


def _find_prior_counted_connection(
    db: Session,
    *,
    pair: str,
    demand_id: uuid.UUID | None,
    exclude_id: uuid.UUID,
) -> EffectiveConnection | None:
    """找出窗口判定基准：同一企业对 + 同一需求（或人工引荐的同一企业对）最近一条已计数连接。

    人工引荐（demand_id 为空）按企业对去重（30 天窗口），因此 demand_id 用 IS NULL 匹配。
    """
    stmt = select(EffectiveConnection).where(
        EffectiveConnection.enterprise_pair == pair,
        EffectiveConnection.is_counted.is_(True),
        EffectiveConnection.deleted_at.is_(None),
        EffectiveConnection.id != exclude_id,
    )
    if demand_id is None:
        stmt = stmt.where(EffectiveConnection.demand_id.is_(None))
    else:
        stmt = stmt.where(EffectiveConnection.demand_id == demand_id)
    stmt = stmt.order_by(
        EffectiveConnection.counted_at.desc(), EffectiveConnection.id.desc()
    )
    return db.scalars(stmt.limit(1)).first()


def confirm_by_member(
    db: Session,
    *,
    opp_id: uuid.UUID,
    note: str,
    channel: str = "mini_program",
    member_id: uuid.UUID | str | None = None,
    confirmed_at: datetime | None = None,
    policy: WindowPolicy | None = None,
    emit_event: bool = True,
) -> ConfirmResult:
    """会员在小程序点「愿意洽谈」时由 S3-MINI 调用的服务函数。

    与员工确认走同一条写入路径，只是 party 固定为 member。
    """
    return confirm(
        db,
        opp_id=opp_id,
        party=PARTY_MEMBER,
        channel=channel,
        note=note,
        confirmed_by=str(member_id) if member_id else "member",
        confirmed_at=confirmed_at,
        policy=policy,
        emit_event=emit_event,
    )


def revoke_confirmation(
    db: Session, *, opp_id: uuid.UUID, party: str
) -> EffectiveConnection | None:
    """一方撤回确认：连接标记 invalid（不删除记录），计数不再命中。"""
    if party not in VALID_PARTIES:
        raise InvalidParty("party 只能是 member 或 employee")
    confirmation = db.scalar(
        select(OpportunityConfirmation).where(
            OpportunityConfirmation.opp_id == opp_id,
            OpportunityConfirmation.party == party,
            OpportunityConfirmation.deleted_at.is_(None),
        )
    )
    if confirmation is not None:
        confirmation.deleted_at = datetime.now(timezone.utc)
    connection = db.scalar(
        select(EffectiveConnection).where(
            EffectiveConnection.opp_id == opp_id,
            EffectiveConnection.deleted_at.is_(None),
        )
    )
    if connection is not None:
        connection.connection_status = "invalid"
        connection.is_counted = False
        connection.counted_at = None
    db.commit()
    return connection


@dataclass(frozen=True)
class ConnectionCount:
    """计数接口返回值。"""

    count: int
    from_: datetime
    to: datetime
    site_id: uuid.UUID | None
    items: list[dict]
    excluded_invalid: int
    excluded_deal: int

    def as_dict(self) -> dict:
        return {
            "count": self.count,
            "from": self.from_.isoformat(),
            "to": self.to.isoformat(),
            "site_id": str(self.site_id) if self.site_id else None,
            "items": self.items,
            "excluded_invalid": self.excluded_invalid,
            "excluded_deal": self.excluded_deal,
        }


def count_connections(
    db: Session,
    *,
    from_: datetime,
    to: datetime,
    site_id: uuid.UUID | str | None = None,
    org_id: uuid.UUID | str | None = None,
) -> ConnectionCount:
    """驾驶舱计数：按 from/to/site_id 聚合 is_counted=true 的有效连接。

    - 时间窗口口径：counted_at 落在 [from, to] 内
    - 成交记录单独计数，不在本表（统计成交表命中数作为说明）
    """
    if to < from_:
        raise InvalidDateRange("to 必须不早于 from")

    base = select(EffectiveConnection).where(
        EffectiveConnection.is_counted.is_(True),
        EffectiveConnection.connection_status == "valid",
        EffectiveConnection.deleted_at.is_(None),
        EffectiveConnection.counted_at >= from_,
        EffectiveConnection.counted_at <= to,
    )
    if site_id is not None:
        base = base.where(EffectiveConnection.site_id == site_id)
    if org_id is not None:
        base = base.where(EffectiveConnection.org_id == org_id)

    rows = list(db.scalars(base.order_by(EffectiveConnection.counted_at.asc())))
    items = [
        {
            "connection_id": str(row.id),
            "opp_id": str(row.opp_id),
            "demand_id": str(row.demand_id) if row.demand_id else None,
            "enterprise_pair": row.enterprise_pair,
            "counted_at": row.counted_at.isoformat() if row.counted_at else None,
            "member_first_at": row.member_first_at.isoformat()
            if row.member_first_at
            else None,
            "employee_first_at": row.employee_first_at.isoformat()
            if row.employee_first_at
            else None,
            "window_days": row.window_days,
        }
        for row in rows
    ]

    excluded_invalid = db.scalar(
        select(func.count())
        .select_from(EffectiveConnection)
        .where(
            EffectiveConnection.connection_status == "invalid",
            EffectiveConnection.deleted_at.is_(None),
            EffectiveConnection.created_at >= from_,
            EffectiveConnection.created_at <= to,
        )
    )
    excluded_deal = db.scalar(
        select(func.count())
        .select_from(OpportunityDeal)
        .where(
            OpportunityDeal.deleted_at.is_(None),
            OpportunityDeal.dealt_at >= from_,
            OpportunityDeal.dealt_at <= to,
        )
    )

    return ConnectionCount(
        count=len(rows),
        from_=from_,
        to=to,
        site_id=uuid.UUID(str(site_id)) if site_id else None,
        items=items,
        excluded_invalid=int(excluded_invalid or 0),
        excluded_deal=int(excluded_deal or 0),
    )
