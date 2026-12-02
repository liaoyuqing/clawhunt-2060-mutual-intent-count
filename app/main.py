"""FastAPI 应用工厂。

本单交付的入口：
- POST /api/opps/{id}/confirm
- GET  /api/match/connections/count
"""

from __future__ import annotations

import uuid

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.api.routes import get_db, router
from app.db.session import get_engine, get_sessionmaker
from app.models import Base


def create_app(database_url: str | None = None) -> FastAPI:
    """建应用。database_url 缺省时读环境变量 APP_DATABASE_URL。"""
    app = FastAPI(
        title="会员空间平台 · 双方意愿确认记录与有效连接计数",
        version="1.0.0",
    )

    if database_url is not None:
        from app.db.session import build_engine

        engine = build_engine(database_url)
    else:
        engine = get_engine()

    factory = get_sessionmaker(engine)

    def _get_db() -> Session:
        session = factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = _get_db
    app.include_router(router)

    @app.get("/healthz")
    def healthz() -> dict:
        return {"status": "ok"}

    @app.exception_handler(ValueError)
    async def value_error_handler(_request: Request, exc: ValueError) -> JSONResponse:
        return JSONResponse(status_code=422, content={"detail": str(exc)})

    app.state.engine = engine
    return app


app = None


def get_app() -> FastAPI:
    """uvicorn 入口：uvicorn app.main:get_app --factory"""
    return create_app()
