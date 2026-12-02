"""pytest 公共夹具。

测试库连接串来自环境变量 APP_DATABASE_URL（不写在仓库里）。
每个测试用独立 schema，保证互相不干扰，也方便清理。
API 用例通过 dependency_overrides 复用同一个 schema 绑定的引擎，
保证接口与直接调用看到同一份数据。
"""

from __future__ import annotations

import os
import sys
import uuid
from collections.abc import Iterator
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.db.session import build_engine, get_sessionmaker
from app.models import Base


@pytest.fixture(scope="session")
def database_url() -> str:
    url = os.environ.get("APP_DATABASE_URL", "").strip()
    if not url:
        pytest.skip("未设置 APP_DATABASE_URL，跳过需要真实数据库的用例")
    return url


@pytest.fixture(scope="session")
def engine(database_url: str):
    return build_engine(database_url)


@pytest.fixture()
def schema_name() -> str:
    return "t_" + uuid.uuid4().hex[:16]


@pytest.fixture()
def bind_engine(engine, schema_name: str):
    """把 engine 绑定到本次用例的独立 schema。"""
    with engine.begin() as conn:
        conn.execute(text(f'CREATE SCHEMA "{schema_name}"'))
    scoped = engine.execution_options(schema_translate_map={None: schema_name})
    Base.metadata.create_all(scoped)
    try:
        yield scoped
    finally:
        with engine.begin() as conn:
            conn.execute(text(f'DROP SCHEMA IF EXISTS "{schema_name}" CASCADE'))


@pytest.fixture()
def db(bind_engine) -> Iterator[Session]:
    factory = get_sessionmaker(bind_engine)
    session = factory()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture()
def client(bind_engine):
    """TestClient，依赖覆盖为同一个 schema 绑定的 session。"""
    from fastapi.testclient import TestClient

    from app.api.routes import get_db
    from app.main import create_app

    app = create_app(database_url=str(bind_engine.url))
    factory = get_sessionmaker(bind_engine)

    def _override_get_db() -> Iterator[Session]:
        session = factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = _override_get_db
    with TestClient(app) as test_client:
        yield test_client
