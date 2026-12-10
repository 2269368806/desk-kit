#!/usr/bin/env python3
"""把一次 git 改动收成一页：改了什么，哪处像是没让你改的，怎么退。"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@ ?(.*)$")


def run_git(repo: Path, args: list[str]) -> str:
    result = subprocess.run(
        ["git", "-c", "core.quotepath=false", *args],
        cwd=repo,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or "git 失败")
    return result.stdout


def parse_numstat(text: str) -> list[tuple[str, str, str, str]]:
    rows = []
    for line in text.splitlines():
        parts = line.split("\t")
        if len(parts) < 3:
            continue
        added, deleted = parts[0], parts[1]
        if len(parts) >= 4:
            old = parts[2].replace("\\", "/")
            path = parts[-1].replace("\\", "/")
        else:
            old = ""
            path = parts[2].replace("\\", "/")
        rows.append((added, deleted, path, old))
    return rows


def parse_patch(patch: str) -> dict[str, list[dict]]:
    files: dict[str, list[dict]] = defaultdict(list)
    current = ""
    for line in patch.splitlines():
        if line.startswith("diff --git "):
            match = re.search(r" b/(.+)$", line)
            current = match.group(1).replace("\\", "/") if match else ""
            continue
        if line.startswith("+++ /dev/null") or line.startswith("--- /dev/null"):
            continue
        hunk = HUNK_RE.match(line)
        if hunk and current:
            files[current].append(
                {
                    "old_start": int(hunk.group(1)),
                    "old_len": int(hunk.group(2) or "1"),
                    "new_start": int(hunk.group(3)),
                    "new_len": int(hunk.group(4) or "1"),
                    "title": hunk.group(5).strip(),
                    "plus": [],
                    "minus": [],
                }
            )
            continue
        if not current or not files[current]:
            continue
        if line.startswith("+") and not line.startswith("+++"):
            files[current][-1]["plus"].append(line[1:])
        elif line.startswith("-") and not line.startswith("---"):
            files[current][-1]["minus"].append(line[1:])
    return files


def intent_words(intent: str) -> set[str]:
    words = set(re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}", intent.lower()))
    for piece in re.findall(r"[\u4e00-\u9fff]{2,}", intent):
        words.add(piece)
        if len(piece) > 2:
            words.update(piece[i:i + 2] for i in range(len(piece) - 1))
    stop = {"这个", "那个", "一下", "一个", "我们", "他们", "以及", "然后", "如果", "因为", "不要", "只改", "the", "and", "for", "with"}
    return {word for word in words if word not in stop and len(word) >= 2}


def code_lines(lines: list[str]) -> list[str]:
    kept = []
    for line in lines:
        stripped = line.strip()
        if stripped.startswith(("//", "/*", "*", "--")):
            continue
        if stripped.startswith("#") and not stripped.startswith("#!"):
            continue
        kept.append(stripped)
    return kept


def looks_unasked(path: str, hunk: dict, words: set[str], added: str) -> str:
    if not words:
        return ""
    plus = hunk["plus"]
    minus = hunk["minus"]
    new_file = added == "-" or hunk["old_start"] == 0
    changed = code_lines(plus) or code_lines(minus)
    blob = " ".join([path, hunk["title"], *changed]).lower()
    if changed and any(word in blob for word in words):
        return ""
    if not changed and (plus or minus):
        return "只动了注释或空行"
    if path.endswith(("package-lock.json", "pnpm-lock.yaml", "yarn.lock")):
        return "锁文件，通常是顺手改的"
    if "/test" in f"/{path}" or path.endswith("_test.py") or ".test." in path or ".spec." in path:
        return "测试文件，你的要求里没提到测试"
    if path.endswith((".md", ".markdown")):
        return "文档，你的要求里没提到文档"
    if new_file:
        return "新文件，文件名对不上你的要求"
    return "这段看不出和你的要求有关"


def rollback(repo: Path, staged: bool, names: list[str], label: str) -> list[str]:
    if not names:
        if label == "最近一次提交":
            return ["没有需要单独退回的文件。整笔要退的话，用上面的 reset 或 revert。"]
        return ["没有需要单独退回的文件。"]
    quoted = " ".join(f'"{name}"' for name in names)
    if label != "最近一次提交":
        return [
            "下面只退被标出来的文件。",
            f"git restore --staged --worktree -- {quoted}" if staged else f"git checkout -- {quoted}",
            "这条会丢掉这些文件上还没提交的改动。",
        ]
    parent = run_git(repo, ["rev-parse", "--short", "HEAD~1"]).strip()
    return [
        "下面只退被标出来的文件，别的改动留着。",
        f"git checkout {parent} -- {quoted}",
        "然后重新提交这一笔。",
    ]


def diff_range(repo: Path, staged: bool) -> tuple[list[str], str]:
    if staged:
        return ["--cached"], "暂存区"
    status = run_git(repo, ["status", "--porcelain"])
    if status.strip():
        return ["HEAD"], "还没提交的工作区"
    run_git(repo, ["rev-parse", "--verify", "HEAD~1"])
    return ["HEAD~1..HEAD"], "最近一次提交"


def brief(repo: Path, staged: bool, intent: str) -> str:
    extra, label = diff_range(repo, staged)
    stat_args = ["diff", "--numstat", "-M", "--find-renames", *extra]
    patch_args = ["diff", "--unified=3", "--no-color", "-M", *extra]
    stats = parse_numstat(run_git(repo, stat_args))
    hunks = parse_patch(run_git(repo, patch_args))
    words = intent_words(intent)
    lines = ["# 这次改动", ""]
    if intent:
        lines.append(f"你的要求：{intent}")
        lines.append("")
    if not stats:
        lines.append("没有改动。")
        return "\n".join(lines) + "\n"
    lines.append(f"{label}里有 {len(stats)} 个文件。")
    lines.append("")
    lines.append("## 改了哪些")
    lines.append("")
    suspicious = []
    for added, deleted, path, old in stats:
        file_hunks = hunks.get(path, [])
        matched = 0
        flagged_here = 0
        if old and intent and not any(word in f"{old} {path}".lower() for word in words):
            suspicious.append((path, f"从 {old} 改名而来", "新名字对不上你的要求"))
            flagged_here += 1
        for hunk in file_hunks:
            reason = looks_unasked(path, hunk, words, added) if intent else ""
            if reason:
                flagged_here += 1
                if old:
                    place = f"从 {old} 改名而来"
                elif hunk["old_start"] == 0:
                    place = "新文件"
                else:
                    place = hunk["title"] or f"第 {hunk['new_start']} 行附近"
                suspicious.append((path, place, reason))
            elif intent:
                matched += 1
        if " => " in path:
            old, path = [part.strip().strip('"') for part in path.split(" => ", 1)]
        if old:
            suffix = f"（从 {old} 改名）"
        elif added == "-" and deleted == "-":
            suffix = "（模式变化）"
        else:
            suffix = f"（{len(file_hunks)} 处）" if file_hunks else ""
        if intent and matched and flagged_here:
            suffix += "，同一文件里还有对得上的改动"
        lines.append(f"- `{path}`  +{added}  -{deleted}{suffix}")
    lines.append("")
    lines.append("## 不像你要求的")
    lines.append("")
    if not intent:
        lines.append("没写要求，所以这一栏空着。下次加上 `--intent \"你让它做的那句话\"`。")
    elif not suspicious:
        lines.append("按文件名和改动附近的字看，没有明显跑题的块。这不是代码审查。")
    else:
        for path, place, reason in suspicious:
            lines.append(f"- `{path}`  {place}")
            lines.append(f"  {reason}")
    lines.append("")
    lines.append("## 怎么退")
    lines.append("")
    flagged = list(dict.fromkeys(path for path, _, _ in suspicious))
    if label != "最近一次提交":
        head_hint = []
        if label == "还没提交的工作区":
            head_hint = ["这些改动还没提交。退回会直接丢掉标出的文件上的修改。", ""]
    else:
        head = run_git(repo, ["rev-parse", "--short", "HEAD"]).strip()
        head_hint = [
            f"最近一次提交是 {head}。",
            "整笔还没推的话：git reset --soft HEAD~1",
            "已经推了就不要 reset，用 git revert，再按上面标出的文件决定留什么。",
            "",
        ]
    for step in [*head_hint, *rollback(repo, staged, flagged, label)]:
        lines.append(step)
    lines.append("")
    lines.append("只看改动范围，不判断代码对不对。")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="把 git 改动收成一页说明。")
    parser.add_argument("repo", type=Path, nargs="?", default=Path("."))
    parser.add_argument("--staged", action="store_true", help="看暂存区，不看最近一次提交")
    parser.add_argument("--intent", default="", help="你让 AI 做的那句话")
    parser.add_argument("--check", action="store_true", help="有跑题改动时用退出码 1，方便提交前拦住")
    args = parser.parse_args(argv)
    repo = args.repo.expanduser().resolve()
    if not (repo / ".git").exists():
        print(f"不是 git 仓库：{repo}", file=sys.stderr)
        return 2
    try:
        text = brief(repo, args.staged, args.intent.strip())
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    sys.stdout.reconfigure(encoding="utf-8")
    print(text, end="")
    if args.check and "## 不像你要求的" in text and "- `" in text.split("## 不像你要求的", 1)[1]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
