"""CLI 端到端测试：真起进程，看退出码和输出。"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from desk_kit import __version__
from desk_kit.cli import COMMANDS, build_parser, main


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "desk_kit", *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )


def test_version_flag() -> None:
    result = _run("--version")
    assert result.returncode == 0
    assert __version__ in result.stdout


def test_no_args_prints_help(capsys: pytest.CaptureFixture[str]) -> None:
    assert main([]) == 0
    out = capsys.readouterr().out
    for name in COMMANDS:
        assert name in out


def test_help_lists_every_command() -> None:
    text = build_parser().format_help()
    for name in ("port", "path", "git", "env", "boot"):
        assert name in text


def test_every_command_module_is_wired_in() -> None:
    """写过但忘了挂进 CLI 的子命令，这条会拦住。"""
    from desk_kit.commands import boot, env, git, path, port

    expected = {"port": port, "path": path, "git": git, "env": env, "boot": boot}
    assert set(COMMANDS) == set(expected)
    for name, module in expected.items():
        assert COMMANDS[name][0] is module, f"{name} 挂错了模块"


def test_each_command_runs() -> None:
    """每个子命令都能真的跑起来，不是只存在于 help 里。"""
    for name in COMMANDS:
        result = _run(name, "--help")
        assert result.returncode == 0, f"{name} --help 失败: {result.stderr}"


def test_unknown_command(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["nope"]) == 2
    err = capsys.readouterr().err
    assert "没有这个命令" in err


def test_subprocess_port_json_is_valid(tmp_path: Path) -> None:
    result = _run("port", "--json")
    assert result.returncode in (0, 1, 2)
    payload = json.loads(result.stdout)
    assert payload["command"] == "desk-kit port"
    assert isinstance(payload["findings"], list)


def test_subprocess_git_on_temp_repo(tmp_path: Path) -> None:
    result = _run("git", str(tmp_path), "--only", "size")
    assert result.returncode in (0, 1)
    assert "不是 git 仓库" in result.stdout or "没有发现问题" in result.stdout


def test_subprocess_boot_json(tmp_path: Path) -> None:
    result = _run("boot", str(tmp_path), "--json")
    payload = json.loads(result.stdout)
    assert payload["findings"][0]["kind"] == "no-marker"


def test_subprocess_env_json(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text("A=1\n", encoding="utf-8")
    result = _run("env", str(tmp_path), "--json")
    payload = json.loads(result.stdout)
    assert payload["command"] == "desk-kit env"


def test_subprocess_unknown_command_exit_code() -> None:
    assert _run("bogus").returncode == 2


def test_subcommand_help_exits_zero() -> None:
    for name in COMMANDS:
        result = _run(name, "--help")
        assert result.returncode == 0, f"{name} --help 挂了"
        assert "usage" in result.stdout.lower()
