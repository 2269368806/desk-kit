"""文件操作的小工具：备份、原子写、安全改名。

所有会改用户文件的地方都从这里走，保证同一套备份规则。
"""

from __future__ import annotations

import contextlib
import os
import shutil
import tempfile
from pathlib import Path


def backup_suffix(path: Path) -> Path:
    """给 .bak 找第一个没被占用的名字，不覆盖已有备份。"""
    candidate = path.with_name(path.name + ".bak")
    if not candidate.exists():
        return candidate
    index = 1
    while True:
        candidate = path.with_name(f"{path.name}.bak{index}")
        if not candidate.exists():
            return candidate
        index += 1


def backup(path: Path) -> Path:
    """复制一份再动手。返回备份文件路径。"""
    dest = backup_suffix(path)
    shutil.copy2(path, dest)
    return dest


def atomic_write(path: Path, data: bytes, *, make_backup: bool = True) -> Path | None:
    """先写临时文件再替换，避免写一半断电把原文件毁了。

    返回备份路径（没备份就是 None）。
    """
    saved: Path | None = None
    existed = path.exists()
    if existed and make_backup:
        saved = backup(path)

    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=".deskkit-")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp_name)
        raise
    return saved


def looks_binary(data: bytes) -> bool:
    """前 4KB 有 NUL 就当二进制。和 git 的判定思路一致。"""
    return b"\0" in data[:4096]


def human_size(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{int(value)} B" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{size} B"


__all__ = [
    "atomic_write",
    "backup",
    "backup_suffix",
    "human_size",
    "looks_binary",
]
