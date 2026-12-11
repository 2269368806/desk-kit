"""port：谁占着这个端口。

旧版只查不杀，而且每次都要拉一个 PowerShell 进程问进程名。
现在一次系统调用拿全表，并且能 --apply 结束进程——
但默认仍然只看，要杀必须显式写 --kill 再加 --apply。
"""

from __future__ import annotations

import argparse
import os
import signal

from desk_kit import EXIT_ERROR, EXIT_OK
from desk_kit.platform import SYSTEM, Listener, list_listeners
from desk_kit.util.output import Finding, Report, emit


def _stop(pid: int, *, force: bool) -> tuple[bool, str]:
    """结束进程。返回 (是否成功, 说明)。"""
    if pid <= 4:
        return False, "pid 太靠前，是系统进程，不动它"
    try:
        if SYSTEM == "Windows":
            import subprocess

            args = ["taskkill", "/PID", str(pid), "/T"]
            if force:
                args.append("/F")
            result = subprocess.run(args, capture_output=True, text=True,
                                    encoding="gbk", errors="replace", timeout=10)
            ok = result.returncode == 0
            return ok, (result.stdout or result.stderr).strip()[:120]
        os.kill(pid, getattr(signal, "SIGKILL", signal.SIGTERM) if force else signal.SIGTERM)
        return True, "已结束"
    except (OSError, subprocess.SubprocessError) as exc:
        return False, str(exc)[:120]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="desk-kit port",
        description="查哪个进程占着端口。默认只看，加 --kill --apply 才结束进程。",
    )
    parser.add_argument("port", nargs="*", type=int, help="只看这几个端口，留空则列出全部")
    parser.add_argument("--kill", action="store_true", help="结束占用者（配合 --apply 生效）")
    parser.add_argument("--force", action="store_true", help="强制结束，Windows 上等于 /F")
    parser.add_argument("--apply", action="store_true", help="真的执行，不加只打印要做什么")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    return parser


def run(args: argparse.Namespace) -> tuple[Report, int]:
    report = Report(command="desk-kit port")
    try:
        listeners = list_listeners()
    except Exception as exc:
        report.add(Finding(kind="probe-failed", level="error",
                           detail=f"读不到系统端口表：{exc}"))
        return report, EXIT_ERROR

    wanted = set(args.port)
    if wanted:
        listeners = [item for item in listeners if item.port in wanted]
        missing = wanted - {item.port for item in listeners}
        for port in sorted(missing):
            report.add(Finding(kind="port-free", level="info",
                               detail=f"端口 {port} 没有人在听。"))
        report.target = "、".join(str(p) for p in sorted(wanted))
    else:
        report.target = f"本机 {len(listeners)} 个监听端口"

    if not listeners:
        report.notes.append("一个监听端口都没看到，这不太正常，可能权限不够。")
        return report, EXIT_OK

    for item in listeners:
        report.add(_as_finding(item, report))

    if args.kill:
        _apply_kill(report, listeners, args)

    return report, EXIT_OK


def _as_finding(item: Listener, report: Report) -> Finding:
    detail = f"{item.port} ← {item.label}"
    if item.address not in ("0.0.0.0", "::", "127.0.0.1", "::1"):
        detail += f"，只监听 {item.address}"
    elif item.address in ("0.0.0.0", "::"):
        detail += "，对外网也开放"
    return Finding(
        kind="port-taken",
        level="warn",
        detail=detail,
        fix=f"确认是它之后再结束：desk-kit port {item.port} --kill --apply",
        extra={"port": item.port, "pid": item.pid, "process": item.process,
               "address": item.address},
    )


def _apply_kill(report: Report, listeners: list[Listener], args: argparse.Namespace) -> None:
    targets = [item for item in listeners if item.pid > 0]
    if not targets:
        report.notes.append("没有可以结束的进程（pid 都是 0）。")
        return
    if not args.apply:
        report.notes.append(
            f"要结束 {len(targets)} 个进程："
            + "、".join(f"{t.process or '未知'}({t.pid})" for t in targets)
            + "。加了 --apply 才会真执行。"
        )
        return
    for item in targets:
        ok, message = _stop(item.pid, force=args.force)
        if ok:
            report.changed.append(f"端口 {item.port} 上的 {item.process or item.pid} 已结束")
        else:
            report.add(Finding(kind="kill-failed", level="error",
                               detail=f"端口 {item.port} 上的进程结束失败：{message}",
                               extra={"pid": item.pid}))
    report.applied = True


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    report, base = run(args)
    code = emit(report, as_json=args.json)
    return EXIT_ERROR if base == EXIT_ERROR else code


__all__ = ["build_parser", "main", "run"]
