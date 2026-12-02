"""测试用的虚构数据工厂。

所有企业/需求/站点都是虚构的 UUID，不含任何真实企业名或个人信息。
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.models import Opportunity, OpportunityDeal


def make_opportunity(
    db: Session,
    *,
    org_id: uuid.UUID | None = None,
    site_id: uuid.UUID | None = None,
    demand_id: uuid.UUID | None = None,
    demand_enterprise_id: uuid.UUID | None = None,
    candidate_enterprise_id: uuid.UUID | None = None,
    source: str = "demand",
    title: str = "虚构需求条目",
) -> Opportunity:
    opp = Opportunity(
        id=uuid.uuid4(),
        org_id=org_id or uuid.uuid4(),
        site_id=site_id,
        title=title,
        demand_id=demand_id,
        demand_enterprise_id=demand_enterprise_id or uuid.uuid4(),
        candidate_enterprise_id=candidate_enterprise_id or uuid.uuid4(),
        source=source,
        created_by="test",
    )
    db.add(opp)
    db.commit()
    db.refresh(opp)
    return opp


def make_deal(
    db: Session,
    *,
    opp_id: uuid.UUID,
    enterprise_pair: str,
    amount_cents: int = 120000,
    dealt_at: datetime | None = None,
    site_id: uuid.UUID | None = None,
) -> OpportunityDeal:
    deal = OpportunityDeal(
        id=uuid.uuid4(),
        org_id=uuid.uuid4(),
        site_id=site_id,
        opp_id=opp_id,
        enterprise_pair=enterprise_pair,
        amount_cents=amount_cents,
        dealt_at=dealt_at or datetime.now(timezone.utc),
        created_by="test",
    )
    db.add(deal)
    db.commit()
    db.refresh(deal)
    return deal
