"""path：PATH 里哪几条是废的。

旧版只能看 Windows 注册表，换台 Mac 就 ImportError。
现在三平台都能读，而且能 --apply 把废条目摘掉。
摘之前一定先备份，改动只发生在你指定的那一层。
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from desk_kit import EXIT_ERROR, EXIT_OK
from desk_kit.platform import SYSTEM, path_entries
from desk_kit.util.output import Finding, Report, emit


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="desk-kit path",
        description="看 PATH 里哪些重复、哪些目录已经不在了。默认只看。",
    )
    parser.add_argument(
        "--scope", choices=["process", "user", "machine"], default="process",
        help="看哪一层的 PATH，默认当前进程",
    )
    parser.add_argument("--apply", action="store_true",
                        help="把废条目从持久层摘掉（process 层不支持）")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    return parser


def classify(entries: list[str]) -> tuple[list[str], list[str], list[str]]:
    """拆成 (重复, 不存在, 指向文件)。按平台规则比较大小写。"""
    seen: dict[str, str] = {}
    duplicate: list[str] = []
    missing: list[str] = []
    files: list[str] = []

    for entry in entries:
        expanded = os.path.expandvars(os.path.expanduser(entry))
        key = os.path.normcase(os.path.normpath(expanded))
        if key in seen:
            duplicate.append(entry)
            continue
        seen[key] = entry
        path = Path(expanded)
        if path.is_file():
            files.append(entry)
        elif not path.is_dir():
            missing.append(entry)
    return duplicate, missing, files


def settle(entries: list[str]) -> list[str]:
    """算摘完之后 PATH 该长什么样。

    同一路径出现多次只留第一次，废条目整条丢掉。
    不能拿 set 按值删——那样会把重复项原本的那一份也一起删掉。
    """
    seen: set[str] = set()
    kept: list[str] = []
    for entry in entries:
        expanded = os.path.expandvars(os.path.expanduser(entry))
        key = os.path.normcase(os.path.normpath(expanded))
        if key in seen:
            continue
        seen.add(key)
        path = Path(expanded)
        if path.is_file() or not path.is_dir():
            continue
        kept.append(entry)
    return kept


def run(args: argparse.Namespace) -> tuple[Report, int]:
    report = Report(command="desk-kit path")
    entries, label = path_entries(args.scope)
    report.target = label

    if not entries:
        report.add(Finding(kind="path-empty", level="error",
                           detail=f"{label} PATH 是空的或者读不到。"))
        return report, EXIT_ERROR

    duplicate, missing, files = classify(entries)
    report.notes.append(f"{label} PATH 共 {len(entries)} 条。")

    for item in duplicate:
        report.add(Finding(
            kind="duplicate", level="warn",
            detail=f"重复，排在后面的不会再生效：{item}",
            fix="摘掉靠后的那几条就行，效果不变。",
        ))
    for item in missing:
        report.add(Finding(
            kind="missing-dir", level="warn",
            detail=f"目录已经不在了：{item}",
            fix="删掉不会影响什么，除非你打算把它重建。",
        ))
    for item in files:
        report.add(Finding(
            kind="not-a-dir", level="warn",
            detail=f"这条指向文件，不是目录：{item}",
            fix="PATH 只认目录，这一条等于没用。",
        ))

    if not report.findings:
        return report, EXIT_OK

    if not args.apply:
        report.notes.append(
            f"要摘掉 {len(duplicate) + len(missing) + len(files)} 条，"
            "加 --apply 才会写回。"
        )
        return report, EXIT_OK

    if args.scope == "process":
        report.add(Finding(
            kind="scope-unsupported", level="error",
            detail="当前进程的 PATH 改了只对这一次有效，没意义。换 --scope user 或 machine。",
        ))
        return report, EXIT_ERROR

    kept = settle(entries)
    ok, message = _write_persistent(args.scope, kept)
    report.applied = True
    if ok:
        report.changed.append(f"{label} PATH 从 {len(entries)} 条减到 {len(kept)} 条")
        report.notes.append(message)
    else:
        report.add(Finding(kind="write-failed", level="error", detail=message))
        return report, EXIT_ERROR
    return report, EXIT_OK


def _write_persistent(scope: str, kept: list[str]) -> tuple[bool, str]:
    if SYSTEM == "Windows":
        return _write_windows_registry(scope, kept)
    return False, "非 Windows 平台暂不支持自动写回，请手动编辑 shell 配置。"


def _write_windows_registry(scope: str, kept: list[str]) -> tuple[bool, str]:
    if sys.platform != "win32":
        return False, "没有 winreg，不是 Windows"
    try:
        import winreg
    except ImportError:
        return False, "没有 winreg，不是 Windows"

    hive = winreg.HKEY_CURRENT_USER if scope == "user" else winreg.HKEY_LOCAL_MACHINE
    sub = ("Environment" if scope == "user"
           else r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment")
    try:
        with winreg.OpenKey(hive, sub, 0, winreg.KEY_READ | winreg.KEY_WRITE) as key:
            raw, kind = winreg.QueryValueEx(key, "Path")
            original = str(raw)
            # 系统级 PATH 常含 %SystemRoot% 这类占位，写回时必须保留原样
            sep = ";"
            pieces = [p for p in original.split(sep) if p.strip()]
            stale_count = len(pieces) - len(kept)
            if stale_count <= 0:
                return True, "没有需要写的改动。"
            # 备份到环境变量旁边，不改原值
            backup_var = "DESKKIT_PATH_BACKUP"
            winreg.SetValueEx(key, backup_var, 0, winreg.REG_SZ, original)
            winreg.SetValueEx(key, "Path", 0, kind, sep.join(kept))
        return True, f"已写回，原值存在 {backup_var} 环境变量里。新开终端才生效。"
    except OSError as exc:
        hint = "（系统级需要管理员权限）" if scope == "machine" else ""
        return False, f"写注册表失败{hint}：{exc}"


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    report, base = run(args)
    code = emit(report, as_json=args.json)
    return EXIT_ERROR if base == EXIT_ERROR else code


__all__ = ["build_parser", "classify", "main", "run", "settle"]
