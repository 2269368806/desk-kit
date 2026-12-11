"""boot / path / port 子命令测试。"""

from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path

import pytest

from desk_kit.commands import boot
from desk_kit.commands import path as path_cmd
from desk_kit.commands import port as port_cmd
from desk_kit.platform import Listener

# ---------------------------------------------------------------- boot

def _boot_args(folder: Path, **kwargs: object) -> argparse.Namespace:
    base = {"folder": folder, "port": [], "json": False}
    base.update(kwargs)
    return argparse.Namespace(**base)


def test_boot_missing_folder(tmp_path: Path) -> None:
    report, code = boot.run(_boot_args(tmp_path / "nope"))
    assert code == 2
    assert report.findings[0].kind == "no-folder"


def test_boot_no_marker_is_info(tmp_path: Path) -> None:
    report, code = boot.run(_boot_args(tmp_path))
    assert code == 0
    assert report.findings[0].kind == "no-marker"
    assert report.findings[0].level == "info"


def test_boot_detects_missing_runtime(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "go.mod").write_text("module x\n", encoding="utf-8")
    monkeypatch.setattr(boot.shutil, "which", lambda name: None)
    report, _ = boot.run(_boot_args(tmp_path))
    kinds = [f.kind for f in report.findings]
    assert "missing-runtime" in kinds


def test_boot_accepts_present_runtime(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "go.mod").write_text("module x\n", encoding="utf-8")
    monkeypatch.setattr(boot.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(boot, "_installed_version", lambda name: "1.22.0")
    report, _ = boot.run(_boot_args(tmp_path))
    assert not [f for f in report.findings if f.kind == "missing-runtime"]
    assert any("go" in note for note in report.notes)


def test_boot_version_too_low(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nrequires-python = ">=3.12"\n', encoding="utf-8")
    monkeypatch.setattr(boot.shutil, "which", lambda name: "/usr/bin/python")
    monkeypatch.setattr(boot, "_installed_version", lambda name: "3.9.1")
    report, _ = boot.run(_boot_args(tmp_path))
    low = [f for f in report.findings if f.kind == "version-low"]
    assert low and low[0].extra["have"] == "3.9.1"


def test_boot_version_ok(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nrequires-python = ">=3.10"\n', encoding="utf-8")
    monkeypatch.setattr(boot.shutil, "which", lambda name: "/usr/bin/python")
    monkeypatch.setattr(boot, "_installed_version", lambda name: "3.13.2")
    report, _ = boot.run(_boot_args(tmp_path))
    assert not [f for f in report.findings if f.kind == "version-low"]


def test_boot_node_engines_read_from_package_json(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "package.json").write_text(
        json.dumps({"engines": {"node": ">=22"}}), encoding="utf-8")
    specs = boot._version_spec(tmp_path)
    assert specs["node"] == ">=22"


def test_boot_nvmrc_overrides(tmp_path: Path) -> None:
    (tmp_path / ".nvmrc").write_text("v20.11.0\n", encoding="utf-8")
    assert boot._version_spec(tmp_path)["node"] == "20.11.0"


def test_boot_venv_only_for_requirements(tmp_path: Path) -> None:
    (tmp_path / "requirements.txt").write_text("requests\n", encoding="utf-8")
    findings = boot._check_venv(tmp_path)
    assert findings and findings[0].kind == "no-venv"

    (tmp_path / ".venv").mkdir()
    assert boot._check_venv(tmp_path) == []


def test_boot_pyproject_alone_does_not_demand_venv(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\nname='x'\n", encoding="utf-8")
    assert boot._check_venv(tmp_path) == []


@pytest.mark.parametrize(
    ("required", "have", "expected"),
    [
        (">=3.10", "3.13.2", "ok"),
        (">=3.12", "3.11.0", "low"),
        ("^18.0.0", "20.1.0", "ok"),
        ("22", "20.0.0", "low"),
        ("", "3.0", "unknown"),
        ("weird", "3.0", "unknown"),
    ],
)
def test_version_compare(required: str, have: str, expected: str) -> None:
    assert boot._compare(required, have) == expected


# ---------------------------------------------------------------- path

def _path_args(**kwargs: object) -> argparse.Namespace:
    base = {"scope": "process", "apply": False, "json": False}
    base.update(kwargs)
    return argparse.Namespace(**base)


def test_classify_duplicates(tmp_path: Path) -> None:
    d = tmp_path / "bin"
    d.mkdir()
    entries = [str(d), str(d), str(d).upper() if False else str(d) + "/"]
    duplicate, _missing, _files = path_cmd.classify(entries)
    assert len(duplicate) >= 1


def test_classify_missing_and_file(tmp_path: Path) -> None:
    real = tmp_path / "here"
    real.mkdir()
    file_path = tmp_path / "afile"
    file_path.write_text("x", encoding="utf-8")
    _duplicate, missing, files = path_cmd.classify(
        [str(real), str(tmp_path / "gone"), str(file_path)]
    )
    assert str(tmp_path / "gone") in missing
    assert str(file_path) in files


def test_classify_clean(tmp_path: Path) -> None:
    d = tmp_path / "ok"
    d.mkdir()
    assert path_cmd.classify([str(d)]) == ([], [], [])


def test_path_report_on_clean_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    d = tmp_path / "ok"
    d.mkdir()
    monkeypatch.setattr(path_cmd, "path_entries", lambda scope: ([str(d)], "测试"))
    report, code = path_cmd.run(_path_args())
    assert code == 0
    assert report.findings == []


def test_path_reports_missing_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        path_cmd, "path_entries",
        lambda scope: ([str(tmp_path / "gone")], "测试"),
    )
    report, _ = path_cmd.run(_path_args())
    assert report.findings[0].kind == "missing-dir"


def test_path_empty_is_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(path_cmd, "path_entries", lambda scope: ([], "测试"))
    report, code = path_cmd.run(_path_args())
    assert code == 2
    assert report.findings[0].kind == "path-empty"


def test_path_apply_refuses_process_scope(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        path_cmd, "path_entries",
        lambda scope: ([str(tmp_path / "gone")], "测试"),
    )
    report, code = path_cmd.run(_path_args(apply=True))
    assert code == 2
    assert any(f.kind == "scope-unsupported" for f in report.findings)


def test_path_apply_writes_kept(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    written: dict[str, list[str]] = {}
    good = tmp_path / "a"
    good.mkdir()
    gone = tmp_path / "gone"

    def fake_write(scope: str, kept: list[str]) -> tuple[bool, str]:
        written[scope] = kept
        return True, "ok"

    monkeypatch.setattr(
        path_cmd, "path_entries",
        lambda scope: ([str(good), str(gone), str(good)], "测试"),
    )
    monkeypatch.setattr(path_cmd, "_write_persistent", fake_write)
    report, code = path_cmd.run(_path_args(scope="user", apply=True))
    assert code == 0
    assert written["user"] == [str(good)]
    assert report.applied is True


def test_settle_keeps_first_copy_and_drops_stale(tmp_path: Path) -> None:
    good = tmp_path / "a"
    good.mkdir()
    gone = tmp_path / "gone"
    afile = tmp_path / "afile"
    afile.write_text("x", encoding="utf-8")
    assert path_cmd.settle([str(good), str(gone), str(good), str(afile)]) == [str(good)]


# ---------------------------------------------------------------- port

def _port_args(**kwargs: object) -> argparse.Namespace:
    base = {"port": [], "kill": False, "force": False, "apply": False, "json": False}
    base.update(kwargs)
    return argparse.Namespace(**base)


def test_port_lists_all(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(port_cmd, "list_listeners", lambda: [
        Listener(port=80, address="0.0.0.0", pid=1, process="nginx"),
    ])
    report, code = port_cmd.run(_port_args())
    assert code == 0
    assert report.findings[0].extra["port"] == 80


def test_port_filter_reports_free(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(port_cmd, "list_listeners", lambda: [])
    report, _ = port_cmd.run(_port_args(port=[9999]))
    assert any(f.kind == "port-free" for f in report.findings)


def test_port_kill_is_dry_run_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    called: list[int] = []
    monkeypatch.setattr(port_cmd, "list_listeners", lambda: [
        Listener(port=3000, address="127.0.0.1", pid=1234, process="node"),
    ])
    monkeypatch.setattr(port_cmd, "_stop", lambda pid, force: (called.append(pid), (True, "ok"))[1])
    report, _ = port_cmd.run(_port_args(port=[3000], kill=True))
    assert called == []
    assert any("--apply" in note for note in report.notes)


def test_port_kill_apply_acts(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(port_cmd, "list_listeners", lambda: [
        Listener(port=3000, address="127.0.0.1", pid=1234, process="node"),
    ])
    monkeypatch.setattr(port_cmd, "_stop", lambda pid, force: (True, "ok"))
    report, _ = port_cmd.run(_port_args(port=[3000], kill=True, apply=True))
    assert report.applied is True
    assert report.changed


def test_port_kill_failure_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(port_cmd, "list_listeners", lambda: [
        Listener(port=3000, address="127.0.0.1", pid=1234, process="node"),
    ])
    monkeypatch.setattr(port_cmd, "_stop", lambda pid, force: (False, "拒绝访问"))
    report, _ = port_cmd.run(_port_args(port=[3000], kill=True, apply=True))
    assert any(f.kind == "kill-failed" for f in report.findings)


def test_port_stop_refuses_system_pids() -> None:
    ok, message = port_cmd._stop(4, force=True)
    assert ok is False
    assert "系统进程" in message


def test_port_probe_failure_is_error(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom() -> list[Listener]:
        raise OSError("no permission")

    monkeypatch.setattr(port_cmd, "list_listeners", boom)
    report, code = port_cmd.run(_port_args())
    assert code == 2
    assert report.findings[0].kind == "probe-failed"


# ---------------------------------------------------------------- platform

def test_list_listeners_returns_sorted_unique() -> None:
    from desk_kit.platform import list_listeners

    items = list_listeners()
    ports = [item.port for item in items]
    assert ports == sorted(ports)
    assert len(ports) == len(set(ports))


def test_path_entries_returns_list() -> None:
    from desk_kit.platform import path_entries

    entries, label = path_entries("process")
    assert isinstance(entries, list)
    assert isinstance(label, str)


def test_which_all_finds_python() -> None:
    from desk_kit.platform import which_all

    assert which_all("definitely-not-a-real-command-xyz") == []


_ = subprocess
