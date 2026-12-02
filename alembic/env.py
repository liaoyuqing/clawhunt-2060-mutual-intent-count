"""Alembic 环境：连接串只从环境变量 APP_DATABASE_URL 读取。"""

from __future__ import annotations

import os
from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine, pool

from app.models import Base

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

DATABASE_URL = os.environ.get("APP_DATABASE_URL", "").strip()
if not DATABASE_URL:
    raise RuntimeError(
        "missing env APP_DATABASE_URL, e.g. postgresql+psycopg://<user>:<password>@<host>:<port>/<db>"
    )

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    context.configure(
        url=DATABASE_URL,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    # 直接用 create_engine：连接串里可能带 %（如编码后的口令），
    # 若走 config.set_main_option 会触发 configparser 的插值解析报错。
    connectable = create_engine(DATABASE_URL, poolclass=pool.NullPool)
    try:
        with connectable.connect() as connection:
            context.configure(
                connection=connection,
                target_metadata=target_metadata,
                compare_type=True,
            )
            with context.begin_transaction():
                context.run_migrations()
    finally:
        connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
