"""git：提交前和 AI 改完之后该看的那几眼。

把原来的 size-gate / todo-mine / diff-brief / line-end 四条线收进一个命令，
用 --only 挑要看哪几项。默认三项都看，都不改。
"""

from __future__ import annotations

import argparse
import re
import subprocess
from pathlib import Path

from desk_kit import EXIT_ERROR, EXIT_OK
from desk_kit.util.fs import human_size
from desk_kit.util.output import Finding, Report, emit

CHECK_NAMES = ("size", "todo", "diff", "eol")

SKIP_DIRS = {
    ".git", "node_modules", "__pycache__", "dist", "build", ".venv", "venv",
    ".mypy_cache", ".pytest_cache", ".ruff_cache", "target", ".idea", ".vscode",
}
CODE_EXT = {
    ".py", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".go", ".rs", ".java",
    ".kt", ".php", ".rb", ".swift", ".cs", ".c", ".h", ".cpp", ".hpp", ".md",
    ".ps1", ".sh", ".yml", ".yaml", ".toml", ".sql",
}
MARKS = ("TODO", "FIXME", "XXX", "HACK")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="desk-kit git",
        description="仓库体检：暂存区大文件、遗留标记、改动范围、换行符。默认只看不改。",
    )
    parser.add_argument("repo", nargs="?", type=Path, default=Path("."))
    parser.add_argument(
        "--only", action="append", choices=CHECK_NAMES, default=None,
        help="只跑这几项，可重复；不写就是全跑",
    )
    parser.add_argument("--max-mb", type=float, default=10,
                        help="超过这个大小的新文件会被标出来，默认 10")
    parser.add_argument("--intent", default="",
                        help="你让 AI 做的那句话，用来判断改动有没有跑题")
    parser.add_argument("--staged", action="store_true",
                        help="只看暂存区，不看最近一次提交")
    parser.add_argument("--apply", action="store_true",
                        help="把换行符统一成 LF（会留 .bak），其余项不动手")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    return parser


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-c", "core.quotepath=false", *args],
        cwd=str(repo), capture_output=True, text=True,
        encoding="utf-8", errors="replace",
    )
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or f"git {args[0]} 失败")
    return result.stdout


def _staged_new_files(repo: Path) -> list[str]:
    out = _git(repo, "diff", "--cached", "--name-only", "--diff-filter=A")
    return [line.strip() for line in out.splitlines() if line.strip()]


def _changed_files(repo: Path, staged: bool) -> list[str]:
    if staged:
        out = _git(repo, "diff", "--cached", "--name-only")
    else:
        out = _git(repo, "status", "--porcelain")
        return [line[3:].strip() for line in out.splitlines() if len(line) > 3]
    return [line.strip() for line in out.splitlines() if line.strip()]


def check_size(repo: Path, limit_mb: float) -> list[Finding]:
    found: list[Finding] = []
    try:
        names = _staged_new_files(repo)
    except RuntimeError as exc:
        return [Finding(kind="git-failed", level="error", detail=str(exc))]
    limit = int(limit_mb * 1024 * 1024)
    for name in names:
        path = repo / name
        if not path.is_file():
            continue
        size = path.stat().st_size
        if size > limit:
            found.append(Finding(
                kind="large-file", level="warn",
                detail=f"{human_size(size)} 超过了 {limit_mb:g} MB：{name}",
                fix="从暂存区拿出来：git restore --staged <文件>，或者用 git lfs 跟踪。",
                extra={"path": name, "size": size},
            ))
    return found


def check_todo(repo: Path, files: list[str] | None = None) -> list[Finding]:
    found: list[Finding] = []
    roots = [repo / name for name in files] if files else [repo]
    seen: set[Path] = set()
    for root in roots:
        if not root.exists():
            continue
        candidates = [root] if root.is_file() else root.rglob("*")
        for path in candidates:
            if not path.is_file() or path in seen:
                continue
            seen.add(path)
            if path.suffix.lower() not in CODE_EXT:
                continue
            if any(part in SKIP_DIRS for part in path.parts):
                continue
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for number, line in enumerate(text.splitlines(), start=1):
                for mark in MARKS:
                    if mark not in line:
                        continue
                    rel = path.relative_to(repo) if path.is_relative_to(repo) else path
                    found.append(Finding(
                        kind="leftover-mark", level="info",
                        detail=f"{mark} {rel}:{number}",
                        extra={"mark": mark, "line": number, "text": line.strip()[:160]},
                    ))
    return found


def _intent_words(intent: str) -> set[str]:
    if not intent:
        return set()
    words = set(re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}", intent.lower()))
    for piece in re.findall(r"[\u4e00-\u9fff]{2,}", intent):
        words.add(piece)
        if len(piece) > 2:
            words.update(piece[i:i + 2] for i in range(len(piece) - 1))
    stop = {"这个", "那个", "一下", "一个", "我们", "他们", "以及", "然后",
            "如果", "因为", "不要", "只改", "the", "and", "for", "with"}
    return {word for word in words if word not in stop and len(word) >= 2}


def check_diff(repo: Path, intent: str, staged: bool) -> list[Finding]:
    """看这次改动里哪些文件对不上你给 AI 的那句话。"""
    words = _intent_words(intent)
    try:
        files = _changed_files(repo, staged)
    except RuntimeError as exc:
        return [Finding(kind="git-failed", level="error", detail=str(exc))]
    if not files:
        return []
    if not words:
        return [Finding(
            kind="no-intent", level="info",
            detail=f"有 {len(files)} 个文件改动，但没给 --intent，所以不猜哪些跑题。",
        )]

    found: list[Finding] = []
    for name in files:
        blob = name.lower()
        if any(word in blob for word in words):
            continue
        try:
            patch = _git(repo, "diff", "--cached" if staged else "HEAD", "--", name)
        except RuntimeError:
            patch = ""
        body = " ".join(
            line[1:] for line in patch.splitlines()
            if line[:1] in "+-" and not line.startswith(("+++", "---"))
        ).lower()
        if any(word in body for word in words):
            continue
        found.append(Finding(
            kind="off-intent", level="warn",
            detail=f"文件名和改动里都没对上你的要求：{name}",
            fix="确认是顺手改的再留下，否则 git restore 掉。",
            extra={"path": name},
        ))
    return found


def check_eol(repo: Path, files: list[str] | None = None) -> list[Finding]:
    """找同时混着 CRLF 和 LF 的文本文件。"""
    found: list[Finding] = []
    targets = files or []
    if not targets:
        try:
            targets = [line.strip() for line in
                       _git(repo, "ls-files").splitlines() if line.strip()]
        except RuntimeError:
            return []
    for name in targets[:2000]:
        path = repo / name
        if not path.is_file() or path.suffix.lower() not in CODE_EXT:
            continue
        try:
            data = path.read_bytes()
        except OSError:
            continue
        if b"\0" in data[:4096]:
            continue
        crlf = data.count(b"\r\n")
        lf = data.count(b"\n") - crlf
        if crlf and lf:
            found.append(Finding(
                kind="mixed-eol", level="warn",
                detail=f"CRLF 和 LF 混着用（{crlf} / {lf}）：{name}",
                fix="加 --apply 统一成 LF，原文件会留一份 .bak。",
                extra={"path": name, "crlf": crlf, "lf": lf},
            ))
    return found


def _normalize(repo: Path, names: list[str], report: Report) -> None:
    from desk_kit.util.fs import atomic_write

    for name in names:
        path = repo / name
        try:
            data = path.read_bytes()
            normalized = data.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
            if normalized == data:
                continue
            atomic_write(path, normalized)
            report.changed.append(name)
        except OSError as exc:
            report.add(Finding(kind="write-failed", level="error",
                               detail=f"{name} 写不进去：{exc}"))


def run(args: argparse.Namespace) -> tuple[Report, int]:
    report = Report(command="desk-kit git")
    repo = Path(args.repo).expanduser().resolve()
    report.target = str(repo)

    if not (repo / ".git").exists():
        # 这是结论不是故障：命令跑得好好的，只是这里没东西可看
        report.add(Finding(
            kind="not-a-repo", level="warn",
            detail=f"这里不是 git 仓库：{repo}",
            fix="确认路径是不是指到了子目录；或者 git init 一下。",
        ))
        return report, EXIT_OK

    wanted = args.only or list(CHECK_NAMES)

    if "size" in wanted:
        report.findings.extend(check_size(repo, args.max_mb))

    if "todo" in wanted:
        report.findings.extend(check_todo(repo))

    if "diff" in wanted:
        report.findings.extend(check_diff(repo, args.intent.strip(), args.staged))

    eol_files: list[str] = []
    if "eol" in wanted:
        eol = check_eol(repo)
        report.findings.extend(eol)
        eol_files = [f.extra["path"] for f in eol if f.kind == "mixed-eol"]

    if args.apply and eol_files:
        _normalize(repo, eol_files, report)
        report.applied = True

    return report, EXIT_OK


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    report, base = run(args)
    code = emit(report, as_json=args.json)
    return EXIT_ERROR if base == EXIT_ERROR else code


__all__ = ["build_parser", "check_diff", "check_eol", "check_size", "check_todo", "main", "run"]
