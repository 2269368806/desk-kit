"""任务池：从代码库里找可以机器判定对错的活。

不依赖任何模型。判断标准是硬的：
- 覆盖率缺口 → 补上对应测试，pytest 过了就是过了
- 文档与代码对不上 → 能静态比对
- 版本号不一致 → 能静态比对

这些活的特点是「做完有确定结果」，不需要人判断做得好不好。
需要判断力的活（改设计、加功能）不在这个池子里。
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

# 一条任务要能说清：改哪个文件、做什么、做完怎么验证
@dataclass
class Task:
    kind: str                 # 任务类型
    title: str                # 一句话说清
    detail: str               # 具体做什么
    target: str               # 主要涉及的文件
    verify: str               # 做完之后怎么确认成了
    priority: int = 5         # 越小越先做
    meta: dict[str, object] = field(default_factory=dict)

    def key(self) -> str:
        """去重用的稳定标识。同一件事不该反复出现在池子里。"""
        return f"{self.kind}:{self.target}:{self.meta.get('where', '')}"


def _run(cmd: list[str], cwd: Path) -> str:
    try:
        p = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=300)
        return p.stdout + p.stderr
    except (OSError, subprocess.SubprocessError):
        return ""


def find_coverage_gaps(repo: Path, threshold: float = 85.0) -> list[Task]:
    """找出覆盖率明显偏低的模块。每个模块一条任务。"""
    out = _run([sys.executable, "-m", "pytest", "tests", "-q",
                "--cov=desk_kit", "--cov-report=term-missing"], repo)
    tasks: list[Task] = []
    pattern = re.compile(r"^(desk_kit[\\/][\w\\/]+\.py)\s+(\d+)\s+(\d+)\s+.*?(\d+)%", re.M)
    for match in pattern.finditer(out):
        module = match.group(1).replace("\\", "/")
        missed = int(match.group(3))
        pct = int(match.group(4))
        if pct >= threshold or missed == 0:
            continue
        name = Path(module).stem
        tasks.append(Task(
            kind="coverage-gap",
            title=f"{module} 覆盖率 {pct}%，有 {missed} 行没测到",
            detail=f"给 {module} 补失败路径测试，把覆盖率拉起来。",
            target=module,
            verify="pytest 全过，且该模块覆盖率确实上升",
            priority=3 if pct < 75 else 6,
            meta={"pct": pct, "missed": missed, "module": name,
                  "module_file": module},
        ))
    return tasks


def find_version_drift(repo: Path) -> list[Task]:
    """版本号在几个地方写得不一样，是最常见的发布事故。"""
    tasks: list[Task] = []
    init = repo / "desk_kit" / "__init__.py"
    pyproject = repo / "pyproject.toml"
    changelog = repo / "CHANGELOG.md"

    if not (init.is_file() and pyproject.is_file()):
        return tasks

    init_match = re.search(r'__version__\s*=\s*"([^"]+)"', init.read_text(encoding="utf-8"))
    proj_match = re.search(r'^version\s*=\s*"([^"]+)"', pyproject.read_text(encoding="utf-8"), re.M)
    if not (init_match and proj_match):
        return tasks

    init_ver, proj_ver = init_match.group(1), proj_match.group(1)
    if init_ver != proj_ver:
        tasks.append(Task(
            kind="version-drift",
            title=f"版本号不一致：__init__.py 是 {init_ver}，pyproject.toml 是 {proj_ver}",
            detail="两处对齐到同一个版本号。",
            target="desk_kit/__init__.py",
            verify="两处读出来的版本号相同",
            priority=1,
            meta={"init": init_ver, "pyproject": proj_ver},
        ))

    if changelog.is_file():
        text = changelog.read_text(encoding="utf-8")
        if init_ver not in text:
            tasks.append(Task(
                kind="changelog-missing",
                title=f"CHANGELOG 里没有 {init_ver} 这一版",
                detail=f"补一段 {init_ver} 的记录。",
                target="CHANGELOG.md",
                verify=f"CHANGELOG 里能找到 {init_ver}",
                priority=2,
                meta={"version": init_ver},
            ))
    return tasks


def find_doc_gaps(repo: Path) -> list[Task]:
    """README 提到的命令，CLI 里是否真的存在。对不上就是文档过期。"""
    readme = repo / "README.md"
    cli = repo / "desk_kit" / "cli.py"
    if not (readme.is_file() and cli.is_file()):
        return []

    cli_text = cli.read_text(encoding="utf-8")
    commands = set(re.findall(r'^\s+"(\w+)":\s*\(', cli_text, re.M))
    if not commands:
        return []

    readme_text = readme.read_text(encoding="utf-8")
    written = set(re.findall(r"desk-kit (\w+)", readme_text))
    # 过滤掉不是子命令的词
    noise = {"--version", "--help", "--json", "--apply", "--kill", "--intent",
             "--only", "--scope", "--force", "--log", "--lines", "--port",
             "--emit-sample", "--staged", "--max-mb", "--log-lines"}
    documented = {name for name in written if name in commands}
    missing = commands - documented

    if not missing:
        return []
    return [Task(
        kind="doc-gap",
        title=f"README 没写这几个命令：{'、'.join(sorted(missing))}",
        detail="在 README 里补上用法说明，保持和其它命令同样的详细程度。",
        target="README.md",
        verify="README 里每个子命令都有对应说明",
        priority=4,
        meta={"missing": sorted(missing)},
    )]


def find_ignored_noqa(repo: Path) -> list[Task]:
    """noqa 注释如果已经没有对应告警，就是残留，该删。

    但有一类不能动：这个 noqa 确实「多余」，可删掉之后会激活另一条规则。
    典型例子是 `class MIB_TCPROW_OWNER_PID(...):  # noqa: N801` ——
    RUF100 说这个 noqa 没被用到，可删了 N801 立刻报错。
    这种情况下 noqa 不是残留，是必要的豁免。

    判断办法：把 noqa 去掉试跑一次，如果冒出新告警，就不是残留。
    只对候选行做，代价可控。
    """
    out = _run([sys.executable, "-m", "ruff", "check", "desk_kit", "tests",
                "--select", "RUF100", "--output-format", "concise"], repo)
    tasks: list[Task] = []
    for line in out.splitlines():
        if "RUF100" not in line:
            continue
        parts = line.split(":")
        if len(parts) < 3:
            continue
        where = parts[0].replace("\\", "/")
        line_no = parts[1]
        if _noqa_is_load_bearing(repo, where, line_no):
            continue
        tasks.append(Task(
            kind="stale-noqa",
            title=f"多余的 noqa：{line[:80]}",
            detail="这处 noqa 已经没有对应告警了，删掉。",
            target=where,
            verify="ruff 不再报 RUF100，且不引入新告警",
            priority=7,
            meta={"where": line_no},
        ))
    return tasks


def _noqa_is_load_bearing(repo: Path, relative: str, line_no: str) -> bool:
    """去掉这行的 noqa 后会不会冒出新告警。会的话说明它是必要的豁免。

    必须按字节读写，不能用 read_text/write_text ——
    文本模式会把 CRLF 换成 LF，探针跑一趟就在仓库里留下真实改动（踩过）。
    """
    path = repo / relative
    try:
        raw = path.read_bytes()
        text = raw.decode("utf-8")
        newline = "\r\n" if b"\r\n" in raw else "\n"
        lines = text.split(newline)
        index = int(line_no) - 1
        if not (0 <= index < len(lines)):
            return True
        original = lines[index]
        if "noqa" not in original:
            return True
        stripped = re.sub(r"\s*#\s*noqa(?::\s*[\w,\s]+)?", "", original)
        probe = list(lines)
        probe[index] = stripped
        path.write_bytes(newline.join(probe).encode("utf-8"))
        try:
            after = _run([sys.executable, "-m", "ruff", "check", relative,
                          "--output-format", "concise"], repo)
        finally:
            path.write_bytes(raw)
        return any(relative in ln or relative.replace("/", "\\") in ln
                   for ln in after.splitlines() if ln.strip())
    except (OSError, ValueError):
        return True  # 判断不了就当它必要，宁可不删


def find_missing_api_guards(repo: Path) -> list[Task]:
    """找那些没有任何测试护着的模块。

    注意这不等于「覆盖率缺口」。覆盖率缺口要靠人写测试补，
    机器补不了（试过，生成的测试要么永真断言、要么被 except 吞掉，
    只会把覆盖率数字刷上去，比没有更糟）。

    机器能做的是另一件事：给每个模块装一道接口护栏 ——
    模块能被导入、公开名字还在、参数个数没变少。
    它防的是「改代码时不小心删了函数或改了签名」这类回归。

    所以任务名叫 api-guard，不叫 coverage-fix，避免把两件事混为一谈。
    """
    import test_gen

    tests_dir = repo / "tests"
    existing = {p.stem for p in tests_dir.glob("test_*.py")} if tests_dir.is_dir() else set()

    tasks: list[Task] = []
    for module_path in sorted((repo / "desk_kit").rglob("*.py")):
        if module_path.name in {"__init__.py", "__main__.py"}:
            continue
        relative = module_path.relative_to(repo).as_posix()
        leaf = module_path.stem
        if f"test_{leaf}_api" in existing or f"test_{leaf}" in existing:
            continue
        if not test_gen.read_public_symbols(module_path):
            continue
        tasks.append(Task(
            kind="api-guard",
            title=f"{relative} 没有接口护栏",
            detail="生成一份接口约束测试：模块能导入、公开名字还在、参数个数没变少。",
            target=relative,
            verify="新测试通过，且原有测试不受影响",
            priority=8,
            meta={"module": relative},
        ))
    return tasks


def collect(repo: Path) -> list[Task]:
    """汇总所有来源，按优先级排序，按 key 去重。"""
    tasks: list[Task] = []
    for finder in (find_version_drift, find_coverage_gaps,
                   find_doc_gaps, find_ignored_noqa, find_missing_api_guards):
        try:
            tasks.extend(finder(repo))
        except Exception:  # noqa: BLE001 - 一个来源出错不该让整轮停摆
            continue

    seen: set[str] = set()
    unique: list[Task] = []
    for task in sorted(tasks, key=lambda t: (t.priority, t.title)):
        key = task.key()
        if key in seen:
            continue
        seen.add(key)
        unique.append(task)
    return unique


def main() -> int:
    from paths import find_repo

    repo = find_repo()
    tasks = collect(repo)
    if not tasks:
        print("池子是空的。")
        return 0
    print(f"找到 {len(tasks)} 条活：\n")
    for index, task in enumerate(tasks, 1):
        print(f"{index}. [{task.priority}] {task.kind}  {task.title}")
        print(f"    改: {task.target}")
        print(f"    验: {task.verify}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
