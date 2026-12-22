"""跨平台层测试。

本机只能跑一个平台的分支，其余用桩数据覆盖逻辑。
这三个函数写错的代价是"换台机器就废"，所以必须每一条都测到。
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from desk_kit import platform as plat

# ---------------------------------------------------------------- 归一

def test_listener_label_with_process() -> None:
    item = plat.Listener(port=1, address="0.0.0.0", pid=2, process="node")
    assert item.label == "node (pid 2)"


def test_listener_label_without_process() -> None:
    item = plat.Listener(port=1, address="0.0.0.0", pid=2)
    assert "未知进程" in item.label


def test_which_all_returns_empty_for_unknown() -> None:
    assert plat.which_all("zzz-not-a-real-binary-zzz") == []


# ---------------------------------------------------------------- PATH 解析

def test_split_windows_vs_posix(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(plat, "SYSTEM", "Windows")
    assert plat._split(r"C:\a;D:\b") == [r"C:\a", r"D:\b"]
    monkeypatch.setattr(plat, "SYSTEM", "Linux")
    assert plat._split("/a:/b") == ["/a", "/b"]


@pytest.mark.parametrize(("system", "sep"), [("Windows", ";"), ("Linux", ":"), ("Darwin", ":")])
def test_split_strips_quotes_and_blanks(
    monkeypatch: pytest.MonkeyPatch, system: str, sep: str,
) -> None:
    monkeypatch.setattr(plat, "SYSTEM", system)
    assert plat._split(f'"/a"{sep}{sep}"/b c"') == ["/a", "/b c"]


def test_path_entries_process(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    entries, label = plat.path_entries("process")
    assert label == "当前进程"
    assert entries == [str(tmp_path)]


def test_path_entries_user_on_posix(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(plat, "SYSTEM", "Linux")
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    (tmp_path / ".zshrc").write_text(
        'export PATH="$HOME/bin:/usr/local/bin:$PATH"\n', encoding="utf-8")
    entries, label = plat.path_entries("user")
    assert "用户级" in label
    # $PATH 这种变量引用不该被当成真实目录
    assert all(not item.startswith("$") for item in entries)


def test_path_entries_user_posix_no_rc(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(plat, "SYSTEM", "Linux")
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    entries, label = plat.path_entries("user")
    assert entries == []
    assert "没找到" in label


def test_path_from_shell_rc_expands_home(tmp_path: Path) -> None:
    rc = tmp_path / ".profile"
    rc.write_text("PATH=~/bin:/usr/bin\n", encoding="utf-8")
    entries = plat._path_from_shell_rc(rc)
    assert str(Path.home()) + "/bin" in entries


def test_path_from_shell_rc_ignores_other_lines(tmp_path: Path) -> None:
    rc = tmp_path / ".profile"
    rc.write_text("export LANG=C\nalias ll='ls -l'\n", encoding="utf-8")
    assert plat._path_from_shell_rc(rc) == []


def test_path_from_shell_rc_missing_file(tmp_path: Path) -> None:
    assert plat._path_from_shell_rc(tmp_path / "nope") == []


@pytest.mark.skipif(plat.SYSTEM != "Windows", reason="只在 Windows 上读注册表")
def test_windows_persistent_path_user(monkeypatch: pytest.MonkeyPatch) -> None:
    import winreg
    from contextlib import nullcontext

    # 用户可能没有配置单独的 PATH，测试使用固定数据。
    def open_key(hive: int, sub: str) -> nullcontext[str]:
        assert hive == winreg.HKEY_CURRENT_USER
        assert sub == "Environment"
        return nullcontext("user-env")

    def read_value(key: str, name: str) -> tuple[str, int]:
        assert (key, name) == ("user-env", "Path")
        return r"C:\tools;D:\bin", winreg.REG_SZ

    monkeypatch.setattr(winreg, "OpenKey", open_key)
    monkeypatch.setattr(winreg, "QueryValueEx", read_value)
    entries, label = plat._windows_persistent_path("user")
    assert label == "用户级"
    assert entries == [r"C:\tools", r"D:\bin"]


# ---------------------------------------------------------------- 端口枚举

def test_windows_listeners_shape(monkeypatch: pytest.MonkeyPatch) -> None:
    if plat.SYSTEM != "Windows":
        pytest.skip("只在 Windows 上跑")
    rows = plat._windows_listeners()
    assert all(isinstance(r, tuple) and len(r) == 3 for r in rows)
    assert all(0 < r[1] < 65536 for r in rows)


def test_windows_process_name_handles_missing() -> None:
    if plat.SYSTEM != "Windows":
        pytest.skip("只在 Windows 上跑")
    assert plat._windows_process_name(0) == ""
    assert plat._windows_process_name(999999) == ""


def test_linux_listeners_parses_proc(monkeypatch: pytest.MonkeyPatch) -> None:
    # 端口 8080 = 0x1F90，0100007F 是小端序的 127.0.0.1
    fake_tcp = (
        "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode\n"
        "   0: 0100007F:1F90 00000000:0000 0A 00000000:00000000 00:00000000 00000000  1000        0 12345 1\n"
        "   1: 0100007F:0050 00000000:0000 01 00000000:00000000 00:00000000 00000000  1000        0 99999 1\n"
    )

    def fake_read(self: Path, *args: object, **kwargs: object) -> str:
        as_posix = self.as_posix()
        if as_posix.endswith("/proc/net/tcp"):
            return fake_tcp
        raise OSError("no such table")

    monkeypatch.setattr(Path, "read_text", fake_read)
    monkeypatch.setattr(plat, "_linux_inode_to_pid", lambda inode: 4242)
    rows = plat._linux_listeners()
    # 只认 LISTEN 那一行，非监听状态要跳过
    assert rows == [("127.0.0.1", 8080, 4242)]


def test_linux_listeners_reads_tcp6(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_tcp6 = (
        "  sl  local_address                          remote_address                        st\n"
        "   0: 00000000000000000000000000000000:0016 00000000000000000000000000000000:0000 0A"
        " 00000000:00000000 00:00000000 00000000  0 0 777 1\n"
    )

    def fake_read(self: Path, *args: object, **kwargs: object) -> str:
        if self.as_posix().endswith("/proc/net/tcp6"):
            return fake_tcp6
        raise OSError("no such table")

    monkeypatch.setattr(Path, "read_text", fake_read)
    monkeypatch.setattr(plat, "_linux_inode_to_pid", lambda inode: 7)
    rows = plat._linux_listeners()
    assert rows == [("::", 22, 7)]


def test_linux_process_name(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(Path, "read_text", lambda self, *a, **k: "python3\n")
    assert plat._linux_process_name(123) == "python3"


def test_linux_process_name_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(self: Path, *a: object, **k: object) -> str:
        raise OSError("gone")

    monkeypatch.setattr(Path, "read_text", boom)
    assert plat._linux_process_name(123) == ""
    assert plat._linux_process_name(0) == ""


def test_macos_listeners_without_lsof(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(plat.shutil, "which", lambda name: None)
    assert plat._macos_listeners() == []


def test_macos_listeners_parses_lsof(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeResult:
        stdout = "p123\nn127.0.0.1:3000\np456\nn*:8080\n"

    monkeypatch.setattr(plat.shutil, "which", lambda name: "/usr/sbin/lsof")
    monkeypatch.setattr(plat.subprocess, "run", lambda *a, **k: FakeResult())
    rows = plat._macos_listeners()
    assert ("127.0.0.1", 3000, 123) in rows
    assert ("*", 8080, 456) in rows


def test_macos_listeners_survives_subprocess_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(plat.shutil, "which", lambda name: "/usr/sbin/lsof")

    def boom(*a: object, **k: object) -> None:
        raise subprocess.SubprocessError("timeout")

    monkeypatch.setattr(plat.subprocess, "run", boom)
    assert plat._macos_listeners() == []


def test_unknown_platform_returns_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(plat, "SYSTEM", "Plan9")
    assert plat.list_listeners() == []


def test_port_owner_finds_match(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(plat, "list_listeners", lambda: [
        plat.Listener(port=22, address="0.0.0.0", pid=1, process="sshd"),
    ])
    found = plat.port_owner(22)
    assert found is not None and found.process == "sshd"
    assert plat.port_owner(23) is None


# ---------------------------------------------------------------- hosts 与权限

def test_default_hosts_file_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(plat, "SYSTEM", "Windows")
    monkeypatch.setenv("SystemRoot", r"C:\Windows")
    assert str(plat.default_hosts_file()).endswith("etc\\hosts") or \
        str(plat.default_hosts_file()).endswith("etc/hosts")


def test_default_hosts_file_posix(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(plat, "SYSTEM", "Linux")
    assert plat.default_hosts_file() == Path("/etc/hosts")


def test_can_write_existing(tmp_path: Path) -> None:
    target = tmp_path / "a.txt"
    target.write_text("x", encoding="utf-8")
    assert plat.can_write(target) is True


def test_can_write_via_parent(tmp_path: Path) -> None:
    assert plat.can_write(tmp_path / "not-yet.txt") is True


def test_windows_persistent_path_import_error(monkeypatch: pytest.MonkeyPatch) -> None:
    import builtins

    real_import = builtins.__import__

    def fake_import(name: str, *args: object, **kwargs: object) -> object:
        if name == "winreg":
            raise ImportError("not on this platform")
        return real_import(name, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(builtins, "__import__", fake_import)
    entries, label = plat._windows_persistent_path("user")
    assert entries == []
    assert "读不到" in label


_ = os
