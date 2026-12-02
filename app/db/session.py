"""数据库会话：SQLAlchemy 2 engine / sessionmaker。

连接串来自环境变量 APP_DATABASE_URL，测试用同一套代码连 PostgreSQL 16。
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings

_engines: dict[str, Engine] = {}


def build_engine(database_url: str, *, echo: bool = False) -> Engine:
    """按连接串建 engine。"""
    kwargs: dict = {"echo": echo, "future": True}
    if database_url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
    else:
        kwargs["pool_pre_ping"] = True
    return create_engine(database_url, **kwargs)


def get_engine(settings: Settings | None = None) -> Engine:
    """进程内缓存的 engine（按连接串）。"""
    settings = settings or Settings.from_env()
    eng = _engines.get(settings.database_url)
    if eng is None:
        eng = build_engine(settings.database_url)
        _engines[settings.database_url] = eng
    return eng


def get_sessionmaker(engine: Engine) -> sessionmaker:
    return sessionmaker(bind=engine, expire_on_commit=False, future=True)


@contextmanager
def session_scope(engine: Engine) -> Iterator[Session]:
    """事务范围上下文。"""
    factory = get_sessionmaker(engine)
    session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
