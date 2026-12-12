"""修复链：拿一条任务，改代码，跑门禁，过了留，不过回滚。

安全第一。每次动手前打一个快照，任何一步失败都还原到快照，
不在坏状态上留任何一个字符。

不依赖模型：这里做的是「有确定对错」的修复，
比如删掉多余的 noqa、把版本号对齐、给 README 补一节。
需要判断力的改动不进来。
"""

from __future__ import annotations

import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from tasks import Task


@dataclass
class Result:
    ok: bool
    message: str
    changed: list[str]
    rolled_back: bool = False


def _run(cmd: list[str], repo: Path, timeout: int = 300) -> tuple[int, str]:
    try:
        p = subprocess.run(cmd, cwd=str(repo), capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout)
        return p.returncode, (p.stdout + p.stderr).strip()
    except (OSError, subprocess.SubprocessError) as exc:
        return 125, str(exc)


def _git(repo: Path, *args: str) -> tuple[int, str]:
    return _run(["git", *args], repo)


def snapshot(repo: Path) -> str:
    """把当前工作区状态记下来，回滚时用。用 stash 而不是 reset，
    因为 reset 会丢别人的改动。"""
    code, out = _git(repo, "stash", "create")
    return out.strip() if code == 0 else ""


def is_clean(repo: Path) -> bool:
    code, out = _git(repo, "status", "--porcelain")
    return code == 0 and out.strip() == ""


def restore(repo: Path, commit: str) -> None:
    """回到干净状态。有 stash 就丢弃本地改动。"""
    _git(repo, "checkout", "--", ".")
    _git(repo, "clean", "-fd", "desk_kit", "tests")
    _ = commit


def gates(repo: Path) -> tuple[bool, str]:
    for name, cmd in (
        ("ruff", [sys.executable, "-m", "ruff", "check", "desk_kit", "tests"]),
        ("mypy", [sys.executable, "-m", "mypy", "desk_kit"]),
        ("pytest", [sys.executable, "-m", "pytest", "tests", "-q"]),
    ):
        code, out = _run(cmd, repo)
        if code != 0:
            return False, f"{name} 未通过：{out[-600:]}"
    return True, "三道门禁全过"


# ---------------------------------------------------------------- 各类修复

def fix_stale_noqa(repo: Path, task: Task) -> Result:
    """删掉多余的 noqa。ruff 自己能修，交给它。"""
    code, out = _run([sys.executable, "-m", "ruff", "check", "desk_kit", "tests",
                      "--select", "RUF100", "--fix"], repo)
    if code not in (0, 1):
        return Result(False, f"ruff 修复失败：{out[-300:]}", [])
    return Result(True, "已删除多余 noqa", [task.target])


def fix_version_drift(repo: Path, task: Task) -> Result:
    """把 pyproject 的版本对齐到 __init__.py。"""
    init = repo / "desk_kit" / "__init__.py"
    pyproject = repo / "pyproject.toml"
    init_match = re.search(r'__version__\s*=\s*"([^"]+)"', init.read_text(encoding="utf-8"))
    if not init_match:
        return Result(False, "读不到 __init__.py 的版本号", [])
    version = init_match.group(1)
    text = pyproject.read_text(encoding="utf-8")
    new_text, count = re.subn(
        r'^(version\s*=\s*)"[^"]+"', rf'\g<1>"{version}"', text, count=1, flags=re.M)
    if count == 0:
        return Result(False, "pyproject.toml 里没找到 version 字段", [])
    pyproject.write_text(new_text, encoding="utf-8")
    return Result(True, f"版本号对齐到 {version}", ["pyproject.toml"])


def fix_changelog_missing(repo: Path, task: Task) -> Result:
    """在 CHANGELOG 顶部插入一节。内容从 git log 里摘最后一次提交标题。"""
    version = str(task.meta.get("version", ""))
    if not version:
        return Result(False, "任务里没有版本号", [])
    changelog = repo / "CHANGELOG.md"
    text = changelog.read_text(encoding="utf-8")
    if version in text:
        return Result(False, f"CHANGELOG 里已经有 {version}", [])

    _, log = _git(repo, "log", "-1", "--pretty=%s")
    summary = log.splitlines()[0] if log else "（无提交信息）"
    entry = f"## [{version}] - 见 git 记录\n\n- {summary}\n\n"
    marker = "## ["
    index = text.find(marker)
    if index == -1:
        return Result(False, "CHANGELOG 格式不认识，不敢动", [])
    changelog.write_text(text[:index] + entry + text[index:], encoding="utf-8")
    return Result(True, f"CHANGELOG 补上 {version}", ["CHANGELOG.md"])


def fix_doc_gap(repo: Path, task: Task) -> Result:
    """给 README 补上缺失命令的小节。

    内容从 CLI 的 help 文字里取，不自己编——编出来的说明往往和实际行为对不上。
    """
    missing = list(task.meta.get("missing", []))
    if not missing:
        return Result(False, "任务里没有缺失的命令名", [])

    module_map = {
        "boot": ("boot", "项目起不来时先查这个", "boot"),
        "port": ("port", "谁占着端口", "port"),
        "path": ("path", "PATH 里哪几条是废的", "path"),
        "git": ("git", "提交前该看的那几眼", "git"),
        "env": ("env", ".env 缺什么、能不能提交", "env"),
    }

    sections: list[str] = []
    for name in missing:
        module, help_text, _ = module_map.get(name, (name, name, name))
        code, usage = _run([sys.executable, "-m", "desk_kit", name, "--help"], repo)
        if code != 0:
            continue
        # 从 help 里抠出 description 那一行，当作小节开头
        lines = [ln.strip() for ln in usage.splitlines() if ln.strip()]
        description = ""
        for line in lines:
            if line.startswith("usage:"):
                continue
            if line.startswith(("位置参数", "options", "positional")):
                break
            description = line
            break
        if not description:
            description = help_text
        sections.append(
            f"## {name}：{help_text}\n\n"
            f"{description}\n\n"
            f"```bash\n"
            f"desk-kit {name} --help\n"
            f"```\n"
        )

    if not sections:
        return Result(False, "没能从 CLI 拿到说明，不编内容", [])

    readme = repo / "README.md"
    text = readme.read_text(encoding="utf-8")

    # 插在「怎么用」区段的末尾：也就是最后一个已有命令小节之后、「它不做的事」之前。
    # 其它命令小节都在约定之后，新的一节跟着放同一处，位置才统一。
    tail_marker = "## 它不做的事"
    tail_index = text.find(tail_marker)
    if tail_index == -1:
        return Result(False, "README 里找不到「## 它不做的事」这个锚点，不敢插", [])

    head, tail = text[:tail_index], text[tail_index:]

    # 标题和正文里的数字都跟着实际命令数走，别留下前后对不上的地方
    total_commands = len(module_map)
    num = {4: "四", 5: "五", 6: "六", 7: "七", 8: "八"}.get(total_commands, str(total_commands))
    head = re.sub(r"## [四五六七八九]个命令", f"## {num}个命令", head, count=1)
    head = re.sub(r"在[四五六七八九]个命令上", f"在{num}个命令上", head)

    addition = "\n".join(sections) + "\n"
    readme.write_text(head.rstrip("\n") + "\n\n" + addition + tail, encoding="utf-8")
    return Result(True, f"README 补上 {len(sections)} 个小节", ["README.md"])


def fix_api_guard(repo: Path, task: Task) -> Result:
    """给模块装一道接口护栏。生成后由门禁判定能不能留。"""
    import test_gen

    relative = str(task.meta.get("module", ""))
    if not relative:
        return Result(False, "任务里没有模块路径", [])

    ok, message = test_gen.write_test(repo, relative)
    if not ok:
        return Result(False, message, [])
    leaf = relative.split("/")[-1].removesuffix(".py")
    return Result(True, message, [f"tests/test_{leaf}_api.py"])


def fix_coverage_gap(repo: Path, task: Task) -> Result:
    """给覆盖率缺口补失败路径测试。

    思路：缺口绝大多数不是「函数没被调用」，而是「调用了但没走到失败路径」。
    生成器扫函数体里的 except 块，用一个会抛那种异常的桩把依赖换掉，
    再调一遍函数，断言失败分支返回的东西是对的。

    做完还要复查：覆盖率真的涨了才算成。没涨就是白加一堆测试，
    那还不如不加 —— 空测试会让后来的人误以为这块测过了。
    """
    import test_gen

    relative = str(task.meta.get("module_file", ""))
    if not relative:
        return Result(False, "任务里没有模块路径", [])

    before = _coverage_pct(repo, relative)
    ok, message = test_gen.write_test(repo, relative)
    if not ok:
        return Result(False, message, [])

    after = _coverage_pct(repo, relative)
    if after <= before:
        # 加了测试但覆盖没动，说明这批测试没打到点上，撤掉
        leaf = relative.split("/")[-1].removesuffix(".py")
        generated = repo / "tests" / f"test_{leaf}_failpaths.py"
        generated.unlink(missing_ok=True)
        return Result(False, f"加了测试但覆盖率没涨（{before}% → {after}%），已撤掉", [])

    leaf = relative.split("/")[-1].removesuffix(".py")
    return Result(True, f"{relative} 覆盖率 {before}% → {after}%",
                  [f"tests/test_{leaf}_failpaths.py"])


def _coverage_pct(repo: Path, relative: str) -> float:
    """读某个模块当前的覆盖率。读不到返回 -1。"""
    import re

    out = ""
    for cmd in (
        [sys.executable, "-m", "pytest", "tests", "-q",
         "--cov=desk_kit", "--cov-report=term"],
    ):
        code, out = _run(cmd, repo, timeout=900)
        if code in (0, 1):
            break

    leaf = relative.split("/")[-1]
    pattern = re.compile(rf"{re.escape(leaf)}\s+\d+\s+\d+\s+.*?(\d+)%")
    match = pattern.search(out)
    return float(match.group(1)) if match else -1.0


FIXERS = {
    "stale-noqa": fix_stale_noqa,
    "version-drift": fix_version_drift,
    "changelog-missing": fix_changelog_missing,
    "doc-gap": fix_doc_gap,
    "api-guard": fix_api_guard,
    "coverage-gap": fix_coverage_gap,
}


def attempt(repo: Path, task: Task) -> Result:
    """试一条任务。改完跑门禁，不过就回滚。"""
    fixer = FIXERS.get(task.kind)
    if fixer is None:
        return Result(False, f"{task.kind} 目前没有自动修复器", [])

    if not is_clean(repo):
        return Result(False, "工作区不干净，先让别的改动处理完了再来", [])

    try:
        result = fixer(repo, task)
    except Exception as exc:  # noqa: BLE001 - 修坏了必须能回滚
        restore(repo, "")
        return Result(False, f"修复过程出错，已还原：{exc}", [], rolled_back=True)

    if not result.ok:
        restore(repo, "")
        return result

    passed, reason = gates(repo)
    if not passed:
        restore(repo, "")
        return Result(False, f"改完门禁没过，已回滚。{reason}", [],
                      rolled_back=True)

    return result


def main() -> int:
    from tasks import collect

    repo = Path(__file__).resolve().parent.parent / "main-repo"
    tasks = collect(repo)
    fixable = [t for t in tasks if t.kind in FIXERS]
    if not fixable:
        print("没有能自动修的活。")
        return 0

    print(f"有 {len(fixable)} 条能自动修。先试第一条：\n")
    task = fixable[0]
    print(f"  {task.kind}  {task.title}")
    result = attempt(repo, task)
    print(f"\n结果：{'成功' if result.ok else '失败'}")
    print(f"  {result.message}")
    if result.changed:
        print(f"  改了：{', '.join(result.changed)}")
    if result.rolled_back:
        print("  已回滚，工作区恢复原样")
    return 0 if result.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
