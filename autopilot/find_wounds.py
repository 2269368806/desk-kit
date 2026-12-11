"""换一种方式找机会：不从品类出发，从「现有项目的伤口」出发。

前一个评估器在通用品类里搜，结论全是红海 —— 这是正常的，
因为通用品类早就被瓜分完了。真正的空白通常长这样：

1. 头部项目 star 很高，但 open issue 一大堆且长期没人回 —— 说明有人要，现有方案没满足
2. issue 里反复出现同一类抱怨 —— 那就是产品缺口
3. 中文用户的需求，英文项目不覆盖 —— 语言差
4. 平台差：只支持一个平台，另一个平台的人只能用半成品

这个方法不猜需求，直接去翻别人的 issue。
"""

from __future__ import annotations

import json
import subprocess
import urllib.parse
from dataclasses import dataclass, field


def _utf8_stdout() -> None:
    """只在当脚本跑的时候改编码。被 import 时不要动别人的 stdout。"""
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
class Wound:
    """现有项目的一个伤口。"""

    repo: str
    stars: int
    open_issues: int
    title: str
    url: str
    labels: list[str] = field(default_factory=list)
    comments: int = 0
    age_days: int = 0

    @property
    def is_neglected(self) -> bool:
        """star 高、issue 多、还没人回 —— 典型的产品缺口信号。"""
        return self.stars >= 300 and self.comments == 0 and self.age_days >= 90


def find_neglected_issues(keywords: list[str], *, min_stars: int = 300,
                          min_comments: int = 3, max_age_days: int = 1095,
                          pages: int = 3, limit_per_query: int = 8) -> list[Wound]:
    """搜 issue：高星项目里有人在意、但一直没解决的问题。

    条件收紧的原因（上一版踩过的坑）：
    - 只要 comments:0 会捞出一堆十年前迁移过来的化石，那不是「没人理」，是「库早就凉了」
    - 不设年龄上限会混进非产品问题（比如「怎么给 issue 附件」）
    - 真正有价值的信号是：有人讨论过（评论 ≥3）、拖了很久（90 天到 3 年）、还没关

    为什么要翻多页：GitHub 搜索按相关性排序，第一页几乎全是几百 star 的小项目。
    只翻一页再要求 min_stars=300，等于什么都没捞到 —— 上一版就是这样空手而归的。
    """
    wounds: list[Wound] = []
    seen: set[str] = set()
    checked_repos: dict[str, dict | None] = {}

    for keyword in keywords:
        q = urllib.parse.quote(f"{keyword} is:issue is:open comments:>={min_comments}")
        for page in range(1, pages + 1):
            data = gh(f"search/issues?q={q}&sort=comments&order=desc"
                      f"&per_page=30&page={page}")
            if not data or not data.get("items"):
                break
            for item in data.get("items", [])[:limit_per_query]:
                repo_url = item.get("repository_url", "")
                repo = "/".join(repo_url.split("/")[-2:]) if repo_url else ""
                key = f"{repo}#{item.get('number')}"
                if not repo or key in seen:
                    continue
                seen.add(key)

                age = _age(item.get("created_at", ""))
                if age > max_age_days or age < 90:
                    continue

                if repo not in checked_repos:
                    checked_repos[repo] = gh(f"repos/{repo}")
                repo_info = checked_repos[repo]
                if not repo_info:
                    continue
                stars = repo_info.get("stargazers_count", 0)
                if stars < min_stars or repo_info.get("archived"):
                    continue

                wounds.append(Wound(
                    repo=repo,
                    stars=stars,
                    open_issues=repo_info.get("open_issues_count", 0),
                    title=item.get("title", "")[:110],
                    url=item.get("html_url", ""),
                    labels=[lb["name"] for lb in item.get("labels", [])],
                    comments=item.get("comments", 0),
                    age_days=age,
                ))
    return wounds


def _age(iso: str) -> int:
    """算一下这个 issue 躺了多久。"""
    from datetime import datetime, timezone
    if not iso:
        return 0
    try:
        then = datetime.strptime(iso, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return 0
    return (datetime.now(timezone.utc) - then).days


KEYWORDS = [
    "windows does not work",
    "cn encoding",
    "gbk encoding",
    "chinese characters",
    "cross platform support",
    "terminal encoding",
]


def main() -> int:
    print("去翻别人的 issue，找「有人在意但没解决」的诉求……\n")
    wounds = find_neglected_issues(KEYWORDS)
    if not wounds:
        print("没找到符合条件的。")
        print("条件：高星项目、非归档、有 ≥3 条讨论、拖了 90 天到 3 年、还没关。")
        return 0

    # 按讨论热度排：讨论越多说明越多人需要
    wounds.sort(key=lambda w: (w.comments, w.stars), reverse=True)
    print(f"找到 {len(wounds)} 条：\n")
    for w in wounds[:20]:
        tags = f" [{', '.join(w.labels[:2])}]" if w.labels else ""
        print(f"  {w.stars:>6}★  {w.repo:<40}")
        print(f"          {w.title}")
        print(f"          {w.comments} 条讨论，躺了 {w.age_days} 天{tags}")
        print(f"          {w.url}")

    print("\n这些是「有人在意但一直没解决」的位置。")
    print("要确认的：作者是想做做不动、还是明确不做、还是已经有人在做但没合。")
    return 0


if __name__ == "__main__":
    _utf8_stdout()
    raise SystemExit(main())