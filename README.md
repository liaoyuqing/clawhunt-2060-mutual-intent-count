# clawhunt-2060-mutual-intent-count

供需撮合「有效连接」计数服务：双方都确认才生成唯一有效连接，同一企业对同一需求 90 天内
重复连接不计数，`note` 为空返回 422，计数接口在虚构数据上与手工计算一致。

技术栈：Python 3.11+、FastAPI、SQLAlchemy 2、Alembic、PostgreSQL 16。

## 1. 依赖与运行环境

```bash
python -m venv .venv
. .venv/Scripts/activate        # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
```

`requirements-dev.txt` 在运行依赖之外包含 pytest 与 httpx（TestClient 需要）。
版本：fastapi 0.115.x、sqlalchemy 2.0.x、alembic 1.13.x、psycopg 3.2.x、pydantic 2.9.x、pytest 8.3.x。

数据库连接串只从环境变量读取，仓库里不存任何连接串或口令：

```bash
export APP_DATABASE_URL="postgresql+psycopg://<user>:<password>@<host>:<port>/<db>"
```

建表：

```bash
python -c "from alembic.config import main; main(['upgrade', 'head'])"
```

预期输出（关键两行，其余为 alembic 日志）：

```text
INFO  [alembic.runtime.migration] Running upgrade  -> 0001_mutual_intent
```

启动服务：

```bash
python -m uvicorn app.main:get_app --factory --port 8000
```

预期输出：`Application startup complete.`（监听地址由启动参数决定，不在仓库里写死）；
健康检查 `GET /healthz` 返回 `{"status":"ok"}`。

测试在独立 schema 中运行，跑完即删，不污染既有数据：

```bash
python -m pytest -q          # 期望 37 passed，退出码 0
```

`python -m pytest` 的 `-q` 会吞掉汇总行，用例数以 `docs/checks/ac*-junit.xml` 为准。

本服务不依赖任何外部账号、第三方 API 或 mock 服务；事件只写入数据库 outbox 表，
由外部投递器消费，本仓库不包含投递器也不发真实消息。

## 2. 计数口径（逐条对应验收标准）

- **一条有效连接**：一条需求 + 一个候选方，且会员方（member）与员工方（employee）都在系统里
  确认过愿意洽谈。`effective_connection` 上按 `opp_id` 建部分唯一索引（`deleted_at IS NULL`），
  并发插入由 savepoint + 唯一约束兜底，重复调用确认是幂等更新，不会产生第二条。
- **窗口起点**：首条被计数连接的 `counted_at`（不是任一方确认时间，也不是记录创建时间）。
- **窗口长度**：需求类 90 天；没有需求条目的人工引荐按企业对 30 天。
- **边界**：闭区间 —— 第 89 天、第 90 天仍在窗口内（不计数，`dedupe_of` 指向首条），
  第 91 天才重新计数。按业务时区（Asia/Shanghai）的日历日差计算，不用 `90 * 86400` 秒，
  避免跨时区与夏令时错界。
- **留痕**：窗口内重复连接不删除，写 `is_counted=false`、`counted_at=NULL`、`dedupe_of=首条 id`。
- **成交**：单独计数，写入 `opportunity_deal`，不计入 `effective_connection`，
  计数接口用 `excluded_deal` 报出该区间成交条数。
- **撤回**：一方撤回确认后连接置 `invalid`、`is_counted=false`，记录不删除。

## 3. 接口

`POST /api/opps/{opp_id}/confirm`

```json
{"party": "employee", "channel": "phone", "note": "员工电话确认对方愿意洽谈"}
```

`party` 取 `member` 或 `employee`；`note` 为必填确认依据（strip 后 1–500 字，空或全空白返回 422）。
双方都确认时返回 `both_confirmed=true`、`created_connection`、`is_counted`、`deduplicated`、
`event_emitted`，并发出一条 `opportunity.connected` outbox 事件（同一商机只发一条）。

`GET /api/match/connections/count?from=&to=&site_id=`

按 `counted_at` 落在 `[from, to]` 的已计数连接聚合并返回明细；空区间返回 `count=0`（不是 404），
非法 `site_id` 或 `to < from` 返回 422。

## 4. 证据文件

| 文件 | 内容 |
| --- | --- |
| `docs/checks/ac-states.log` | 逐条 AC 的「AC编号\|状态项\|期望值\|实测值\|证据文件」 |
| `docs/checks/ac*-junit.xml` | 各 AC 测试文件的 JUnit 结果（用例数/失败数） |
| `docs/checks/ac*-pytest.log` | 各 AC 测试文件的完整输出与退出码 |
| `docs/checks/negative-control.log` | 反向对照：注入 4 个缺陷后测试必须失败 |
| `docs/checks/negative-control-*.log` | 每个变体的失败详情与退出码 |
| `docs/checks/alembic.log` | 临时库上的 upgrade/downgrade/再 upgrade 全过程 |
| `docs/checks/alembic-states.log` | 迁移相关期望值与实测值 |

重新生成全部证据（需要可连的 PostgreSQL 16，`APP_DATABASE_URL` 指向测试库）：

```bash
python scripts/ac_states.py         # 写 ac-states.log（含现场测量）
python scripts/negative_control.py  # 写 negative-control.log（变异测试）
python scripts/migration_check.py   # 写 alembic.log（临时库，跑完删除）
```

`scripts/migration_check.py` 会新建一个临时数据库、跑迁移、核对表结构，再 `downgrade base` 与
重复 `upgrade head`，最后删除临时库；不会改动目标库里已有的表。

## 5. 数据与隐私

测试数据全部是随机 UUID 与「虚构需求条目」等字样，不含任何真实企业名、客户名、
手机号或邮箱。仓库不包含连接串、口令、平台密钥。
