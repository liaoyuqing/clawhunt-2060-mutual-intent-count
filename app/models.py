"""SQLAlchemy 2 数据模型。

统一技术约定：业务表统一含 id(UUID)、org_id、site_id、created_at、created_by、
updated_at、deleted_at（软删除）；金额一律以「分」存整数。

本单四张表：
- opportunity              商机（一条需求 + 一个候选方），人工引荐时 demand_id 为空
- opportunity_confirmation 双方意愿确认记录（party=member/employee）
- effective_connection     有效连接（北极星口径计数表）
- outbox_event             事件发件箱（opportunity.connected）
- opportunity_deal         成交记录（单独计数，不写入 effective_connection）
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
from sqlalchemy.types import JSON, TypeDecorator


class GUID(TypeDecorator):
    """跨库 UUID：PostgreSQL 用原生 UUID，SQLite 用 CHAR(32)。"""

    impl = String(32)
    cache_ok = True

    def load_dialect_impl(self, dialect):
        if dialect.name == "postgresql":
            from sqlalchemy.dialects.postgresql import UUID as PG_UUID

            return dialect.type_descriptor(PG_UUID(as_uuid=True))
        return dialect.type_descriptor(String(32))

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if not isinstance(value, uuid.UUID):
            value = uuid.UUID(str(value))
        if dialect.name == "postgresql":
            return value
        return value.hex

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        if isinstance(value, uuid.UUID):
            return value
        return uuid.UUID(str(value))


def _uuid_pk():
    return mapped_column(GUID(), primary_key=True, default=uuid.uuid4)


def _now_col():
    return mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class Base(DeclarativeBase):
    """所有业务表的公共列基类。"""

    __abstract__ = True

    id: Mapped[uuid.UUID] = _uuid_pk()
    org_id: Mapped[uuid.UUID] = mapped_column(GUID(), nullable=False, index=True)
    site_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), nullable=True, index=True
    )
    created_at: Mapped[datetime] = _now_col()
    created_by: Mapped[str] = mapped_column(String(64), nullable=False, default="system")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )
    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, default=None
    )


class Opportunity(Base):
    """商机：一条需求（demand_id）+ 一个候选方企业。"""

    __tablename__ = "opportunity"

    title: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    demand_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), nullable=True, index=True
    )
    demand_enterprise_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), nullable=False, index=True
    )
    candidate_enterprise_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), nullable=False, index=True
    )
    source: Mapped[str] = mapped_column(String(32), nullable=False, default="demand")
    """source: demand=需求条目撮合；referral=人工引荐（无需求条目）。"""

    @property
    def is_referral(self) -> bool:
        return self.demand_id is None


class OpportunityConfirmation(Base):
    """双方意愿确认记录。party=member 表示会员方，party=employee 表示平台员工方。"""

    __tablename__ = "opportunity_confirmation"

    opp_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("opportunity.id"), nullable=False, index=True
    )
    party: Mapped[str] = mapped_column(String(16), nullable=False)
    channel: Mapped[str] = mapped_column(String(32), nullable=False)
    note: Mapped[str] = mapped_column(Text(), nullable=False)
    confirmed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    confirmed_by: Mapped[str] = mapped_column(String(64), nullable=False, default="system")

    __table_args__ = (
        Index(
            "uq_confirmation_active_opp_party",
            "opp_id",
            "party",
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
            sqlite_where=text("deleted_at IS NULL"),
        ),
    )


class EffectiveConnection(Base):
    """有效连接（北极星口径计数表）。

    - 一条商机最多一条有效连接（opp_id 唯一，软删除后重建）
    - 双方确认时间分别记 member_first_at / employee_first_at
    - 90 天窗口内同一企业对同一需求重复连接：is_counted=false，dedupe_of 指向首条
    - 窗口起点是首条连接的 counted_at（日历日口径）
    """

    __tablename__ = "effective_connection"

    opp_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("opportunity.id"), nullable=False, index=True
    )
    demand_id: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), nullable=True, index=True
    )
    enterprise_a: Mapped[uuid.UUID] = mapped_column(GUID(), nullable=False, index=True)
    enterprise_b: Mapped[uuid.UUID] = mapped_column(GUID(), nullable=False, index=True)
    enterprise_pair: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    """规范化企业对键：两个企业 id 排序后用 | 连接，与需求无关的唯一企业对标识。"""

    member_first_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    employee_first_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    is_counted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    counted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )
    dedupe_of: Mapped[uuid.UUID | None] = mapped_column(
        GUID(), ForeignKey("effective_connection.id"), nullable=True, index=True
    )
    window_days: Mapped[int] = mapped_column(Integer, nullable=False, default=90)
    connection_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="valid"
    )
    """connection_status: valid=有效；invalid=一方撤回确认后作废（不删除记录）。"""

    __table_args__ = (
        Index(
            "uq_connection_active_opp",
            "opp_id",
            unique=True,
            postgresql_where=text("deleted_at IS NULL"),
            sqlite_where=text("deleted_at IS NULL"),
        ),
        Index("ix_connection_pair_demand", "enterprise_pair", "demand_id"),
    )


class OutboxEvent(Base):
    """事件发件箱：双方都确认时写一条 opportunity.connected。"""

    __tablename__ = "outbox_event"

    event_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    aggregate_type: Mapped[str] = mapped_column(String(64), nullable=False)
    aggregate_id: Mapped[uuid.UUID] = mapped_column(GUID(), nullable=False, index=True)
    payload: Mapped[dict] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"), nullable=False, default=dict
    )

    @property
    def event_name(self) -> str:
        return self.event_type


class OpportunityDeal(Base):
    """成交记录：单独计数，不写入 effective_connection。"""

    __tablename__ = "opportunity_deal"

    opp_id: Mapped[uuid.UUID] = mapped_column(
        GUID(), ForeignKey("opportunity.id"), nullable=False, index=True
    )
    enterprise_pair: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    amount_cents: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    dealt_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )


__all__ = [
    "Base",
    "Opportunity",
    "OpportunityConfirmation",
    "EffectiveConnection",
    "OutboxEvent",
    "OpportunityDeal",
    "GUID",
]
