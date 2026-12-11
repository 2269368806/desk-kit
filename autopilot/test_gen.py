"""补测试：从覆盖率缺口反推该测什么，生成测试，由门禁判定对错。

## 一段自我否定的记录

第一版想的是「把每个公开函数按最简参数调一次」。写出来之后看了下成品，
发现它是个坏东西：

    result = fn(entries=None)
    ...
    assert result is not None or result is None    # 永真

这种测试会造成三个后果，一个比一个坏：
1. 几乎什么分支都覆盖不到（传 None 通常第一行就抛 TypeError，被 except 吞掉）
2. 覆盖率数字会涨，门禁因此放行，但实际没测到任何东西
3. 以后有人看覆盖率报告，会以为这块测过了

**虚增的覆盖率比空白更危险。** 所以这条路整个废掉。

## 现在做什么

只做机械可判定、且不会说谎的两件事：

- 模块能导入（抓得住语法错、循环导入、平台缺失依赖）
- 公开 API 的名字和签名跟文档一致（抓得住删函数、改签名不改调用方）

这两条产生的覆盖很少，但它说的是真话。覆盖率缺口仍旧靠人手补，
生成器只在测试文件里写明「这是接口约束，不是覆盖率补丁」，不冒充完整测试。
"""

from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path


@dataclass
class PublicSymbol:
    name: str
    kind: str        # "function" / "class"
    params: list[str]


def read_public_symbols(module_path: Path) -> list[PublicSymbol]:
    """用 ast 抠出模块里所有公开符号。不执行代码。"""
    try:
        tree = ast.parse(module_path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, SyntaxError):
        return []

    found: list[PublicSymbol] = []
    for node in tree.body:  # 只看顶层，不看嵌套定义
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.name.startswith("_"):
                continue
            params = [a.arg for a in node.args.args if a.arg not in {"self", "cls"}]
            found.append(PublicSymbol(name=node.name, kind="function", params=params))
        elif isinstance(node, ast.ClassDef):
            if node.name.startswith("_"):
                continue
            found.append(PublicSymbol(name=node.name, kind="class", params=[]))
    return found


def module_to_import_path(relative: str) -> str:
    """desk_kit/commands/path.py -> desk_kit.commands.path"""
    return relative.replace("\\", "/").removesuffix(".py").replace("/", ".")


def generate(repo: Path, relative: str) -> str | None:
    """生成接口约束测试。写不出来就 None。"""
    module_path = repo / relative
    if not module_path.is_file():
        return None

    symbols = read_public_symbols(module_path)
    if not symbols:
        return None

    module_leaf = relative.split("/")[-1].removesuffix(".py")
    test_name = f"test_{module_leaf}_api.py"
    if (repo / "tests" / test_name).is_file():
        return None

    import_path = module_to_import_path(relative)

    lines: list[str] = [
        f'"""{relative} 的公开接口约束。',
        "",
        "由无人值守循环生成。它只做两件事：",
        "  1. 这个模块能被导入（抓语法错、循环导入、平台缺失依赖）",
        "  2. 下面这些名字仍然存在，签名没有悄悄变少（抓删函数、改签名不改调用方）",
        "",
        "这不是覆盖率补丁。函数内部的行为没有测，",
        "这里全部通过也不代表逻辑是对的。",
        '"""',
        "",
        "from __future__ import annotations",
        "",
        "import inspect",
        "",
        f"import {import_path} as module",
        "",
        "",
        "def test_module_imports() -> None:",
        f'    """{relative} 能被导入。"""',
        "    assert module is not None",
        "",
        "",
    ]

    for symbol in symbols:
        lines.extend([
            f"def test_{symbol.name}_exists() -> None:",
            f'    """{symbol.name} 仍然存在于模块顶层。"""',
            f"    assert hasattr(module, {symbol.name!r})",
            # 直接属性访问，不用 getattr —— ruff 的 B009 会拦后者
            f"    assert callable(module.{symbol.name})",
            "",
            "",
        ])
        if symbol.kind == "function" and symbol.params:
            expected = len(symbol.params)
            lines.extend([
                f"def test_{symbol.name}_parameter_count() -> None:",
                f'    """{symbol.name} 的参数没有变少。"""',
                f"    sig = inspect.signature(module.{symbol.name})",
                f"    assert len(sig.parameters) >= {expected}",
                "",
                "",
            ])

    return "\n".join(lines)


def write_test(repo: Path, relative: str) -> tuple[bool, str]:
    """生成并写入。返回 (是否写了, 说明)。"""
    content = generate(repo, relative)
    if content is None:
        return False, f"{relative} 没有可生成的接口约束（纯数据模块或已有测试）"

    module_leaf = relative.split("/")[-1].removesuffix(".py")
    test_path = repo / "tests" / f"test_{module_leaf}_api.py"
    test_path.parent.mkdir(exist_ok=True)
    test_path.write_text(content, encoding="utf-8")
    return True, f"写入 tests/test_{module_leaf}_api.py"


if __name__ == "__main__":
    import sys

    if len(sys.argv) < 2:
        print("用法: python test_gen.py <仓库> [相对路径]")
        raise SystemExit(2)
    repo = Path(sys.argv[1]).resolve()
    rel = sys.argv[2] if len(sys.argv) > 2 else "desk_kit/commands/path.py"
    print(f"模块: {rel}")
    symbols = read_public_symbols(repo / rel)
    print(f"公开符号: {[(s.name, s.kind, len(s.params)) for s in symbols]}")
    ok, msg = write_test(repo, rel)
    print(f"{'已写' if ok else '未写'}: {msg}")
