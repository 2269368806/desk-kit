"""输出层：一个结果对象，两种渲染方式。

所有子命令都用 Finding 描述发现的问题，然后交给 render 决定
是给人看还是给程序看。这样人读的是带缩进的清单，脚本拿的是 JSON，
两者不会因为改文案而互相打架。
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass, field
from typing import Any


@dataclass
class Finding:
    """一条发现。level 决定它在输出里的位置，不改退出码。"""

    kind: str          # 短标签，比如 "missing-dir"、"port-taken"
    detail: str        # 一句话说清是什么
    fix: str = ""      # 能修的话，怎么修；不能修就留空
    level: str = "warn"  # info / warn / error
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "kind": self.kind,
            "level": self.level,
            "detail": self.detail,
        }
        if self.fix:
            out["fix"] = self.fix
        if self.extra:
            out["extra"] = self.extra
        return out


@dataclass
class Report:
    """一次命令的完整结果。"""

    command: str
    target: str = ""
    findings: list[Finding] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    applied: bool = False
    changed: list[str] = field(default_factory=list)

    def add(self, finding: Finding) -> None:
        self.findings.append(finding)

    @property
    def worst(self) -> str:
        for level in ("error", "warn", "info"):
            if any(f.level == level for f in self.findings):
                return level
        return "clean"

    @property
    def has_problems(self) -> bool:
        return bool(self.findings)

    def to_dict(self) -> dict[str, Any]:
        return {
            "command": self.command,
            "target": self.target,
            "status": self.worst,
            "applied": self.applied,
            "changed": self.changed,
            "notes": self.notes,
            "findings": [f.to_dict() for f in self.findings],
        }


def _wrap(text: str, width: int, indent: str) -> list[str]:
    """按宽度折行，中文按两格算。不引入 textwrap 是因为它对宽字符不友好。"""
    lines: list[str] = []
    current = ""
    current_width = 0
    for char in text:
        char_width = 2 if ord(char) > 0x2E80 else 1
        if current_width + char_width > width and current:
            lines.append(current)
            current = ""
            current_width = 0
        current += char
        current_width += char_width
    if current:
        lines.append(current)
    return [indent + line for line in lines] if lines else []


def render_text(report: Report, *, width: int | None = None) -> str:
    """给人看的版本。结论先行，问题按 level 排，动作放最后。"""
    width = width or _term_width()
    body_width = max(40, width - 2)
    out: list[str] = []

    head = f"{report.command}"
    if report.target:
        head += f"  ·  {report.target}"
    out.append(head)
    out.append("")

    for note in report.notes:
        out.append(f"  {note}")
    if report.notes:
        out.append("")

    if not report.findings:
        out.append("  没有发现问题。")
        out.append("")
        out.append("  这不代表一定没问题，只代表这几项检查通过了。")
        return "\n".join(out) + "\n"

    errors = [f for f in report.findings if f.level == "error"]
    warns = [f for f in report.findings if f.level == "warn"]
    infos = [f for f in report.findings if f.level == "info"]

    for group, label in ((errors, "必须处理"), (warns, "建议处理"), (infos, "顺带一提")):
        if not group:
            continue
        out.append(f"  {label}  ({len(group)})")
        for finding in group:
            out.extend(_wrap(finding.detail, body_width, "    "))
            if finding.kind:
                out.append(f"       [{finding.kind}]")
        out.append("")

    fixable = [f for f in report.findings if f.fix]
    if fixable:
        out.append("  怎么修")
        for finding in fixable:
            out.extend(_wrap(finding.detail, body_width, "    · "))
            out.extend(_wrap(finding.fix, body_width, "      "))
        out.append("")

    if report.applied:
        if report.changed:
            out.append(f"  已改 {len(report.changed)} 处：")
            for name in report.changed:
                out.append(f"    - {name}")
        else:
            out.append("  加了 --apply，但没有需要改的。")
    else:
        out.append("  没有改动任何东西。确认上面的内容后，加 --apply 再跑一次。")
    return "\n".join(out) + "\n"


def render_json(report: Report) -> str:
    return json.dumps(report.to_dict(), ensure_ascii=False, indent=2)


def _term_width() -> int:
    try:
        return shutil_terminal_size()
    except OSError:
        return 80


def shutil_terminal_size() -> int:
    import shutil

    return shutil.get_terminal_size((80, 24)).columns


def emit(report: Report, *, as_json: bool) -> int:
    """打印结果并返回退出码。所有子命令最后都走这里。"""
    from desk_kit import EXIT_ERROR, EXIT_FOUND, EXIT_OK

    if as_json:
        print(render_json(report))
    else:
        print(render_text(report), end="")
    if any(f.level == "error" for f in report.findings):
        return EXIT_ERROR
    return EXIT_FOUND if report.has_problems else EXIT_OK


def reconfigure_stdout() -> None:
    """Windows 控制台默认不是 UTF-8，中文会变问号。能改就改。"""
    import contextlib

    for stream in (sys.stdout, sys.stderr):
        with contextlib.suppress(AttributeError, OSError, ValueError):
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]


__all__ = [
    "Finding",
    "Report",
    "emit",
    "reconfigure_stdout",
    "render_json",
    "render_text",
]

_ = os  # 保留，便于将来加颜色开关时读环境变量
