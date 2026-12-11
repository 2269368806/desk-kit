"""找下一个项目：用真实数据给候选方向打分，不靠感觉。

打分维度都是能从 GitHub API 直接拉到的数，不是主观判断：
- 需求存在吗：同类项目有多少 star（有 star 说明这个需求是真的）
- 拥挤吗：同样的东西有多少个（太多说明挤不进去）
- 能做吗：最小可用版本需要多少依赖、多少跨平台麻烦
- 重复吗：我自己是不是已经做过了

四个维度各自独立算分，最后加权。这样某一个是错的，不会把整个结论带偏。
"""

from __future__ import annotations

import json
import subprocess
import time
import urllib.parse
from dataclasses import dataclass, field


def gh(path: str) -> dict | None:
    """查 GitHub。失败返回 None，不抛。"""
    try:
        p = subprocess.run(
            ["gh", "api", path], capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=60,
        )
        if p.returncode != 0:
            return None
        return json.loads(p.stdout)
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError):
        return None


@dataclass
class Candidate:
    """一个候选方向。"""

    name: str                      # 简短名
    idea: str                      # 一句话说清做什么
    queries: list[str]             # 多个搜索词，越多越好（见下面 measure 的理由）
    deps: int = 0                  # 最少要几个第三方依赖
    cross_platform_risk: int = 1   # 1 低 / 2 中 / 3 高：三个平台各写一套的麻烦程度
    already_done: bool = False     # 我自己是否已经做过

    # 以下是查完之后填的
    demand: float = 0.0            # 需求强度（0-1）
    crowded: float = 0.0           # 拥挤程度（0-1）
    top_stars: int = 0
    rivals: int = 0
    used_query: str = ""           # 最后采用的是哪个搜索词
    meta: dict = field(default_factory=dict)

    def score(self) -> float:
        """综合分。

        需求强、不拥挤、好做、没做过，分就高。
        关键在于「拥挤」必须是乘法而不是加减：红海里需求再强也没用，
        因为头部项目已经把用户占住了，新产品只能在同一个坑里抢。
        早先用加减法时，需求 1.00 / 拥挤 1.00 的方向反而排第一 —— 那显然是错的。
        """
        build_cost = (self.deps * 0.15) + (self.cross_platform_risk * 0.35)
        ease = max(0.0, 1.0 - build_cost)
        repeat = 0.0 if self.already_done else 1.0
        # 拥挤度把需求分直接打折：300 个同类仓库 → 需求归零
        room = max(0.0, 1.0 - self.crowded)
        return round(self.demand * room * 0.55 + ease * 0.25 + repeat * 0.20, 3)

    def verdict(self) -> str:
        """一句话结论。不许在拥挤的情况下说「没人做透」。"""
        if self.already_done:
            return "已做过"
        if self.crowded >= 0.8:
            return f"红海：{self.rivals} 个同类，头部 {self.top_stars}★，别进"
        if self.rivals == 0:
            return "搜不到同类，可能需求本身不存在，也可能是搜索词不对"
        if self.crowded <= 0.15 and self.demand >= 0.2:
            return f"蓝海：只有 {self.rivals} 个同类，头部仅 {self.top_stars}★"
        if self.top_stars >= 500:
            return f"有人验证过需求（头部 {self.top_stars}★），但同类 {self.rivals} 个"
        return f"需求偏弱：头部只有 {self.top_stars}★"


def measure(candidates: list[Candidate]) -> list[Candidate]:
    """对每个候选查 GitHub，填上需求与拥挤度。

    为什么每个方向配多个搜索词：单个搜索词的命中率极不稳定。
    实测 `dotenv+lint+validator` 返回 0 个，换成 `dotenv` 是 12790 个；
    `encoding+detect+chinese+cli` 返回 0 个，换成 `mojibake fix` 是 103 个。
    如果用第一个词，会把两个真有人要的方向误判成「没需求」然后丢掉。

    所以每个方向跑完所有词，取结果最多的那个当真实值。
    宁可多搜到噪音，也不要因为词写得窄而漏掉整片市场 ——
    后者会让评估器系统性地偏向冷门方向，那个错误比噪音严重得多。
    """
    for cand in candidates:
        if cand.already_done:
            continue

        best: dict | None = None
        best_query = ""
        for query in cand.queries:
            encoded = urllib.parse.quote(query)
            data = gh(f"search/repositories?q={encoded}&sort=stars&order=desc&per_page=20")
            time.sleep(1)  # 搜索接口限速 10 次/分钟
            if not data:
                continue
            if best is None or data.get("total_count", 0) > best.get("total_count", 0):
                best = data
                best_query = query

        if best is None:
            # 全查不到（网络问题等）。给中位数，别当成 0 或 1。
            cand.demand = 0.5
            cand.crowded = 0.5
            cand.meta = {"note": "查询失败，给中位值"}
            continue

        items = best.get("items", [])
        total = best.get("total_count", 0)
        cand.rivals = total
        cand.used_query = best_query
        cand.top_stars = items[0]["stargazers_count"] if items else 0

        # 需求：头部项目拿到多少 star。1000 以上算强需求，封顶 1。
        cand.demand = min(1.0, cand.top_stars / 1000.0)
        # 拥挤：同类仓库数量。超过 300 个说明红海。
        cand.crowded = min(1.0, total / 300.0)
        cand.meta = {
            "top": items[0]["full_name"] if items else "",
            "top_stars": cand.top_stars,
            "rivals": total,
            "query": best_query,
            "sample": [f"{i['stargazers_count']}★ {i['full_name']}" for i in items[:3]],
        }
    return candidates


# ---------------------------------------------------------------- 候选池

CANDIDATES = [
    Candidate(
        name="desk-kit",
        idea="开发环境体检：端口、PATH、提交前检查、配置缺项",
        queries=["developer environment diagnostic cli"],
        deps=0, cross_platform_risk=3, already_done=True,
    ),
    Candidate(
        name="windows-dev-bootstrap",
        idea="Windows 开发环境体检与修复：构建工具、长路径、执行策略、代理",
        queries=[
            "windows dev environment setup",
            "windows development environment checker",
            "windows setup script developer",
        ],
        deps=0, cross_platform_risk=2,
    ),
    Candidate(
        name="repo-hygiene",
        idea="仓库卫生巡检：许可证、锁文件漂移、CI 配置失效、分支保护缺失",
        queries=[
            "repository health check",
            "repo audit cli",
            "project health check tool",
        ],
        deps=0, cross_platform_risk=1,
    ),
    Candidate(
        name="dotenv-doctor",
        idea=".env 全流程体检：键名拼写、值格式、跨环境一致、泄漏检测",
        queries=[
            "dotenv",
            "env validator",
            "dotenv example generator",
            "env file linter",
        ],
        deps=0, cross_platform_risk=1,
    ),
    Candidate(
        name="chinese-encoding-fix",
        idea="中文乱码排查：批量识别真实编码、终端代码页、git 提交编码",
        queries=[
            "encoding detection",
            "charset detector",
            "mojibake fix",
            "garbled text fix",
        ],
        deps=0, cross_platform_risk=2,
    ),
    Candidate(
        name="local-port-dashboard",
        idea="本机端口占用可视化：谁在监听、属于哪个项目、能不能安全结束",
        queries=[
            "port killer",
            "port manager",
            "port monitor developer",
        ],
        deps=0, cross_platform_risk=3,
    ),
    Candidate(
        name="git-hook-pack",
        idea="开箱即用的 git hooks 合集：大文件、密钥、编码、TODO 一次配齐",
        queries=[
            "git hooks",
            "pre-commit hooks",
            "git hooks collection",
        ],
        deps=0, cross_platform_risk=1,
    ),
    Candidate(
        name="ai-diff-audit",
        idea="AI 编码代理的改动审查：看有没有引入静默行为变化",
        queries=[
            "ai code review",
            "llm code review agent",
            "ai diff review",
        ],
        deps=0, cross_platform_risk=1,
    ),
]


def rank() -> list[Candidate]:
    measured = measure([Candidate(**{k: getattr(c, k) for k in (
        "name", "idea", "queries", "deps", "cross_platform_risk", "already_done"
    )}) for c in CANDIDATES])
    return sorted(measured, key=lambda c: c.score(), reverse=True)


def main() -> int:
    print("正在查 GitHub，每个方向一次请求……\n")
    ranked = rank()
    print(f"{'分':>5}  {'方向':<26} {'需求':>5} {'拥挤':>5} {'头部':>7} {'同类':>5}")
    print("-" * 92)
    for cand in ranked:
        print(f"{cand.score():>5.2f}  {cand.name:<26} {cand.demand:>5.2f} "
              f"{cand.crowded:>5.2f} {cand.top_stars:>7} {cand.rivals:>6}")
        print(f"       {cand.idea}")
        print(f"       → {cand.verdict()}")
        if cand.used_query:
            print(f"       采用搜索词：{cand.used_query}")

    todo = [c for c in ranked if not c.already_done]
    if not todo:
        print("\n没有候选。")
        return 0

    best = todo[0]
    print(f"\n分数最高：{best.name}")
    print(f"  {best.idea}")
    print(f"  {best.verdict()}")

    # 分数高不等于该做。只有「蓝海」或「需求被验证过但同类不多」才值得动手。
    worthy = [c for c in todo if c.crowded <= 0.5 and c.demand >= 0.15]
    if not worthy:
        print("\n但都没到值得动手的线：要么是红海，要么需求太弱。")
        print("这一步的正确结论是「暂时没有好方向」，不是硬挑一个做。")
        return 0

    pick = worthy[0]
    print(f"\n值得动手：{pick.name}")
    print(f"  {pick.idea}")
    print(f"  理由：{pick.verdict()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
