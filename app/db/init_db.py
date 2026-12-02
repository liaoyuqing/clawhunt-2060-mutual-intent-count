"""数据库初始化入口：python -m app.db.init_db"""

from __future__ import annotations

import argparse

from app.db.session import build_engine
from app.models import Base


def main() -> None:
    parser = argparse.ArgumentParser(description="建表（仅供本地/CI 使用）")
    parser.add_argument("--database-url", default=None, help="缺省读 APP_DATABASE_URL")
    args = parser.parse_args()

    url = args.database_url
    if not url:
        from app.config import Settings

        url = Settings.from_env().database_url

    engine = build_engine(url)
    Base.metadata.create_all(engine)
    print("schema created")


if __name__ == "__main__":
    main()
