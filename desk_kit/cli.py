"""命令行入口。四个子命令，一套参数。

desk-kit port  /  git  /  env  /  boot
每个都能 --json，都能 --help，退出码统一。
"""

from __future__ import annotations

import argparse
import sys

from desk_kit import __version__
from desk_kit.commands import boot, env, git, path, port
from desk_kit.util.output import reconfigure_stdout

COMMANDS = {
    "port": (port, "谁占着端口"),
    "path": (path, "PATH 里哪几条是废的"),
    "git": (git, "提交前该看的那几眼"),
    "env": (env, ".env 缺什么、能不能提交"),
    "boot": (boot, "项目起不来时先查这个"),
}

EPILOG = """\
例子：
  desk-kit port 3000                    看谁占着 3000
  desk-kit port 3000 --kill --apply     确认后结束它
  desk-kit path --scope user            看用户级 PATH 里有没有废条目
  desk-kit git --intent "改登录提示"     看这次改动有没有跑题
  desk-kit boot . --port 8080           起项目前先查一遍
  desk-kit env --json                   给脚本用的输出
"""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="desk-kit",
        description="排查开发环境里那些说不清的小毛病。默认只看，加 --apply 才动手。",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--version", action="version", version=f"desk-kit {__version__}")
    sub = parser.add_subparsers(dest="command", metavar="<命令>")
    sub.required = False

    for name, (module, help_text) in COMMANDS.items():
        sub.add_parser(
            name,
            help=help_text,
            description=module.build_parser().description,
            add_help=False,
        )

    return parser


def main(argv: list[str] | None = None) -> int:
    reconfigure_stdout()
    argv = list(sys.argv[1:] if argv is None else argv)

    if not argv or argv[0] in ("-h", "--help"):
        print(build_parser().format_help(), end="")
        return 0

    if argv[0] == "--version":
        print(f"desk-kit {__version__}")
        return 0

    name, rest = argv[0], argv[1:]
    if name not in COMMANDS:
        print(f"没有这个命令：{name}", file=sys.stderr)
        print(f"可用的：{'、'.join(COMMANDS)}", file=sys.stderr)
        return 2

    module, _ = COMMANDS[name]
    return module.main(rest)


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = ["COMMANDS", "build_parser", "main"]
