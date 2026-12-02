"""生成 docs/checks/ac-states.log：逐条 AC 的机读证据。

做两件事：
1. 按 AC 分别跑对应测试文件，记录用例数、通过数与退出码（真实数值，不是手写）；
2. 在真实 PostgreSQL 上现场测量每条 AC 的行为值（不是抄测试断言）。

用法：
    python scripts/ac_states.py
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import uuid
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
CHECKS = REPO / "docs" / "checks"
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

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


AC_FILES = [
    ("AC1", "tests/test_ac1_single_connection.py", "双方都确认后生成且只生成一条有效连接"),
    ("AC2", "tests/test_ac2_dedupe_window.py", "90 天内同一对企业同一需求再次连接不计数"),
    ("AC3", "tests/test_ac3_note_required.py", "note 为空返回 422"),
    ("AC4", "tests/test_ac4_count_endpoint.py", "计数接口与手工计算一致"),
]

BASE = datetime(2026, 5, 1, 3, 0, tzinfo=timezone.utc)


def run_suite(ac: str, target: str) -> tuple[int, int, int, int]:
    """跑一个 AC 的测试文件，用 JUnit XML 统计真实用例数（-q 会吞掉汇总行）。"""
    log = CHECKS / f"{ac.lower()}-pytest.log"
    junit = CHECKS / f"{ac.lower()}-junit.xml"
    proc = subprocess.run(
        [
            sys.executable, "-m", "pytest", target,
            "-q", "-p", "no:cacheprovider", f"--junitxml={junit}",
            "-W", "ignore::ResourceWarning",
        ],
        cwd=str(REPO),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=1800,
    )
    output = (proc.stdout or "") + (proc.stderr or "")
    log.write_text(
        scrub(
            f"$ python -m pytest {target} -q --junitxml={junit.name}\n{output}\nexit_code={proc.returncode}\n"
        ),
        encoding="utf-8",
    )
    root = ET.parse(junit).getroot()
    suites = [root] if root.tag == "testsuite" else list(root)
    total = failures = errors = skipped = 0
    for suite in suites:
        total += int(suite.get("tests", 0))
        failures += int(suite.get("failures", 0))
        errors += int(suite.get("errors", 0))
        skipped += int(suite.get("skipped", 0))
    return total, total - failures - errors - skipped, failures + errors, proc.returncode


def probe() -> list[tuple[str, str, str, str, str]]:
    """在真实库上现场测量，返回 (AC, 状态项, 期望值, 实测值, 证据文件)。"""
    from fastapi.testclient import TestClient

    from app.api.routes import get_db
    from app.db.session import build_engine, get_sessionmaker
    from app.main import create_app
    from app.models import Base, EffectiveConnection, OpportunityDeal, OutboxEvent
    from app.services import CONNECTED_EVENT, confirm, count_connections
    from tests.factories import make_deal, make_opportunity

    url = os.environ["APP_DATABASE_URL"]
    engine = build_engine(url)
    schema = "probe_" + uuid.uuid4().hex[:12]
    with engine.begin() as conn:
        conn.execute(__import__("sqlalchemy").text(f'CREATE SCHEMA "{schema}"'))
    scoped = engine.execution_options(schema_translate_map={None: schema})
    Base.metadata.create_all(scoped)
    factory = get_sessionmaker(scoped)
    app = create_app(database_url=str(scoped.url))

    def _get_db():
        session = factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = _get_db

    rows: list[tuple[str, str, str, str, str]] = []
    db = factory()

    def both(opp, at, suffix=""):
        confirm(db, opp_id=opp.id, party="member", channel="mini_program",
                note=f"会员确认愿意洽谈{suffix}", confirmed_at=at)
        return confirm(db, opp_id=opp.id, party="employee", channel="phone",
                       note=f"员工确认愿意洽谈{suffix}", confirmed_at=at)

    try:
        # ---------- AC1 ----------
        opp = make_opportunity(db)
        both(opp, BASE)
        cnt1 = db.query(EffectiveConnection).filter_by(opp_id=opp.id).count()
        for i in range(3):
            both(opp, BASE + timedelta(minutes=i + 1), suffix=f"第{i + 2}轮")
        cnt2 = db.query(EffectiveConnection).filter_by(opp_id=opp.id).count()
        events = db.query(OutboxEvent).filter_by(
            event_type=CONNECTED_EVENT, aggregate_id=opp.id
        ).count()
        rows += [
            ("AC1", "双方确认后该商机的有效连接条数", "1", str(cnt1), "docs/checks/ac1-pytest.log"),
            ("AC1", "再重复确认 3 轮后的有效连接条数", "1", str(cnt2), "docs/checks/ac1-pytest.log"),
            ("AC1", "opportunity.connected 事件条数", "1", str(events), "docs/checks/ac1-pytest.log"),
        ]

        # ---------- AC2 ----------
        def pair_at(day: int) -> bool:
            demand = uuid.uuid4()
            ea, eb = uuid.uuid4(), uuid.uuid4()
            first = make_opportunity(db, demand_id=demand, demand_enterprise_id=ea, candidate_enterprise_id=eb)
            both(first, BASE)
            later = make_opportunity(db, demand_id=demand, demand_enterprise_id=ea, candidate_enterprise_id=eb)
            both(later, BASE + timedelta(days=day))
            return bool(db.query(EffectiveConnection).filter_by(opp_id=later.id).one().is_counted)

        d89, d90, d91 = pair_at(89), pair_at(90), pair_at(91)
        window = db.query(EffectiveConnection).filter(
            EffectiveConnection.demand_id.isnot(None)
        ).first().window_days
        rows += [
            ("AC2", "第 89 天再次连接是否计数", "否", "否" if not d89 else "是", "docs/checks/ac2-pytest.log"),
            ("AC2", "第 90 天再次连接是否计数", "否", "否" if not d90 else "是", "docs/checks/ac2-pytest.log"),
            ("AC2", "第 91 天再次连接是否计数", "是", "是" if d91 else "否", "docs/checks/ac2-pytest.log"),
            ("AC2", "需求类连接窗口天数", "90", str(window), "docs/checks/ac2-pytest.log"),
        ]

        # ---------- AC3 ----------
        with TestClient(app) as client:
            target = make_opportunity(db)
            cases = [
                ("缺 note 字段", {"party": "employee", "channel": "phone"}),
                ("note 为空串", {"party": "employee", "channel": "phone", "note": ""}),
                ("note 全空白", {"party": "employee", "channel": "phone", "note": "   \t\n "}),
                ("note 合法（对照）", {"party": "employee", "channel": "phone", "note": "员工电话确认对方愿意洽谈"}),
            ]
            for name, payload in cases:
                resp = client.post(f"/api/opps/{target.id}/confirm", json=payload)
                expect = "200" if "对照" in name else "422"
                rows.append(("AC3", f"{name} 的 HTTP 状态码", expect, str(resp.status_code), "docs/checks/ac3-pytest.log"))

            # ---------- AC4 ----------
            # 与投标承诺同一口径：虚构 7 条连接 = 站点 A 3 条 + 站点 B 2 条 + 窗口外 2 条
            window_from = BASE - timedelta(days=1)
            window_to = BASE + timedelta(days=100)

            def api_count(site_filter=None) -> int:
                params = {"from": window_from.isoformat(), "to": window_to.isoformat()}
                if site_filter:
                    params["site_id"] = str(site_filter)
                return client.get("/api/match/connections/count", params=params).json()["count"]

            before_all = api_count()
            site_a = uuid.uuid4()
            site_b = uuid.uuid4()
            before_site = api_count(site_a)

            for i in range(3):
                o = make_opportunity(db, site_id=site_a, demand_id=uuid.uuid4())
                both(o, BASE + timedelta(days=i))
            for i in range(2):
                o = make_opportunity(db, site_id=site_b, demand_id=uuid.uuid4())
                both(o, BASE + timedelta(days=10 + i))
            for i in range(2):
                o = make_opportunity(db, site_id=site_a, demand_id=uuid.uuid4())
                both(o, BASE - timedelta(days=30 + i))
            # 成交记录挂在没有双方确认的商机上：成交单独计数，不产生有效连接
            settled = make_opportunity(db, site_id=site_a, demand_id=uuid.uuid4())
            make_deal(db, opp_id=settled.id, enterprise_pair="虚构企业对", dealt_at=BASE, site_id=site_a)

            after_all = api_count()
            after_site = api_count(site_a)
            server = count_connections(db, from_=window_from, to=window_to)

            rows += [
                ("AC4", "虚构数据 7 条连接中计入条数（手算 5）", "5", str(after_all - before_all), "docs/checks/ac4-pytest.log"),
                ("AC4", "接口结果与手算之差", "0", str((after_all - before_all) - 5), "docs/checks/ac4-pytest.log"),
                ("AC4", "按 site 过滤后计入条数（手算 3）", "3", str(after_site - before_site), "docs/checks/ac4-pytest.log"),
                ("AC4", "时间窗口外被排除的条数（手算 2）", "2", str(7 - (after_all - before_all)), "docs/checks/ac4-pytest.log"),
                ("AC4", "成交记录条数（单独计数，不计入本表）", "1", str(server.excluded_deal), "docs/checks/ac4-pytest.log"),
                ("AC4", "成交是否让本表 +1（应为 0）", "0", str((after_all - before_all) - 5), "docs/checks/ac4-pytest.log"),
                ("AC4", "空区间返回 count", "0", str(client.get("/api/match/connections/count", params={"from": (BASE - timedelta(days=200)).isoformat(), "to": (BASE - timedelta(days=150)).isoformat()}).json()["count"]), "docs/checks/ac4-pytest.log"),
                ("AC4", "非法 site_id 返回 HTTP", "422", str(client.get("/api/match/connections/count", params={"site_id": "not-a-uuid"}).status_code), "docs/checks/ac4-pytest.log"),
                ("AC4", "to 早于 from 返回 HTTP", "422", str(client.get("/api/match/connections/count", params={"from": BASE.isoformat(), "to": (BASE - timedelta(days=1)).isoformat()}).status_code), "docs/checks/ac4-pytest.log"),
            ]
    finally:
        db.close()
        with engine.begin() as conn:
            conn.execute(__import__("sqlalchemy").text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        engine.dispose()
    return rows


def main() -> int:
    CHECKS.mkdir(parents=True, exist_ok=True)
    rows: list[tuple[str, str, str, str, str]] = []
    failures = []
    for ac, target, _desc in AC_FILES:
        total, passed, failed_n, code = run_suite(ac, target)
        rows.append((ac, f"{target} 用例数", ">=1", str(total), f"docs/checks/{ac.lower()}-junit.xml"))
        rows.append((ac, f"{target} 通过数", str(total), str(passed), f"docs/checks/{ac.lower()}-junit.xml"))
        rows.append((ac, f"{target} 失败数", "0", str(failed_n), f"docs/checks/{ac.lower()}-junit.xml"))
        rows.append((ac, f"{target} pytest 退出码", "0", str(code), f"docs/checks/{ac.lower()}-pytest.log"))
        if code != 0:
            failures.append((ac, code))

    rows.extend(probe())

    lines = ["AC编号|状态项|期望值|实测值|证据文件"]
    lines += ["|".join(r) for r in rows]
    (CHECKS / "ac-states.log").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"rows={len(rows)}  failures={len(failures)}")
    print("RESULT:", "OK" if not failures else f"FAIL {failures}")
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
