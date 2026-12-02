"""迁移证据：在临时库里跑 alembic upgrade head，核对表结构，再 downgrade/upgrade 一次。

用完即删临时库；连接串只从环境变量 APP_DATABASE_URL 读，日志里不打印口令。

用法：
    python scripts/migration_check.py
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import uuid
from pathlib import Path

import psycopg
from sqlalchemy.engine import make_url

REPO = Path(__file__).resolve().parents[1]
CHECKS = REPO / "docs" / "checks"
_SCRUB_PATTERNS = [
    (re.compile(r"postgresql\+psycopg://\S+"), "<dsn-redacted>"),
    (re.compile(r"postgresql://\S+"), "<dsn-redacted>"),
    (re.compile(r"host=\S+"), "host=<redacted>"),
    (re.compile(r"port=\d+"), "port=<redacted>"),
    (re.compile(r"user=\S+"), "user=<redacted>"),
    (re.compile(r"database=\S+"), "database=<redacted>"),
]


def scrub(text: str) -> str:
    """把可能出现在告警里的连接信息抹掉，日志只留结论。"""
    for pattern, replacement in _SCRUB_PATTERNS:
        text = pattern.sub(replacement, text)
    return text


EXPECTED_TABLES = {
    "opportunity",
    "opportunity_confirmation",
    "effective_connection",
    "outbox_event",
    "opportunity_deal",
}


def admin_conn(url) -> psycopg.Connection:
    dsn = (
        f"host={url.host} port={url.port} user={url.username} "
        f"password={url.password} dbname=postgres"
    )
    return psycopg.connect(dsn, autocommit=True)


def run_alembic(db_url: str, *args: str) -> tuple[int, str]:
    env = dict(os.environ, APP_DATABASE_URL=db_url, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys; from alembic.config import main; main(sys.argv[1:])",
            *args,
        ],
        cwd=str(REPO),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=600,
    )
    output = ((proc.stdout or "") + (proc.stderr or "")).strip()
    return proc.returncode, output


def main() -> int:
    CHECKS.mkdir(parents=True, exist_ok=True)
    base_url = make_url(os.environ["APP_DATABASE_URL"])
    temp_db = "ac2060_" + uuid.uuid4().hex[:10]
    temp_url = base_url.set(database=temp_db)
    temp_url_text = temp_url.render_as_string(hide_password=False)

    log_lines: list[str] = []
    rows: list[str] = []
    ok = True

    with admin_conn(base_url) as admin, admin.cursor() as cur:
        cur.execute(f'CREATE DATABASE "{temp_db}"')
        log_lines.append(f"创建临时库 {temp_db}")

    try:
        code, out = run_alembic(temp_url_text, "upgrade", "head")
        log_lines.append(f"$ alembic upgrade head\n{out}\nexit_code={code}")
        rows.append(f"MIG|alembic upgrade head 退出码|0|{code}|docs/checks/alembic.log")
        ok = ok and code == 0
        if code != 0:
            print(out)

        with psycopg.connect(
            temp_url_text.replace("postgresql+psycopg://", "postgresql://")
        ) as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename"
            )
            tables = {row[0] for row in cur.fetchall()}
            cur.execute("SELECT version_num FROM alembic_version")
            version = cur.fetchone()[0]
        missing = EXPECTED_TABLES - tables
        rows.append(
            "MIG|业务表齐全（含 alembic_version）|"
            + ",".join(sorted(EXPECTED_TABLES | {"alembic_version"}))
            + "|"
            + ",".join(sorted(tables))
            + "|docs/checks/alembic.log"
        )
        ok = ok and not missing
        rows.append(f"MIG|alembic_version 版本号|0001_mutual_intent|{version}|docs/checks/alembic.log")
        log_lines.append(f"表: {sorted(tables)}\n版本: {version}")

        code, out = run_alembic(temp_url_text, "downgrade", "base")
        log_lines.append(f"$ alembic downgrade base\n{out}\nexit_code={code}")
        with psycopg.connect(
            temp_url_text.replace("postgresql+psycopg://", "postgresql://")
        ) as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename"
            )
            left = [row[0] for row in cur.fetchall()]
        rows.append(f"MIG|downgrade base 后残留表|仅 alembic_version|{left}|docs/checks/alembic.log")
        rows.append(f"MIG|alembic downgrade base 退出码|0|{code}|docs/checks/alembic.log")
        ok = ok and code == 0 and left == ["alembic_version"]

        code2, out2 = run_alembic(temp_url_text, "upgrade", "head")
        log_lines.append(f"$ alembic upgrade head（第二次，验证可重复）\n{out2}\nexit_code={code2}")
        rows.append(f"MIG|重复 upgrade head 退出码（幂等）|0|{code2}|docs/checks/alembic.log")
        ok = ok and code2 == 0
    finally:
        with admin_conn(base_url) as admin, admin.cursor() as cur:
            cur.execute(f'DROP DATABASE IF EXISTS "{temp_db}" WITH (FORCE)')
        log_lines.append(f"删除临时库 {temp_db}")

    (CHECKS / "alembic.log").write_text(
        scrub("\n\n".join(log_lines)) + "\n", encoding="utf-8"
    )
    (CHECKS / "alembic-states.log").write_text(
        "AC编号|状态项|期望值|实测值|证据文件\n" + "\n".join(rows) + "\n",
        encoding="utf-8",
    )
    print("\n".join(rows))
    print("RESULT:", "OK" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
