"""共享的测试夹具：临时目录、假仓库、假环境变量。"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any

import pytest


@pytest.fixture()
def tmp_repo(tmp_path: Path) -> Path:
    """一个真的 git 仓库，带一次提交。没有 git 就退化成普通目录。"""
    try:
        subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True,
                       capture_output=True)
        subprocess.run(["git", "config", "user.email", "t@example.com"],
                       cwd=tmp_path, check=True, capture_output=True)
        subprocess.run(["git", "config", "user.name", "t"],
                       cwd=tmp_path, check=True, capture_output=True)
        subprocess.run(["git", "config", "commit.gpgsign", "false"],
                       cwd=tmp_path, check=True, capture_output=True)
    except (OSError, subprocess.SubprocessError):
        pytest.skip("这台机器上没有 git")
    return tmp_path


def commit(repo: Path, message: str = "init") -> None:
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-q", "-m", message], cwd=repo,
                   check=True, capture_output=True)


@pytest.fixture()
def envdir(tmp_path: Path) -> Path:
    """一个带 .env 和 .env.example 的目录。"""
    (tmp_path / ".env").write_text(
        "DB_HOST=localhost\n"
        "DB_PASSWORD=supersecret123\n"
        "API_TOKEN=tok_abcdefg\n"
        "EMPTY_KEY=\n",
        encoding="utf-8",
    )
    (tmp_path / ".env.example").write_text(
        "# 复制成 .env 再填\n"
        "DB_HOST=127.0.0.1\n"
        "DB_PASSWORD=your-password\n"
        "API_TOKEN=your-token\n"
        "EMPTY_KEY=\n"
        "NEW_KEY=example\n",
        encoding="utf-8",
    )
    return tmp_path


@pytest.fixture()
def clean_env(monkeypatch: pytest.MonkeyPatch) -> Any:
    """把 PATH 换成可控值，免得测试依赖跑测试的机器。"""
    def _set(entries: list[str]) -> None:
        sep = ";" if os.name == "nt" else ":"
        monkeypatch.setenv("PATH", sep.join(entries))
    return _set
