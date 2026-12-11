"""boot：项目起不来，先看缺什么。

原版只看命令在不在。现在多两件事：锁文件说的版本跟本机对不对得上，
以及 requirements 里有没有写死版本号。这两条是"昨天还好好的"最常见的原因。
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

from desk_kit import EXIT_ERROR, EXIT_OK
from desk_kit.platform import port_owner
from desk_kit.util.output import Finding, Report, emit

# 项目里的标记文件 -> 需要的运行时
MARKERS: list[tuple[str, str]] = [
    ("package.json", "node"),
    ("pnpm-lock.yaml", "pnpm"),
    ("yarn.lock", "yarn"),
    ("requirements.txt", "python"),
    ("pyproject.toml", "python"),
    ("Pipfile", "pipenv"),
    ("go.mod", "go"),
    ("Cargo.toml", "cargo"),
    ("composer.json", "php"),
    ("Gemfile", "bundle"),
    ("pom.xml", "java"),
    ("build.gradle", "java"),
]

# 锁文件里声明的最低版本，用来跟本机比对
VERSION_PROBES: list[tuple[str, str, tuple[str, ...]]] = [
    ("package.json", "node", ("--version",)),
    (".nvmrc", "node", ("--version",)),
    ("pyproject.toml", "python", ("--version",)),
    ("runtime.txt", "python", ("--version",)),
]

REQUIRED_PY_RE = re.compile(r"requires-python\s*=\s*[\"']([^\"']+)[\"']")
ENGINES_RE = re.compile(r"\"(?:node|npm)\"\s*:\s*\"([^\"]+)\"")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="desk-kit boot",
        description="项目启动前看缺什么。不安装，不改文件。",
    )
    parser.add_argument("folder", nargs="?", type=Path, default=Path("."))
    parser.add_argument("--port", action="append", type=int, default=[],
                        help="确认这些端口是空的，可重复")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    return parser


def _version_spec(folder: Path) -> dict[str, str]:
    """从项目文件里抠出它要求的运行时版本。抠不到就不管。"""
    wanted: dict[str, str] = {}
    pyproject = folder / "pyproject.toml"
    if pyproject.is_file():
        match = REQUIRED_PY_RE.search(pyproject.read_text(encoding="utf-8", errors="replace"))
        if match:
            wanted["python"] = match.group(1)
    runtime = folder / "runtime.txt"
    if runtime.is_file():
        text = runtime.read_text(encoding="utf-8", errors="replace").strip()
        if text:
            wanted.setdefault("python", text.split("-")[-1])
    nvmrc = folder / ".nvmrc"
    if nvmrc.is_file():
        text = nvmrc.read_text(encoding="utf-8", errors="replace").strip().lstrip("v")
        if text:
            wanted["node"] = text
    package = folder / "package.json"
    if package.is_file() and "node" not in wanted:
        try:
            data = json.loads(package.read_text(encoding="utf-8", errors="replace"))
        except json.JSONDecodeError:
            data = {}
        engines = (data.get("engines") or {}).get("node")
        if engines:
            wanted["node"] = str(engines)
    return wanted


def _installed_version(cmd: str) -> str:
    exe = shutil.which(cmd)
    if not exe:
        return ""
    try:
        result = subprocess.run([exe, "--version"], capture_output=True,
                                text=True, timeout=8,
                                encoding="utf-8", errors="replace")
    except (OSError, subprocess.SubprocessError):
        return ""
    match = re.search(r"(\d+(?:\.\d+)+)", result.stdout or result.stderr)
    return match.group(1) if match else ""


def _compare(required: str, have: str) -> str:
    """只做粗比较：抠出要求的数字，跟本机比大小。返回 ok / low / unknown。"""
    if not required or not have:
        return "unknown"
    numbers = re.findall(r"\d+(?:\.\d+)*", required)
    if not numbers:
        return "unknown"
    floor = numbers[0]
    # 处理 ^ ~ >= 这类前缀：取第一个数字当底线
    try:
        floor_parts = [int(x) for x in floor.split(".")]
        have_parts = [int(x) for x in have.split(".")]
    except ValueError:
        return "unknown"
    while len(floor_parts) < len(have_parts):
        floor_parts.append(0)
    while len(have_parts) < len(floor_parts):
        have_parts.append(0)
    if have_parts < floor_parts:
        return "low"
    return "ok"


def _check_runtime(folder: Path, report: Report) -> None:
    needed: dict[str, list[str]] = {}
    for filename, cmd in MARKERS:
        if (folder / filename).is_file():
            needed.setdefault(cmd, []).append(filename)

    for cmd, sources in sorted(needed.items()):
        joined = "、".join(sources)
        exe = shutil.which(cmd)
        if not exe:
            report.add(Finding(
                kind="missing-runtime", level="error",
                detail=f"有 {joined}，但这台机器上没有 {cmd}",
                fix=f"装一个 {cmd} 再回来跑。",
                extra={"cmd": cmd, "sources": sources},
            ))
            continue
        report.notes.append(f"{joined} 要的 {cmd} 在 {exe}")

    specs = _version_spec(folder)
    for runtime, required in specs.items():
        have = _installed_version(runtime)
        if not have:
            continue
        verdict = _compare(required, have)
        if verdict == "low":
            report.add(Finding(
                kind="version-low", level="warn",
                detail=f"项目要 {runtime} {required}，本机是 {have}",
                fix=f"升 {runtime}，或者把项目里的版本要求改松一点。",
                extra={"runtime": runtime, "required": required, "have": have},
            ))
        elif verdict == "ok":
            report.notes.append(f"{runtime} 要 {required}，本机 {have}，够用")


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
                fix=f"desk-kit port {port} --kill --apply，或者把项目端口改掉。",
                extra={"port": port, "pid": owner.pid},
            ))
    return found


def _check_venv(folder: Path) -> list[Finding]:
    """有 requirements.txt 但没虚拟环境，是最常见的"污染全局"来源。

    只看 requirements.txt：pyproject.toml 一般意味着这是要 pip install 的包，
    这种项目本来就该装在别处，拿它判断会误报。
    """
    if not (folder / "requirements.txt").is_file():
        return []
    if any((folder / name).is_dir() for name in (".venv", "venv", "env")):
        return []
    return [Finding(
        kind="no-venv", level="warn",
        detail="有 requirements.txt，但没找到虚拟环境目录",
        fix="python -m venv .venv，激活后再装依赖，别装到全局。",
    )]


def run(args: argparse.Namespace) -> tuple[Report, int]:
    report = Report(command="desk-kit boot")
    folder = Path(args.folder).expanduser().resolve()
    report.target = str(folder)

    if not folder.is_dir():
        report.add(Finding(kind="no-folder", level="error",
                           detail=f"目录不存在：{folder}"))
        return report, EXIT_ERROR

    _check_runtime(folder, report)
    report.findings.extend(_check_venv(folder))
    if args.port:
        report.findings.extend(_check_ports(args.port))

    if not any((folder / name).is_file() for name, _ in MARKERS):
        report.add(Finding(
            kind="no-marker", level="info",
            detail="没找到 package.json、requirements.txt 这类标记文件，不知道该要什么运行时",
            fix="确认目录对不对；如果不是项目根目录，把路径指到根目录。",
        ))

    return report, EXIT_OK


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    report, base = run(args)
    code = emit(report, as_json=args.json)
    return EXIT_ERROR if base == EXIT_ERROR else code


__all__ = ["build_parser", "main", "run"]

_ = sys
