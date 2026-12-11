"""输出层测试：折行、退出码、JSON 结构。"""

from __future__ import annotations

import json

from desk_kit import EXIT_ERROR, EXIT_FOUND, EXIT_OK
from desk_kit.util.output import Finding, Report, emit, render_json, render_text


def _report(**kwargs: object) -> Report:
    report = Report(command="desk-kit test")
    for key, value in kwargs.items():
        setattr(report, key, value)
    return report


def test_clean_report_says_so_and_hedges() -> None:
    text = render_text(_report())
    assert "没有发现问题" in text
    assert "不代表一定没问题" in text


def test_findings_grouped_by_level() -> None:
    report = _report()
    report.add(Finding(kind="a", level="error", detail="必须修的"))
    report.add(Finding(kind="b", level="warn", detail="该修的"))
    report.add(Finding(kind="c", level="info", detail="顺带的"))
    text = render_text(report)
    assert text.index("必须处理") < text.index("建议处理") < text.index("顺带一提")


def test_fix_section_only_lists_fixable() -> None:
    report = _report()
    report.add(Finding(kind="a", detail="能修的问题", fix="这样修"))
    report.add(Finding(kind="b", detail="不能修的问题"))
    text = render_text(report)
    assert "怎么修" in text
    tail = text.split("怎么修")[1]
    assert "这样修" in tail
    # 修法段落只带可修的那条，不能把不能修的也拖进来
    assert "能修的问题" in tail
    assert "不能修的问题" not in tail


def test_dry_run_footer_differs_from_applied() -> None:
    report = _report()
    report.add(Finding(kind="a", detail="x", fix="y"))
    assert "没有改动任何东西" in render_text(report)

    report.applied = True
    report.changed = ["a.txt"]
    applied = render_text(report)
    assert "已改 1 处" in applied
    assert "a.txt" in applied


def test_json_round_trip() -> None:
    report = _report()
    report.add(Finding(kind="k", level="warn", detail="d",
                       fix="f", extra={"n": 1}))
    payload = json.loads(render_json(report))
    assert payload["status"] == "warn"
    assert payload["findings"][0]["extra"] == {"n": 1}
    assert payload["findings"][0]["fix"] == "f"


def test_json_omits_empty_fix_and_extra() -> None:
    report = _report()
    report.add(Finding(kind="k", detail="d"))
    entry = json.loads(render_json(report))["findings"][0]
    assert "fix" not in entry
    assert "extra" not in entry


def test_worst_level_prefers_error() -> None:
    report = _report()
    report.add(Finding(kind="a", level="info", detail="a"))
    report.add(Finding(kind="b", level="error", detail="b"))
    assert report.worst == "error"


def test_emit_exit_codes(capsys: object) -> None:
    clean = _report()
    assert emit(clean, as_json=False) == EXIT_OK

    warned = _report()
    warned.add(Finding(kind="a", level="warn", detail="a"))
    assert emit(warned, as_json=False) == EXIT_FOUND

    broke = _report()
    broke.add(Finding(kind="a", level="error", detail="a"))
    assert emit(broke, as_json=True) == EXIT_ERROR


def test_long_detail_wraps_without_losing_text() -> None:
    report = _report()
    detail = "很长的一句话" * 20
    report.add(Finding(kind="x", detail=detail))
    text = render_text(report, width=40)
    assert "很长的一句话" in text
    assert max(len(line) for line in text.splitlines()) < 120
