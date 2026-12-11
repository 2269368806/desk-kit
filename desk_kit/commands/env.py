"""env：把 .env 收成能提交的样子，顺便看看有没有漏填。

合了原来的 env-sample / boot-check / hosts-look / log-trim 四件事，
但按"项目启动前该确认什么"这个真实场景组织，而不是按工具分。
"""

from __future__ import annotations

import argparse
import re
from pathlib import Path

from desk_kit import EXIT_ERROR, EXIT_OK
from desk_kit.platform import default_hosts_file, port_owner
from desk_kit.util.fs import atomic_write, human_size
from desk_kit.util.output import Finding, Report, emit

ENV_RE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$")
SECRET_HINTS = ("password", "passwd", "secret", "token", "api_key", "apikey",
                "private", "credential", "auth", "dsn", "connection")
URL_HINTS = ("url", "uri", "endpoint", "host")

SAMPLE_NAMES = (".env.example", ".env.sample", ".env.template", "env.example")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="desk-kit env",
        description="检查 .env 缺项，生成能提交的示例，顺带看 hosts 和超大日志。",
    )
    parser.add_argument("folder", nargs="?", type=Path, default=Path("."))
    parser.add_argument("--port", action="append", type=int, default=[],
                        help="启动前确认这些端口空着，可重复")
    parser.add_argument("--log", action="append", type=Path, default=[],
                        help="检查这个日志文件是不是大得离谱")
    parser.add_argument("--log-lines", type=int, default=2000,
                        help="日志超过这么多行就提示，默认 2000")
    parser.add_argument("--emit-sample", action="store_true",
                        help="从 .env 生成 .env.example（加 --apply 才写）")
    parser.add_argument("--apply", action="store_true", help="真的写文件")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    return parser


def parse_env(text: str) -> dict[str, str]:
    """读 .env。不处理多行值和复杂插值，够用就好。"""
    out: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        match = ENV_RE.match(line)
        if not match:
            continue
        key, value = match.group(1), match.group(2).strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        out[key] = value
    return out


def placeholder_for(key: str) -> str:
    lowered = key.lower()
    if any(hint in lowered for hint in SECRET_HINTS):
        return "your-" + lowered.replace("_", "-")
    if "port" in lowered:
        return "5432"
    if any(hint in lowered for hint in URL_HINTS):
        return "https://example.com"
    if "user" in lowered:
        return "your-name"
    if "name" in lowered:
        return "my-project"
    return ""


def make_sample(real: dict[str, str], original_text: str) -> str:
    """按原文件的行序出示例，注释和空行原样留着，值换成占位。"""
    out: list[str] = []
    for raw in original_text.splitlines():
        line = raw.rstrip()
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            out.append(line)
            continue
        match = ENV_RE.match(stripped)
        if not match:
            out.append(line)
            continue
        key = match.group(1)
        if key in real and not real[key]:
            out.append(f"{key}=")
        else:
            out.append(f"{key}={placeholder_for(key)}")
    body = "\n".join(out).rstrip() + "\n"
    return body


def _leaks(sample: str, real: dict[str, str]) -> list[str]:
    """占位之后还能看到原值的，就是漏了。只查长度 ≥6 的值，短的不算。"""
    leaked = []
    for key, value in real.items():
        if len(value) >= 6 and value in sample:
            leaked.append(key)
    return leaked


def _check_ports(ports: list[int]) -> list[Finding]:
    found: list[Finding] = []
    for port in ports:
        try:
            owner = port_owner(port)
        except Exception as exc:
            found.append(Finding(kind="probe-failed", level="error",
                                 detail=f"端口 {port} 查不了：{exc}"))
            continue
        if owner:
            found.append(Finding(
                kind="port-taken", level="warn",
                detail=f"端口 {port} 已经被 {owner.label} 占着",
                fix=f"desk-kit port {port} --kill --apply  或者换一个端口。",
                extra={"port": port, "pid": owner.pid},
            ))
    return found


def _check_logs(logs: list[Path], limit: int) -> list[Finding]:
    found: list[Finding] = []
    for path in logs:
        resolved = Path(path).expanduser().resolve()
        if not resolved.is_file():
            found.append(Finding(kind="missing-file", level="error",
                                 detail=f"日志不存在：{resolved}"))
            continue
        size = resolved.stat().st_size
        try:
            with resolved.open("rb") as fh:
                chunks = iter(lambda: fh.read(1 << 20), b"")
                line_count = sum(chunk.count(b"\n") for chunk in chunks)
        except OSError:
            line_count = 0
        if line_count > limit:
            found.append(Finding(
                kind="log-too-big", level="warn",
                detail=f"{resolved.name} 有 {line_count} 行，{human_size(size)}",
                fix=f"只留最后 {limit} 行，原文件改名留档。",
                extra={"path": str(resolved), "lines": line_count, "size": size},
            ))
    return found


def _check_hosts() -> list[Finding]:
    """hosts 里同一个域名被指到两个地址，是最常见的"改了没生效"。"""
    path = default_hosts_file()
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return [Finding(kind="probe-failed", level="info",
                        detail=f"读不到 hosts（{path}）：{exc}")]
    mapping: dict[str, list[tuple[int, str]]] = {}
    for number, raw in enumerate(text.splitlines(), start=1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        ip, names = parts[0], parts[1:]
        for name in names:
            mapping.setdefault(name.lower(), []).append((number, ip))

    found: list[Finding] = []
    for name, items in mapping.items():
        if len(items) < 2:
            continue
        ips = {ip for _, ip in items}
        if len(ips) < 2:
            continue
        where = "、".join(f"第 {n} 行 {ip}" for n, ip in items)
        found.append(Finding(
            kind="hosts-conflict", level="warn",
            detail=f"{name} 被指到了 {len(ips)} 个地址：{where}",
            fix="按先后顺序只有第一条真正生效，多出来的删掉。",
            extra={"name": name},
        ))
    return found


def run(args: argparse.Namespace) -> tuple[Report, int]:
    report = Report(command="desk-kit env")
    folder = Path(args.folder).expanduser().resolve()
    report.target = str(folder)

    if not folder.is_dir():
        report.add(Finding(kind="no-folder", level="error",
                           detail=f"目录不存在：{folder}"))
        return report, EXIT_ERROR

    example = next((folder / n for n in SAMPLE_NAMES if (folder / n).is_file()), None)
    real_file = folder / ".env"

    if example:
        declared = parse_env(example.read_text(encoding="utf-8", errors="replace"))
        actual = (parse_env(real_file.read_text(encoding="utf-8", errors="replace"))
                  if real_file.is_file() else {})
        if not real_file.is_file():
            report.add(Finding(
                kind="no-env", level="error",
                detail=f"有 {example.name}，但没有 .env",
                fix=f"cp {example.name} .env，再把真值填进去。",
            ))
        else:
            empty = [k for k in declared if not actual.get(k, "").strip()]
            if empty:
                report.add(Finding(
                    kind="env-missing-keys", level="warn",
                    detail=f"{real_file.name} 里这些键没填：" + "、".join(empty),
                    extra={"keys": empty},
                ))
            extra = [k for k in actual if k not in declared]
            if extra:
                report.add(Finding(
                    kind="env-extra-keys", level="info",
                    detail=f"{real_file.name} 里有示例没写的键：" + "、".join(extra),
                    fix="要么补进示例，要么就是写错了名字。",
                    extra={"keys": extra},
                ))
            report.notes.append(f"对照的是 {example.name}，共 {len(declared)} 个键。")
    elif real_file.is_file():
        report.notes.append("有 .env 但没有示例文件。加 --emit-sample --apply 可以生成一份。")

    if args.emit_sample:
        if not real_file.is_file():
            report.add(Finding(kind="no-env", level="error",
                               detail="没有 .env，没东西可转。"))
        else:
            original = real_file.read_text(encoding="utf-8", errors="replace")
            real = parse_env(original)
            sample = make_sample(real, original)
            leaked = _leaks(sample, real)
            if leaked:
                report.add(Finding(
                    kind="leak-risk", level="error",
                    detail="占位之后还能看到原值，停下了没写：" + "、".join(leaked),
                ))
            else:
                target = folder / ".env.example"
                if args.apply:
                    try:
                        atomic_write(target, sample.encode("utf-8"))
                        report.changed.append(target.name)
                        report.applied = True
                    except OSError as exc:
                        report.add(Finding(kind="write-failed", level="error",
                                           detail=f"{target} 写不进去：{exc}"))
                else:
                    report.notes.append(
                        f"要生成 {target.name}（{len(real)} 个键，值全部换成占位），"
                        "加 --apply 才写。"
                    )

    if args.port:
        report.findings.extend(_check_ports(args.port))

    if args.log:
        report.findings.extend(_check_logs(args.log, args.log_lines))

    report.findings.extend(_check_hosts())

    return report, EXIT_OK


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    report, base = run(args)
    code = emit(report, as_json=args.json)
    return EXIT_ERROR if base == EXIT_ERROR else code


__all__ = ["build_parser", "main", "make_sample", "parse_env", "placeholder_for", "run"]
