"""在沙箱里试修复链。不碰真仓库。

用法：python try_repair.py <沙箱路径>
"""

from __future__ import annotations

import io
import sys
from pathlib import Path

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
sys.path.insert(0, str(Path(__file__).resolve().parent))

import repair
import tasks as taskmod


def main() -> int:
    if len(sys.argv) < 2:
        print("用法: python try_repair.py <沙箱路径>")
        return 2
    repo = Path(sys.argv[1]).resolve()
    if not (repo / "desk_kit").is_dir():
        print(f"不是 desk-kit 仓库：{repo}")
        return 2

    print(f"沙箱：{repo}")
    print(f"干净：{repair.is_clean(repo)}\n")

    found = taskmod.collect(repo)
    fixable = [t for t in found if t.kind in repair.FIXERS]
    print(f"池子里 {len(found)} 条，可自动修 {len(fixable)} 条\n")

    for index, task in enumerate(fixable, 1):
        print(f"--- [{index}/{len(fixable)}] {task.kind} ---")
        print(f"  {task.title}")
        if not repair.is_clean(repo):
            print("  跳过：工作区不干净")
            continue
        result = repair.attempt(repo, task)
        print(f"  结果：{'成功' if result.ok else '失败'}")
        print(f"  说明：{result.message}")
        if result.changed:
            print(f"  改动：{', '.join(result.changed)}")
        if result.rolled_back:
            print("  已回滚")
        print()

    code, out = repair._git(repo, "status", "--porcelain")
    print("=== 最终工作区状态 ===")
    print(out or "(干净)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())