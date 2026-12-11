"""文件工具测试：备份不覆盖、原子写、二进制判定。"""

from __future__ import annotations

from pathlib import Path

from desk_kit.util.fs import (
    atomic_write,
    backup,
    backup_suffix,
    human_size,
    looks_binary,
)


def test_backup_suffix_first_choice(tmp_path: Path) -> None:
    target = tmp_path / "a.txt"
    target.write_text("x", encoding="utf-8")
    assert backup_suffix(target) == tmp_path / "a.txt.bak"


def test_backup_suffix_never_overwrites(tmp_path: Path) -> None:
    target = tmp_path / "a.txt"
    target.write_text("x", encoding="utf-8")
    (tmp_path / "a.txt.bak").write_text("old", encoding="utf-8")
    (tmp_path / "a.txt.bak1").write_text("older", encoding="utf-8")
    assert backup_suffix(target) == tmp_path / "a.txt.bak2"


def test_backup_preserves_content(tmp_path: Path) -> None:
    target = tmp_path / "a.txt"
    target.write_text("原始内容", encoding="utf-8")
    saved = backup(target)
    assert saved.read_text(encoding="utf-8") == "原始内容"
    assert target.read_text(encoding="utf-8") == "原始内容"


def test_atomic_write_creates_backup(tmp_path: Path) -> None:
    target = tmp_path / "a.txt"
    target.write_text("old", encoding="utf-8")
    saved = atomic_write(target, b"new")
    assert target.read_bytes() == b"new"
    assert saved is not None and saved.read_text(encoding="utf-8") == "old"


def test_atomic_write_new_file_has_no_backup(tmp_path: Path) -> None:
    target = tmp_path / "fresh.txt"
    saved = atomic_write(target, b"hi")
    assert saved is None
    assert target.read_bytes() == b"hi"


def test_atomic_write_leaves_no_temp_files(tmp_path: Path) -> None:
    target = tmp_path / "a.txt"
    atomic_write(target, b"x")
    leftovers = [p for p in tmp_path.iterdir() if p.name.startswith(".deskkit-")]
    assert leftovers == []


def test_looks_binary() -> None:
    assert looks_binary(b"\x00\x01\x02")
    assert not looks_binary(b"hello\nworld\n")
    # NUL 在 4KB 之后不算
    assert not looks_binary(b"a" * 5000 + b"\x00")


def test_human_size() -> None:
    assert human_size(0) == "0 B"
    assert human_size(512) == "512 B"
    assert human_size(2048) == "2.0 KB"
    assert human_size(5 * 1024 * 1024) == "5.0 MB"
