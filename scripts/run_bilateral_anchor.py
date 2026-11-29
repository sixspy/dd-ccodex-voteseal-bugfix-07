#!/usr/bin/env python3
"""〈双边修锚〉连跑测试器：失败测甲 / 失败测乙 / 争用失败测。

单条命令跑通三份互异测试文件；任一份未红（此处为未绿）即拒收。
修链文件名互异强制：
  tests/bug_dlg_dst_red.py    失败测甲（缺目标则整笔回滚）
  tests/bug_dlg_dst_fake.py   失败测乙（单边扣减冒充已转交假绿）
  tests/bug_dlg_dst_race.py   争用失败测（双路并发抢委托双边互斥，
                              经 scripts/duel_dlg_skip_dst 投递）
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CASES = [
    "tests/bug_dlg_dst_red.py",
    "tests/bug_dlg_dst_fake.py",
    "tests/bug_dlg_dst_race.py",
]


def main() -> int:
    cmd = [sys.executable, "-m", "pytest", "-q", *CASES]
    print("双边修锚连跑：", " ".join(CASES))
    proc = subprocess.run(cmd, cwd=ROOT)
    if proc.returncode != 0:
        print("双边修锚：未齐（拒收）")
        return proc.returncode
    print("双边修锚：三红闭环，全部转绿")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
