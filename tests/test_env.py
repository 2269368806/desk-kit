"""env 子命令测试：解析、占位、泄漏检查、对照、hosts。"""

from __future__ import annotations

from pathlib import Path

import pytest

from desk_kit.commands import env
from desk_kit.util.output import Report


def _args(folder: Path, **kwargs: object) -> object:
    import argparse

    base = {
        "folder": folder, "port": [], "log": [], "log_lines": 2000,
        "emit_sample": False, "apply": False, "json": False,
    }
    base.update(kwargs)
    return argparse.Namespace(**base)


def test_parse_env_handles_quotes_and_comments() -> None:
    text = (
        "# 注释\n"
        "\n"
        "A=1\n"
        "export B=2\n"
        'C="有空格 的值"\n'
        "D='单引号'\n"
        "E=\n"
        "这行不是环境变量\n"
    )
    parsed = env.parse_env(text)
    assert parsed == {"A": "1", "B": "2", "C": "有空格 的值", "D": "单引号", "E": ""}


@pytest.mark.parametrize(
    ("key", "expected"),
    [
        ("DB_PASSWORD", "your-db-password"),
        ("API_TOKEN", "your-api-token"),
        ("DB_PORT", "5432"),
        ("SERVICE_URL", "https://example.com"),
        ("DB_USER", "your-name"),
        ("PROJECT_NAME", "my-project"),
        ("SOMETHING_ELSE", ""),
    ],
)
def test_placeholder_for(key: str, expected: str) -> None:
    assert env.placeholder_for(key) == expected


def test_make_sample_keeps_comments_and_order() -> None:
    original = "# 顶部注释\nA=1\n\n# 中间注释\nB=2\n"
    sample = env.make_sample({"A": "1", "B": "2"}, original)
    assert "# 顶部注释" in sample
    assert "# 中间注释" in sample
    assert sample.index("A=") < sample.index("B=")
    assert "1" not in sample.split("A=")[1].split("\n")[0]


def test_make_sample_keeps_empty_values_empty() -> None:
    original = "EMPTY=\nFULL=abc\n"
    sample = env.make_sample({"EMPTY": "", "FULL": "abc"}, original)
    assert "EMPTY=\n" in sample


def test_leak_detection_catches_real_value() -> None:
    real = {"DB_PASSWORD": "supersecret123"}
    sample = "DB_PASSWORD=supersecret123\n"
    assert env._leaks(sample, real) == ["DB_PASSWORD"]


def test_leak_detection_ignores_short_values() -> None:
    real = {"P": "abc"}
    assert env._leaks("P=abc\n", real) == []


def test_reports_missing_env_file(envdir: Path) -> None:
    (envdir / ".env").unlink()
    report, code = env.run(_args(envdir))
    assert code == 0
    kinds = {f.kind for f in report.findings}
    assert "no-env" in kinds


def test_reports_empty_keys(envdir: Path) -> None:
    report, _ = env.run(_args(envdir))
    missing = [f for f in report.findings if f.kind == "env-missing-keys"]
    assert missing
    assert "EMPTY_KEY" in missing[0].detail
    assert "NEW_KEY" in missing[0].detail


def test_reports_extra_keys(envdir: Path) -> None:
    (envdir / ".env").write_text("DB_HOST=h\nDB_PASSWORD=p\nOTHERSECRET=v\n",
                                 encoding="utf-8")
    report, _ = env.run(_args(envdir))
    extra = [f for f in report.findings if f.kind == "env-extra-keys"]
    assert extra and "OTHERSECRET" in extra[0].detail


def test_emit_sample_dry_run_writes_nothing(envdir: Path) -> None:
    target = envdir / ".env.example"
    before = target.read_text(encoding="utf-8")
    report, _ = env.run(_args(envdir, emit_sample=True))
    assert report.changed == []
    assert target.read_text(encoding="utf-8") == before


def test_emit_sample_apply_writes_and_strips_secrets(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text(
        "DB_PASSWORD=realsecret999\nAPI_TOKEN=tok_live_abc\nPORT=8080\n",
        encoding="utf-8",
    )
    report, _ = env.run(_args(tmp_path, emit_sample=True, apply=True))
    target = tmp_path / ".env.example"
    assert target.is_file()
    body = target.read_text(encoding="utf-8")
    assert "realsecret999" not in body
    assert "tok_live_abc" not in body
    assert "DB_PASSWORD=" in body
    assert report.applied is True


def test_emit_sample_refuses_when_value_leaks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / ".env").write_text("WEIRD=your-password\n", encoding="utf-8")
    # 占位算出来的值恰好等于原值，这条模拟最坏情况
    monkeypatch.setattr(env, "placeholder_for", lambda key: "your-password")
    report, _ = env.run(_args(tmp_path, emit_sample=True, apply=True))
    kinds = {f.kind for f in report.findings}
    assert "leak-risk" in kinds
    assert not (tmp_path / ".env.example").exists()


def test_missing_folder_returns_error(tmp_path: Path) -> None:
    report, code = env.run(_args(tmp_path / "nope"))
    assert code == 2
    assert report.findings[0].kind == "no-folder"


def test_port_check_flags_taken_port(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from desk_kit.platform import Listener

    monkeypatch.setattr(env, "port_owner",
                        lambda p: Listener(port=p, address="0.0.0.0", pid=42,
                                           process="node"))
    report, _ = env.run(_args(tmp_path, port=[3000]))
    hit = [f for f in report.findings if f.kind == "port-taken"]
    assert hit and hit[0].extra["pid"] == 42


def test_log_check_flags_big_file(tmp_path: Path) -> None:
    log = tmp_path / "app.log"
    log.write_text("x\n" * 500, encoding="utf-8")
    report, _ = env.run(_args(tmp_path, log=[log], log_lines=100))
    hit = [f for f in report.findings if f.kind == "log-too-big"]
    assert hit and hit[0].extra["lines"] == 500


def test_log_check_missing_file(tmp_path: Path) -> None:
    report, _ = env.run(_args(tmp_path, log=[tmp_path / "gone.log"]))
    assert any(f.kind == "missing-file" for f in report.findings)


def test_hosts_conflict_detected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    hosts = tmp_path / "hosts"
    hosts.write_text(
        "127.0.0.1  example.test\n"
        "10.0.0.5   example.test\n"
        "127.0.0.1  once.test\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(env, "default_hosts_file", lambda: hosts)
    findings = env._check_hosts()
    assert len(findings) == 1
    assert findings[0].extra["name"] == "example.test"


def test_hosts_same_ip_twice_is_not_conflict(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    hosts = tmp_path / "hosts"
    hosts.write_text("127.0.0.1 a.test\n127.0.0.1 a.test\n", encoding="utf-8")
    monkeypatch.setattr(env, "default_hosts_file", lambda: hosts)
    assert env._check_hosts() == []


def test_report_target_is_the_folder(tmp_path: Path) -> None:
    report, _ = env.run(_args(tmp_path))
    assert isinstance(report, Report)
    assert report.target == str(tmp_path.resolve())
