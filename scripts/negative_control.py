"""反向对照：把真实缺陷打进源码副本，确认测试会失败（退出码必须非 0）。

为什么需要它：AC1「只生成一条」、AC2「不计数」、AC3「返回 422」都是否定式断言，
仅仅「测试全绿」并不能证明测试有效——空实现也能全绿。因此这里做变异测试：
复制一份源码，对 app/services.py 施加一处真实缺陷，再跑对应 AC 的用例；
每个缺陷都必须被抓住（pytest 退出码非 0 且输出含 failed）。
任何变体没被抓到，本脚本自身退出 1。

用法：
    python scripts/negative_control.py
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
CHECKS = REPO / "docs" / "checks"
SKIP_DIRS = {".git", "__pycache__", ".pytest_cache", ".venv"}

# (变体名, 目标测试文件, 原始片段, 替换片段, 说明)
MUTANTS = [
    (
        "window_always_dedupe",
        "tests/test_ac2_dedupe_window.py",
        "            if elapsed <= window_days:",
        "            if True:",
        "窗口判定永远命中，超出 90 天也不再计数",
    ),
    (
        "note_optional",
        "tests/test_ac3_note_required.py",
        '    if note is None:\n        raise NoteRequired("note 为必填项，需要写明确认依据", detail={"field": "note"})\n    stripped = note.strip()\n    if not stripped:',
        '    if note is None:\n        return ""\n    stripped = note.strip()\n    if False:',
        "note 空白不再拦截，422 失效",
    ),
    (
        "pair_key_unstable",
        "tests/test_ac2_dedupe_window.py",
        '    sa, sb = sorted([str(a), str(b)])\n    return sa + "|" + sb',
        "    return uuid.uuid4().hex",
        "企业对键每次不同，历史连接查不到，去重失效",
    ),
    (
        "count_ignores_ranges",
        "tests/test_ac4_count_endpoint.py",
        "        EffectiveConnection.counted_at >= from_,",
        "        EffectiveConnection.counted_at >= datetime(1970, 1, 1, tzinfo=timezone.utc),",
        "计数接口忽略时间下界，窗口外的连接也被算进来",
    ),
]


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


def _copy_repo(dest: Path) -> None:
    def ignore(_dir: str, names: list[str]) -> set[str]:
        return {n for n in names if n in SKIP_DIRS}

    shutil.copytree(REPO, dest, ignore=ignore)


def _apply(dest: Path, old: str, new: str, label: str) -> None:
    target = dest / "app" / "services.py"
    text = target.read_text(encoding="utf-8")
    hits = text.count(old)
    if hits != 1:
        raise RuntimeError(f"变异 {label} 的锚点命中 {hits} 次（应为 1），拒绝继续")
    target.write_text(text.replace(old, new), encoding="utf-8")


def _run(target: str, cwd: Path, log: Path, label: str) -> tuple[int, str]:
    env = dict(os.environ)
    env.pop("AC_MUTATION", None)
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", target, "-q", "-p", "no:cacheprovider",
         "-W", "ignore::ResourceWarning"],
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=1800,
    )
    output = (proc.stdout or "") + (proc.stderr or "")
    log.write_text(
        scrub(
            f"# {label}\n$ python -m pytest {target} -q\n{output}\nexit_code={proc.returncode}\n"
        ),
        encoding="utf-8",
    )
    return proc.returncode, output


def main() -> int:
    CHECKS.mkdir(parents=True, exist_ok=True)
    rows: list[str] = []
    ok = True

    base_code, base_out = _run(
        "tests", REPO, CHECKS / "negative-control-baseline.log", "未注入缺陷"
    )
    rows.append(
        f"BASELINE|原始源码全量测试|退出码 0|退出码 {base_code}|docs/checks/negative-control-baseline.log"
    )
    print(f"[{'PASS' if base_code == 0 else 'FAIL'}] baseline exit={base_code}")
    ok = ok and base_code == 0

    scratch = Path(tempfile.mkdtemp(prefix="ac-negctl-"))
    try:
        for index, (name, target, old, new, why) in enumerate(MUTANTS, start=1):
            dest = scratch / f"mutant{index}"
            _copy_repo(dest)
            _apply(dest, old, new, name)
            log = CHECKS / f"negative-control-{name}.log"
            code, output = _run(target, dest, log, f"注入缺陷：{why}")
            lowered = output.lower()
            caught = code != 0 and ("failed" in lowered or "error" in lowered)
            rows.append(
                f"{'AC' + target.split('ac')[-1][0]}|注入缺陷「{why}」后 {target} 必须失败|退出码非 0 且含 FAILED|退出码 {code}"
                f"{'，含 FAILED' if 'failed' in lowered else ''}|docs/checks/negative-control-{name}.log"
            )
            print(f"[{'CAUGHT' if caught else 'MISSED'}] {name} -> {target} exit={code}")
            ok = ok and caught
            shutil.rmtree(dest, ignore_errors=True)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)

    (CHECKS / "negative-control.log").write_text(
        "AC编号|状态项|期望值|实测值|证据文件\n" + "\n".join(rows) + "\n",
        encoding="utf-8",
    )
    print("RESULT:", "ALL_MUTANTS_CAUGHT" if ok else "SOME_MUTANTS_MISSED")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
