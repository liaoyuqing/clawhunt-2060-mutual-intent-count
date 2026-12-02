"""配置：只从环境变量读取，密钥不落盘。

统一技术约定：配置与密钥只从环境变量读取。本模块不内置任何默认口令，
数据库连接串缺失时直接报错，由调用方显式传入测试库连接串。
"""

from __future__ import annotations

import os

from dataclasses import dataclass


def _env(name: str) -> str | None:
    value = os.environ.get(name)
    if value is None:
        return None
    value = value.strip()
    return value or None


@dataclass(frozen=True)
class Settings:
    """运行期配置。数据库 URL 由环境变量 APP_DATABASE_URL 提供。"""

    database_url: str
    demand_dedupe_window_days: int = 90
    referral_dedupe_window_days: int = 30
    max_note_length: int = 500

    @classmethod
    def from_env(cls) -> "Settings":
        url = _env("APP_DATABASE_URL")
        if not url:
            raise RuntimeError(
                "missing env APP_DATABASE_URL, e.g. postgresql+psycopg://<user>:<password>@<host>:<port>/<db>"
            )
        return cls(
            database_url=url,
            demand_dedupe_window_days=int(_env("APP_DEMAND_DEDUPE_WINDOW_DAYS") or 90),
            referral_dedupe_window_days=int(_env("APP_REFERRAL_DEDUPE_WINDOW_DAYS") or 30),
            max_note_length=int(_env("APP_MAX_NOTE_LENGTH") or 500),
        )


@dataclass(frozen=True)
class WindowPolicy:
    """去重窗口口径。

    - 需求类连接（demand_id 非空）：90 天窗口
    - 人工引荐（无需求条目）：30 天窗口，按企业对去重
    """

    demand_days: int = 90
    referral_days: int = 30

    def days_for(self, demand_id: str | None) -> int:
        return self.demand_days if demand_id else self.referral_days

    def window_days_label(self, demand_id: str | None) -> str:
        return "demand-90d" if demand_id else "referral-30d"
