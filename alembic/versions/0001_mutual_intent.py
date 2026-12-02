"""S3-MATCH-034 初始迁移：双方意愿确认 + 有效连接 + 事件发件箱 + 成交表。

revision: 0001_mutual_intent
Revises:
Create Date: 2026-12-02
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0001_mutual_intent"
down_revision = None
branch_labels = None
depends_on = None


def _uuid_type():
    return sa.String(32).with_variant(postgresql.UUID(as_uuid=True), "postgresql")


def upgrade() -> None:
    op.create_table(
        "opportunity",
        sa.Column("id", _uuid_type(), primary_key=True),
        sa.Column("org_id", _uuid_type(), nullable=False),
        sa.Column("site_id", _uuid_type(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("created_by", sa.String(length=64), nullable=False, server_default="system"),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("title", sa.String(length=200), nullable=False, server_default=""),
        sa.Column("demand_id", _uuid_type(), nullable=True),
        sa.Column("demand_enterprise_id", _uuid_type(), nullable=False),
        sa.Column("candidate_enterprise_id", _uuid_type(), nullable=False),
        sa.Column("source", sa.String(length=32), nullable=False, server_default="demand"),
    )
    op.create_index("ix_opportunity_org_id", "opportunity", ["org_id"])
    op.create_index("ix_opportunity_site_id", "opportunity", ["site_id"])
    op.create_index("ix_opportunity_demand_id", "opportunity", ["demand_id"])
    op.create_index("ix_opportunity_demand_enterprise_id", "opportunity", ["demand_enterprise_id"])
    op.create_index("ix_opportunity_candidate_enterprise_id", "opportunity", ["candidate_enterprise_id"])

    op.create_table(
        "opportunity_confirmation",
        sa.Column("id", _uuid_type(), primary_key=True),
        sa.Column("org_id", _uuid_type(), nullable=False),
        sa.Column("site_id", _uuid_type(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("created_by", sa.String(length=64), nullable=False, server_default="system"),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("opp_id", _uuid_type(), nullable=False),
        sa.Column("party", sa.String(length=16), nullable=False),
        sa.Column("channel", sa.String(length=32), nullable=False),
        sa.Column("note", sa.Text(), nullable=False),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("confirmed_by", sa.String(length=64), nullable=False, server_default="system"),
        sa.ForeignKeyConstraint(["opp_id"], ["opportunity.id"]),
    )
    op.create_index("ix_confirmation_org_id", "opportunity_confirmation", ["org_id"])
    op.create_index("ix_confirmation_site_id", "opportunity_confirmation", ["site_id"])
    op.create_index("ix_confirmation_opp_id", "opportunity_confirmation", ["opp_id"])
    op.create_index(
        "uq_confirmation_active_opp_party",
        "opportunity_confirmation",
        ["opp_id", "party"],
        unique=True,
        postgresql_where=sa.text("deleted_at IS NULL"),
        sqlite_where=sa.text("deleted_at IS NULL"),
    )

    op.create_table(
        "effective_connection",
        sa.Column("id", _uuid_type(), primary_key=True),
        sa.Column("org_id", _uuid_type(), nullable=False),
        sa.Column("site_id", _uuid_type(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("created_by", sa.String(length=64), nullable=False, server_default="system"),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("opp_id", _uuid_type(), nullable=False),
        sa.Column("demand_id", _uuid_type(), nullable=True),
        sa.Column("enterprise_a", _uuid_type(), nullable=False),
        sa.Column("enterprise_b", _uuid_type(), nullable=False),
        sa.Column("enterprise_pair", sa.String(length=80), nullable=False),
        sa.Column("member_first_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("employee_first_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("is_counted", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("counted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("dedupe_of", _uuid_type(), nullable=True),
        sa.Column("window_days", sa.Integer(), nullable=False, server_default="90"),
        sa.Column("connection_status", sa.String(length=16), nullable=False, server_default="valid"),
        sa.ForeignKeyConstraint(["opp_id"], ["opportunity.id"]),
        sa.ForeignKeyConstraint(["dedupe_of"], ["effective_connection.id"]),
    )
    op.create_index("ix_connection_org_id", "effective_connection", ["org_id"])
    op.create_index("ix_connection_site_id", "effective_connection", ["site_id"])
    op.create_index("ix_connection_opp_id", "effective_connection", ["opp_id"])
    op.create_index("ix_connection_demand_id", "effective_connection", ["demand_id"])
    op.create_index("ix_connection_enterprise_a", "effective_connection", ["enterprise_a"])
    op.create_index("ix_connection_enterprise_b", "effective_connection", ["enterprise_b"])
    op.create_index("ix_connection_enterprise_pair", "effective_connection", ["enterprise_pair"])
    op.create_index("ix_connection_counted_at", "effective_connection", ["counted_at"])
    op.create_index("ix_connection_dedupe_of", "effective_connection", ["dedupe_of"])
    op.create_index(
        "uq_connection_active_opp",
        "effective_connection",
        ["opp_id"],
        unique=True,
        postgresql_where=sa.text("deleted_at IS NULL"),
        sqlite_where=sa.text("deleted_at IS NULL"),
    )
    op.create_index(
        "ix_connection_pair_demand",
        "effective_connection",
        ["enterprise_pair", "demand_id"],
    )

    op.create_table(
        "outbox_event",
        sa.Column("id", _uuid_type(), primary_key=True),
        sa.Column("org_id", _uuid_type(), nullable=False),
        sa.Column("site_id", _uuid_type(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("created_by", sa.String(length=64), nullable=False, server_default="system"),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("aggregate_type", sa.String(length=64), nullable=False),
        sa.Column("aggregate_id", _uuid_type(), nullable=False),
        sa.Column(
            "payload",
            sa.JSON().with_variant(postgresql.JSONB(), "postgresql"),
            nullable=False,
        ),
    )
    op.create_index("ix_outbox_org_id", "outbox_event", ["org_id"])
    op.create_index("ix_outbox_site_id", "outbox_event", ["site_id"])
    op.create_index("ix_outbox_event_type", "outbox_event", ["event_type"])
    op.create_index("ix_outbox_aggregate_id", "outbox_event", ["aggregate_id"])

    op.create_table(
        "opportunity_deal",
        sa.Column("id", _uuid_type(), primary_key=True),
        sa.Column("org_id", _uuid_type(), nullable=False),
        sa.Column("site_id", _uuid_type(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("created_by", sa.String(length=64), nullable=False, server_default="system"),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("opp_id", _uuid_type(), nullable=False),
        sa.Column("enterprise_pair", sa.String(length=80), nullable=False),
        sa.Column("amount_cents", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("dealt_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["opp_id"], ["opportunity.id"]),
    )
    op.create_index("ix_deal_org_id", "opportunity_deal", ["org_id"])
    op.create_index("ix_deal_site_id", "opportunity_deal", ["site_id"])
    op.create_index("ix_deal_opp_id", "opportunity_deal", ["opp_id"])
    op.create_index("ix_deal_enterprise_pair", "opportunity_deal", ["enterprise_pair"])


def downgrade() -> None:
    op.drop_table("opportunity_deal")
    op.drop_table("outbox_event")
    op.drop_table("effective_connection")
    op.drop_table("opportunity_confirmation")
    op.drop_table("opportunity")
