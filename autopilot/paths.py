"""公共小工具：定位仓库。

这个函数抽出来，是因为同一个路径 bug 犯了两次。

`autopilot/` 有两种摆放方式：
    desk-kit/autopilot/               —— 仓库外面（早期）
    desk-kit/main-repo/autopilot/     —— 仓库里面（现在）

写死 `Path(__file__).parent.parent / "main-repo"` 在第二种位置会算出
`main-repo/main-repo`，那个目录不存在。表现出来是
`WinError 267 目录名称无效`，或者静默地什么都没找到。

所以不猜位置，往上找第一个含 .git 的目录。
"""

from __future__ import annotations

from pathlib import Path


def find_repo(start: Path | None = None) -> Path:
    """从 start（默认是调用者所在目录）往上找第一个 git 仓库。"""
    origin = (start or Path(__file__).resolve().parent).resolve()
    for candidate in (origin, *origin.parents):
        if (candidate / ".git").exists():
            return candidate
    raise RuntimeError(f"从 {origin} 往上找不到 git 仓库")


if __name__ == "__main__":
    print(find_repo())
