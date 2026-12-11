"""git 子命令测试：大文件、遗留标记、跑题判断、换行统一。"""

from __future__ import annotations

import argparse
import subprocess
from pathlib import Path

import pytest

from desk_kit.commands import git as git_cmd
from tests.conftest import commit


def _args(repo: Path, **kwargs: object) -> argparse.Namespace:
    base = {
        "repo": repo, "only": None, "max_mb": 10.0, "intent": "", "staged": False,
        "apply": False, "json": False,
    }
    base.update(kwargs)
    return argparse.Namespace(**base)


def test_not_a_repo_is_a_conclusion_not_a_crash(tmp_path: Path) -> None:
    report, code = git_cmd.run(_args(tmp_path))
    assert code == 0
    assert report.findings[0].kind == "not-a-repo"
    assert report.findings[0].level == "warn"


def test_large_staged_file_flagged(tmp_repo: Path) -> None:
    big = tmp_repo / "blob.bin"
    big.write_bytes(b"x" * (2 * 1024 * 1024))
    subprocess.run(["git", "add", "blob.bin"], cwd=tmp_repo, check=True,
                   capture_output=True)
    findings = git_cmd.check_size(tmp_repo, 1.0)
    assert len(findings) == 1
    assert findings[0].kind == "large-file"
    assert findings[0].extra["size"] == 2 * 1024 * 1024


def test_small_staged_file_not_flagged(tmp_repo: Path) -> None:
    (tmp_repo / "small.txt").write_text("hi", encoding="utf-8")
    subprocess.run(["git", "add", "small.txt"], cwd=tmp_repo, check=True,
                   capture_output=True)
    assert git_cmd.check_size(tmp_repo, 10.0) == []


def test_unstaged_file_not_counted(tmp_repo: Path) -> None:
    big = tmp_repo / "blob.bin"
    big.write_bytes(b"x" * (2 * 1024 * 1024))
    assert git_cmd.check_size(tmp_repo, 1.0) == []


def test_todo_marks_found(tmp_path: Path) -> None:
    (tmp_path / "a.py").write_text(
        "def f():\n"
        "    pass  # TODO: 改成异步\n"
        "    # FIXME: 这里不对\n",
        encoding="utf-8",
    )
    (tmp_path / "b.js").write_text("// HACK: 临时绕过\n", encoding="utf-8")
    hits = git_cmd.check_todo(tmp_path)
    marks = {f.extra["mark"] for f in hits}
    assert marks == {"TODO", "FIXME", "HACK"}


def test_todo_skips_node_modules(tmp_path: Path) -> None:
    nested = tmp_path / "node_modules" / "pkg"
    nested.mkdir(parents=True)
    (nested / "x.js").write_text("// TODO: nope\n", encoding="utf-8")
    assert git_cmd.check_todo(tmp_path) == []


def test_todo_skips_unknown_extensions(tmp_path: Path) -> None:
    (tmp_path / "data.bin").write_text("TODO here", encoding="utf-8")
    assert git_cmd.check_todo(tmp_path) == []


def test_intent_matching_accepts_related_change(tmp_repo: Path) -> None:
    (tmp_repo / "login.py").write_text("def show():\n    return '请重新登录'\n",
                                       encoding="utf-8")
    commit(tmp_repo)
    (tmp_repo / "login.py").write_text("def show():\n    return '登录已过期，请重试'\n",
                                       encoding="utf-8")
    findings = git_cmd.check_diff(tmp_repo, "改登录失败的提示", staged=False)
    off = [f for f in findings if f.kind == "off-intent"]
    assert off == []


def test_intent_matching_flags_unrelated_file(tmp_repo: Path) -> None:
    (tmp_repo / "README.md").write_text("hello\n", encoding="utf-8")
    commit(tmp_repo)
    (tmp_repo / "marketing.md").write_text("brand new copy\n", encoding="utf-8")
    findings = git_cmd.check_diff(tmp_repo, "改登录失败的提示", staged=False)
    off = [f for f in findings if f.kind == "off-intent"]
    assert len(off) == 1
    assert off[0].extra["path"] == "marketing.md"


def test_no_intent_does_not_guess(tmp_repo: Path) -> None:
    (tmp_repo / "x.py").write_text("a = 1\n", encoding="utf-8")
    commit(tmp_repo)
    (tmp_repo / "y.py").write_text("b = 2\n", encoding="utf-8")
    findings = git_cmd.check_diff(tmp_repo, "", staged=False)
    assert [f.kind for f in findings] == ["no-intent"]


@pytest.mark.parametrize(
    ("intent", "expected_word"),
    [
        ("改登录失败的提示", "登录"),
        ("add retry logic to fetch", "retry"),
    ],
)
def test_intent_words_extraction(intent: str, expected_word: str) -> None:
    words = git_cmd._intent_words(intent)
    assert expected_word in words


def test_mixed_eol_detected(tmp_repo: Path) -> None:
    target = tmp_repo / "mixed.py"
    target.write_bytes(b"line1\r\nline2\nline3\n")
    commit(tmp_repo)
    findings = git_cmd.check_eol(tmp_repo)
    assert len(findings) == 1
    assert findings[0].kind == "mixed-eol"
    assert findings[0].extra["crlf"] == 1


def test_pure_crlf_not_flagged(tmp_repo: Path) -> None:
    target = tmp_repo / "pure.py"
    target.write_bytes(b"a\r\nb\r\nc\r\n")
    commit(tmp_repo)
    assert git_cmd.check_eol(tmp_repo) == []


def test_apply_normalizes_and_keeps_backup(tmp_repo: Path) -> None:
    target = tmp_repo / "mixed.py"
    target.write_bytes(b"a\r\nb\nc\n")
    commit(tmp_repo)
    report, _ = git_cmd.run(_args(tmp_repo, only=["eol"], apply=True))
    assert b"\r\n" not in target.read_bytes()
    backup = tmp_repo / "mixed.py.bak"
    assert backup.is_file()
    assert b"\r\n" in backup.read_bytes()
    assert "mixed.py" in report.changed


def test_dry_run_leaves_eol_alone(tmp_repo: Path) -> None:
    target = tmp_repo / "mixed.py"
    target.write_bytes(b"a\r\nb\n")
    commit(tmp_repo)
    git_cmd.run(_args(tmp_repo, only=["eol"]))
    assert b"\r\n" in target.read_bytes()


def test_only_limits_checks(tmp_repo: Path) -> None:
    (tmp_repo / "a.py").write_text("# TODO: x\n", encoding="utf-8")
    commit(tmp_repo)
    report, _ = git_cmd.run(_args(tmp_repo, only=["size"]))
    assert all(f.kind != "leftover-mark" for f in report.findings)
