"""无人值守循环：一次运行只做一件事，做完记账，失败就停。

设计原则：
1. 一次运行最多推一次代码，推之前所有门禁必须全绿。
2. 任何一步失败都写进状态文件并停下，不在坏状态上继续。
3. 所有动作带时间戳落日志，事后能查。
4. 没有可做的事就正常退出，不当成失败。

状态存在 state.json，日志追加到 logs/。
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import time
import traceback
from datetime import datetime, timezone, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent
STATE_FILE = ROOT / "state.json"
LOG_DIR = ROOT / "logs"

# 定位仓库的逻辑只在 paths.py 里写一次。
# 之前这里和 tasks.py 各写一份，两处都因为假设了 autopilot 的摆放位置而出错。
from paths import find_repo  # noqa: E402

REPO = find_repo(ROOT)
CST = timezone(timedelta(hours=8))

# 推送重试：网络抖动不该让已经做好的工作白费
PUSH_ATTEMPTS = 3
PUSH_RETRY_WAIT = 20

# 本机系统代理。gh 会自己读系统代理，git 不会 ——
# 实测：代理开着（127.0.0.1:7890）、HTTP_PROXY 环境变量为空时，
# git push 全部 443 超时，而 gh api 一切正常。
# 这里主动探测一次，探到就临时挂到 git 上（用 -c，不动全局配置）。
PROXY_CANDIDATES = ["http://127.0.0.1:7890", "http://127.0.0.1:7891",
                    "http://127.0.0.1:10809", "http://127.0.0.1:8080"]


def detect_proxy() -> str:
    """找一个活着的本地代理端口。找不到返回空串。"""
    import socket

    for url in PROXY_CANDIDATES:
        host, _, port = url.removeprefix("http://").partition(":")
        try:
            with socket.create_connection((host, int(port)), timeout=1):
                return url
        except (OSError, ValueError):
            continue
    return ""


def git_push(remote: str = "origin") -> tuple[int, str]:
    """推送。自动处理代理与网络重试。"""
    proxy = detect_proxy()
    base = ["git"]
    if proxy:
        base += ["-c", f"http.proxy={proxy}", "-c", f"https.proxy={proxy}"]
        log(f"检测到代理 {proxy}，本次推送挂上", stage="push")

    last = ""
    for attempt in range(1, PUSH_ATTEMPTS + 1):
        code, out = run([*base, "push", remote, "HEAD"], cwd=REPO, timeout=180)
        if code == 0:
            log(f"已推送（第 {attempt} 次尝试）", stage="push")
            return 0, out
        last = out[-300:]
        networky = ("Could not connect" in out or "timed out" in out
                    or "unable to access" in out or "hung up" in out)
        if networky and attempt < PUSH_ATTEMPTS:
            log(f"推送失败（第 {attempt}/{PUSH_ATTEMPTS} 次，网络问题），"
                f"{PUSH_RETRY_WAIT} 秒后重试", stage="push")
            time.sleep(PUSH_RETRY_WAIT)
            continue
        break
    return 1, last


def now() -> str:
    return datetime.now(CST).strftime("%Y-%m-%d %H:%M:%S")


def log(message: str, *, stage: str = "-") -> None:
    LOG_DIR.mkdir(exist_ok=True)
    line = f"[{now()}] [{stage}] {message}"
    print(line, flush=True)
    with (LOG_DIR / f"{datetime.now(CST):%Y-%m}.log").open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")


def load_state() -> dict:
    if not STATE_FILE.exists():
        return {"round": 0, "stage": "idle", "consecutive_failures": 0,
                "history": [], "locked": False}
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {"round": 0, "stage": "idle", "consecutive_failures": 0,
                "history": [], "locked": True, "note": "state.json 读不出来，锁住不动"}


def save_state(state: dict) -> None:
    STATE_FILE.write_text(
        json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def run(cmd: list[str], *, cwd: Path | None = None, timeout: int = 600) -> tuple[int, str]:
    try:
        result = subprocess.run(
            cmd, cwd=str(cwd or REPO), capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout,
            # pythonw.exe 没有控制台，子进程继承不到有效标准流句柄。
            # 实测：不显式给 stdin，pytest 会卡住不返回，整轮超时。
            stdin=subprocess.DEVNULL,
        )
        return result.returncode, (result.stdout + result.stderr).strip()
    except subprocess.TimeoutExpired:
        return 124, f"超时（{timeout}s）：{' '.join(cmd)}"
    except (OSError, subprocess.SubprocessError) as exc:
        return 125, f"跑不起来：{exc}"


# ---------------------------------------------------------------- 门禁

GATES = [
    ("ruff", [sys.executable, "-m", "ruff", "check", "desk_kit", "tests"]),
    ("mypy", [sys.executable, "-m", "mypy", "desk_kit"]),
    ("pytest", [sys.executable, "-m", "pytest", "tests", "-q"]),
]


def run_gates() -> tuple[bool, list[str]]:
    """三道门禁。任何一道失败就不许推。"""
    failures: list[str] = []
    for name, cmd in GATES:
        code, output = run(cmd)
        if code != 0:
            log(f"门禁 {name} 未通过：{output[-800:]}", stage="gate")
            failures.append(name)
        else:
            tail = output.strip().splitlines()[-1] if output.strip() else "ok"
            log(f"门禁 {name} 通过：{tail}", stage="gate")
    return not failures, failures


# ---------------------------------------------------------------- 巡检

def collect_signals() -> dict:
    """收集外部反馈。拿不到就记空，不当成失败。"""
    signals = {"issues": [], "stars": 0, "forks": 0, "open_prs": 0}
    code, out = run(["gh", "api", "repos/2269368806/desk-kit"], timeout=60)
    if code == 0:
        try:
            data = json.loads(out)
            signals["stars"] = data.get("stargazers_count", 0)
            signals["forks"] = data.get("forks_count", 0)
            signals["open_prs"] = data.get("open_issues_count", 0)
        except json.JSONDecodeError:
            pass
    code, out = run(
        ["gh", "issue", "list", "--repo", "2269368806/desk-kit",
         "--state", "open", "--limit", "20", "--json", "number,title"], timeout=60)
    if code == 0:
        try:
            signals["issues"] = json.loads(out)
        except json.JSONDecodeError:
            pass
    return signals


def has_work_to_do(signals: dict) -> tuple[bool, str]:
    """判断这一轮有没有值得动手的事。"""
    if signals["issues"]:
        return True, f"有 {len(signals['issues'])} 个未处理 issue"
    return False, "没有外部反馈"


def find_internal_work() -> tuple[list, str]:
    """外部没反馈时，从自己代码库里找可机器判定的活。"""
    import tasks as taskmod

    found = taskmod.collect(REPO)
    fixable = [t for t in found if t.kind in FIXABLE_KINDS]
    if not fixable:
        if found:
            blocked = sorted({t.kind for t in found})
            # 有活但都修不了，和「没有活」是两件事，必须分开说。
            # 混成一个「无事可做」会让巡检看起来一直健康，其实已经停摆了。
            return [], f"池子里 {len(found)} 条，但都属于 {'、'.join(blocked)}，机器修不了"
        return [], "池子是空的"
    return fixable, f"池子里 {len(found)} 条，其中 {len(fixable)} 条能自动修"


FIXABLE_KINDS = {"stale-noqa", "version-drift", "changelog-missing",
                 "doc-gap", "api-guard"}


def do_one_repair() -> tuple[str, str]:
    """修一条。修完过门禁，过了就提交推上去。

    返回 (结果, 说明)。结果有三种：
      "pushed"      改了，推送成功
      "rolled-back" 改了，推送失败，已退回原状
      "none"        没有可做的活
    """
    import repair

    fixable, reason = find_internal_work()
    log(f"内部任务：{reason}", stage="plan")
    if not fixable:
        return "none", reason

    task = fixable[0]
    log(f"下手：{task.kind} — {task.title}", stage="act")
    result = repair.attempt(REPO, task)
    if not result.ok:
        log(f"没修成：{result.message}", stage="act")
        return "none", result.message

    log(f"修好了：{result.message}", stage="act")

    # 记下提交前的 HEAD。推送失败要回到这里，而不是只还原工作区 ——
    # 只做 git checkout 会留下一个没人知道的本地提交（实测踩过这个坑）。
    code, before = run(["git", "rev-parse", "HEAD"], cwd=REPO)
    if code != 0:
        return "none", "读不到当前提交"

    ok, message = commit_and_push(task, result)
    if not ok:
        rolled = _rollback_to(before.strip())
        detail = f"改了但没能推上去，{'已回滚到 ' + before.strip()[:7] if rolled else '回滚失败'}：{message}"
        return "rolled-back", detail

    return "pushed", f"{result.message}；{message}"


def _rollback_to(commit: str) -> bool:
    """把本地退回某个提交。推送失败、或者提交后发现不对，都用这个。"""
    code, out = run(["git", "reset", "--hard", commit], cwd=REPO)
    if code != 0:
        log(f"回滚失败：{out[-300:]}", stage="crash")
        return False
    log(f"已回滚到 {commit[:7]}", stage="rollback")
    return True


def commit_and_push(task: object, result: object) -> tuple[bool, str]:
    """提交并推送。只推一条，不做 force。"""
    kind = getattr(task, "kind", "unknown")
    title = getattr(task, "title", "")
    message = (
        f"autopilot: {kind} — {title}\n\n"
        f"由无人值守循环自动修复。改动前后都跑过 ruff / mypy / pytest，"
        f"门禁不全绿不会提交。\n"
    )
    msg_file = ROOT / "_commit_msg.tmp"

    code, out = run(["git", "add", "-A"], cwd=REPO)
    if code != 0:
        return False, f"git add 失败：{out[-200:]}"

    code, out = run(["git", "status", "--porcelain"], cwd=REPO)
    if not out.strip():
        return False, "没有实际改动"

    msg_file.write_text(message, encoding="utf-8")
    try:
        code, out = run(["git", "commit", "-F", str(msg_file)], cwd=REPO)
        if code != 0:
            return False, f"git commit 失败：{out[-200:]}"
        log(f"已提交：{out.splitlines()[0] if out else 'ok'}", stage="push")

        code, out = git_push()
        if code == 0:
            return True, "已提交并推送"
        return False, f"git push 失败：{out}"
    finally:
        msg_file.unlink(missing_ok=True)


# ---------------------------------------------------------------- 主流程

def main() -> int:
    state = load_state()
    if state.get("locked"):
        log(f"状态被锁住，不动：{state.get('note', '未知原因')}", stage="guard")
        return 0

    state["round"] = int(state.get("round", 0)) + 1
    log(f"第 {state['round']} 轮开始", stage="round")

    try:
        signals = collect_signals()
        log(f"信号：{signals['stars']} star / {signals['forks']} fork / "
            f"{len(signals['issues'])} issue", stage="signal")

        # 先跑门禁。仓库本身不健康的话，做什么都是白做。
        state["stage"] = "gating"
        passed, failures = run_gates()
        if not passed:
            state["consecutive_failures"] = int(state.get("consecutive_failures", 0)) + 1
            state["stage"] = f"gate-failed:{','.join(failures)}"
            log(f"门禁未过，本轮什么都不做。连续失败 {state['consecutive_failures']} 次",
                stage="gate")
            if state["consecutive_failures"] >= 3:
                state["locked"] = True
                state["note"] = "连续 3 轮门禁失败，需要人来看"
                log("连续失败达到 3 次，锁住，等人工处理", stage="guard")
            save_state(state)
            return 1
        log("三道门禁全过。", stage="gate")

        # 有外部反馈就记下来，但这一版还不自动改代码。
        # 只做「有确定对错」的内部任务。
        # 结果分三种：pushed（改了也推了）/ rolled-back（改了但推失败，已撤回）
        # / none（压根没活干）。三者不能混成一个「worked」布尔。
        outcome = "none"
        message = ""
        if not signals["issues"]:
            outcome, message = do_one_repair()

        state["stage"] = {"pushed": "pushed",
                          "rolled-back": "rolled-back",
                          "none": "idle"}[outcome]
        # 只有推送成功才算这一轮成功；回滚说明链路有问题，得计一次失败
        state["consecutive_failures"] = (
            int(state.get("consecutive_failures", 0)) + 1
            if outcome == "rolled-back" else 0
        )
        state["last_run"] = now()
        state["history"].append({
            "round": state["round"],
            "at": now(),
            "stars": signals["stars"],
            "issues": len(signals["issues"]),
            "outcome": outcome,
            "action": message[:200] if message else "no-op",
        })
        state["history"] = state["history"][-50:]
        save_state(state)

        label = {"pushed": "改好并推送了", "rolled-back": "改了但推失败，已撤回",
                 "none": "无事可做"}[outcome]
        log(f"本轮结束：{label}", stage="done")
        if outcome == "rolled-back" and state["consecutive_failures"] >= 3:
            state["locked"] = True
            state["note"] = "连续 3 轮推送失败，通常是凭据或网络问题"
            save_state(state)
            log("连续 3 轮推送失败，锁住等人工", stage="guard")
        return 0 if outcome != "rolled-back" else 1

    except Exception as exc:  # noqa: BLE001 - 无人值守最怕的是静默死掉
        state["consecutive_failures"] = int(state.get("consecutive_failures", 0)) + 1
        state["stage"] = f"crashed:{type(exc).__name__}"
        log(f"崩了：{exc}\n{traceback.format_exc()}", stage="crash")
        save_state(state)
        return 2


if __name__ == "__main__":
    _ = shutil
    raise SystemExit(main())
