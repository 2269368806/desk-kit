"""找缺口的第三条路，也是最可靠的一条。

不猜需求、不翻 issue，直接看市场供给的形状：

如果一个细分类目里，star 榜首只有几百甚至几十，
但同一类目下有几十个仓库在竞争 —— 说明需求被很多人独立验证过
（不然不会有几十个人各自写一个），而供给很弱（没人做到千星）。
这就是最好的进入位置。

反过来，head 上万星的类目，进去了就是给人当分母。

输出三个清单：
  A 需求真实但供给弱（值得进）
  B 被瓜分完了（别进）
  С 伪需求（很多仓库但全是 0 star，说明写了没人用）
"""

from __future__ import annotations

import json
import subprocess
import urllib.parse
from dataclasses import dataclass


def _utf8_stdout() -> None:
    import io
    import sys
    if sys.stdout.encoding and sys.stdout.encoding.lower().startswith("utf"):
        return
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")


def gh(path: str) -> dict | None:
    try:
        p = subprocess.run(["gh", "api", path], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=60)
        if p.returncode != 0:
            return None
        return json.loads(p.stdout)
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError):
        return None


@dataclass
class Niche:
    """一个细分类目的供给形状。"""

    keyword: str
    count: int          # 同类仓库数 = 有多少人独立认为这需求存在
    top_stars: int      # 榜首 star = 现有供给做到多高
    top_name: str
    median_stars: int = 0   # 中位数 star，看整体质量
    tail_stars: int = 0     # 第 20 名，看长尾

    def shape(self) -> str:
        """给这个类目归类。"""
        if self.count < 5:
            return "太窄"          # 样本太少，判断不了
        if self.top_stars >= 3000:
            return "已被瓜分"      # 头部太强，进去是分母
        if self.top_stars <= 50:
            return "伪需求"        # 大家都写了但没人用
        if self.count >= 20 and self.top_stars < 1000:
            return "供给弱"        # 很多人认为要，但没人做到千星 ← 最好的位置
        return "中间地带"


def probe(keywords: list[str]) -> list[Niche]:
    niches: list[Niche] = []
    for kw in keywords:
        q = urllib.parse.quote(kw)
        data = gh(f"search/repositories?q={q}&sort=stars&order=desc&per_page=20")
        if not data:
            continue
        items = data.get("items", [])
        if not items:
            continue
        stars = [i["stargazers_count"] for i in items]
        niches.append(Niche(
            keyword=kw,
            count=data.get("total_count", 0),
            top_stars=stars[0],
            top_name=items[0]["full_name"],
            median_stars=stars[len(stars) // 2],
            tail_stars=stars[-1],
        ))
    return niches


# 全部限定在「终端里干活的开发者工具」这个大类里，
# 因为这是我现在这套代码能力能覆盖的范围，跨太远就是外行。
KEYWORDS = [
    "port killer cli",
    "port scanner local",
    "env file checker",
    "dotenv cli",
    "git hook manager",
    "git commit linter",
    "large file git check",
    "encoding detection cli",
    "charset detect cli",
    "mojibake",
    "windows dev setup",
    "windows environment check",
    "dev environment doctor",
    "project health check",
    "repo linter",
    "todo scanner",
    "line ending normalize",
    "json formatter cli",
    "log trim cli",
    "shell path check",
    "python project bootstrap",
    "cli toolkit developer",
]


def main() -> int:
    print("探测细分类目的供给形状……\n")
    niches = probe(KEYWORDS)
    niches.sort(key=lambda n: n.top_stars)

    print(f"{'类目':<32} {'同类':>6} {'榜首':>7} {'中位':>6} {'第20':>6}  形状")
    print("-" * 92)
    for n in niches:
        print(f"{n.keyword:<32} {n.count:>6} {n.top_stars:>7} "
              f"{n.median_stars:>6} {n.tail_stars:>6}  {n.shape()}")

    good = [n for n in niches if n.shape() == "供给弱"]
    print("\n" + "=" * 92)
    if good:
        print("\n值得进的位置（很多人认为要，但没人做到千星）：\n")
        for n in sorted(good, key=lambda x: (-x.count, x.top_stars)):
            print(f"  {n.keyword}")
            print(f"    {n.count} 个同类在写，榜首只有 {n.top_stars}★ ({n.top_name})")
            print(f"    中位数 {n.median_stars}★，第 20 名 {n.tail_stars}★")
    else:
        print("\n没有「供给弱」的类目。这说明这个大类里能想到的位置都被占了。")

    crowded = [n for n in niches if n.shape() == "已被瓜分"]
    if crowded:
        print(f"\n已被瓜分（别进）：{', '.join(n.keyword for n in crowded)}")

    fake = [n for n in niches if n.shape() == "伪需求"]
    if fake:
        print(f"\n伪需求（有人写没人用）：{', '.join(n.keyword for n in fake)}")
    return 0


if __name__ == "__main__":
    _utf8_stdout()
    raise SystemExit(main())