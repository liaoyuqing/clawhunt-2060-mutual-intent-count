"""请求 / 响应模型（Pydantic v2）。

note 校验口径：
- 缺 note / note 为空串 / note 只有空白 -> 422
- note 去空白后长度 1..500 -> 通过
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, field_validator

MAX_NOTE_LENGTH = 500


class ConfirmRequest(BaseModel):
    """POST /api/opps/{id}/confirm 请求体。"""

    model_config = ConfigDict(extra="forbid")

    party: str = Field(description="确认方：member（会员方）或 employee（员工方）")
    channel: str = Field(min_length=1, max_length=32, description="确认方式，如 phone / wechat / mini_program")
    note: str = Field(description="确认依据，必填，去空白后不能为空")

    @field_validator("party")
    @classmethod
    def _check_party(cls, value: str) -> str:
        value = value.strip()
        if value not in ("member", "employee"):
            raise ValueError("party 只能是 member 或 employee")
        return value

    @field_validator("note")
    @classmethod
    def _check_note(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("note 为必填项，需要写明确认依据")
        if len(stripped) > MAX_NOTE_LENGTH:
            raise ValueError(f"note 长度不能超过 {MAX_NOTE_LENGTH} 字")
        return stripped

    @field_validator("channel")
    @classmethod
    def _check_channel(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("channel 为必填项")
        return stripped


class ConfirmResponse(BaseModel):
    """确认接口响应。"""

    opp_id: uuid.UUID
    party: str
    confirmed_at: datetime
    both_confirmed: bool
    connection_id: uuid.UUID | None = None
    created_connection: bool
    deduplicated: bool
    is_counted: bool
    event_emitted: bool
    idempotent: bool
    window_days: int | None = None


class ConnectionCountItem(BaseModel):
    connection_id: uuid.UUID
    opp_id: uuid.UUID
    demand_id: uuid.UUID | None
    enterprise_pair: str
    counted_at: datetime | None
    member_first_at: datetime | None
    employee_first_at: datetime | None
    window_days: int


class ConnectionCountResponse(BaseModel):
    """计数接口响应：count + 明细。"""

    count: int
    from_: datetime = Field(serialization_alias="from")
    to: datetime
    site_id: uuid.UUID | None
    items: list[ConnectionCountItem]
    excluded_invalid: int
    excluded_deal: int

    model_config = ConfigDict(populate_by_name=True)
