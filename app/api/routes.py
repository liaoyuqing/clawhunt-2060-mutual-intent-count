"""API 路由：确认接口与计数接口。"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.schemas import (
    ConfirmRequest,
    ConfirmResponse,
    ConnectionCountItem,
    ConnectionCountResponse,
)
from app.services import (
    ServiceError,
    confirm,
    count_connections,
)

router = APIRouter()


def get_db() -> Session:  # pragma: no cover - 由 app 工厂注入真实 session
    raise RuntimeError("get_db 未注入")


def _parse_instant(value: str | None) -> datetime | None:
    """解析时间参数，失败抛 422。"""
    if value is None or value == "":
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise HTTPException(
            status_code=422, detail=f"时间格式无法解析: {value}"
        ) from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


@router.post("/api/opps/{opp_id}/confirm", response_model=ConfirmResponse)
def confirm_opportunity(
    opp_id: uuid.UUID,
    payload: ConfirmRequest,
    db: Session = Depends(get_db),
) -> ConfirmResponse:
    """员工与一方确认愿意洽谈：记录确认时间与方式，note 必填确认依据。

    双方都确认时生成且只生成一条有效连接，并发出 opportunity.connected。
    """
    try:
        result = confirm(
            db,
            opp_id=opp_id,
            party=payload.party,
            channel=payload.channel,
            note=payload.note,
        )
    except ServiceError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={"code": exc.code, "message": exc.message, "detail": exc.detail},
        ) from exc

    return ConfirmResponse(
        opp_id=result.opp_id,
        party=result.party,
        confirmed_at=result.confirmed_at,
        both_confirmed=result.connection is not None,
        connection_id=result.connection_id,
        created_connection=result.created_connection,
        deduplicated=result.deduplicated,
        is_counted=result.is_counted,
        event_emitted=result.event_emitted,
        idempotent=result.idempotent,
        window_days=result.connection.window_days if result.connection else None,
    )


@router.get(
    "/api/match/connections/count", response_model=ConnectionCountResponse
)
def count_effective_connections(
    from_: str | None = Query(
        default=None,
        alias="from",
        description="起始时间（含），ISO-8601",
    ),
    to: str | None = Query(
        default=None, description="结束时间（含），ISO-8601"
    ),
    site_id: str | None = Query(default=None, description="站点过滤，UUID"),
    db: Session = Depends(get_db),
) -> ConnectionCountResponse:
    """驾驶舱读取有效连接计数：按 from/to/site_id 聚合 is_counted=true 的连接。

    空区间返回 0（不是 404）；非法 site_id 返回 422。
    """
    start = _parse_instant(from_) or datetime(1970, 1, 1, tzinfo=timezone.utc)
    end = _parse_instant(to) or datetime.now(timezone.utc)
    if end < start:
        raise HTTPException(
            status_code=422, detail={"code": "invalid_date_range", "message": "to 必须不早于 from"}
        )

    parsed_site: uuid.UUID | None = None
    if site_id is not None and site_id.strip():
        try:
            parsed_site = uuid.UUID(site_id.strip())
        except ValueError as exc:
            raise HTTPException(
                status_code=422,
                detail={"code": "invalid_site_id", "message": "site_id 必须是 UUID"},
            ) from exc

    try:
        result = count_connections(
            db, from_=start, to=end, site_id=parsed_site
        )
    except ServiceError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail={"code": exc.code, "message": exc.message},
        ) from exc

    return ConnectionCountResponse(
        count=result.count,
        from_=result.from_,
        to=result.to,
        site_id=result.site_id,
        items=[
            ConnectionCountItem(
                connection_id=uuid.UUID(item["connection_id"]),
                opp_id=uuid.UUID(item["opp_id"]),
                demand_id=uuid.UUID(item["demand_id"]) if item["demand_id"] else None,
                enterprise_pair=item["enterprise_pair"],
                counted_at=item["counted_at"],
                member_first_at=item["member_first_at"],
                employee_first_at=item["employee_first_at"],
                window_days=item["window_days"],
            )
            for item in result.items
        ],
        excluded_invalid=result.excluded_invalid,
        excluded_deal=result.excluded_deal,
    )
