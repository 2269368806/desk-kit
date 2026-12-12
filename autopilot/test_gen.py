"""补测试：专门吃「错误分支」和「平台分支」，这是覆盖率缺口的主要来源。

## 为什么第一版废掉了

第一版是「每个公开函数传 None 调一次」。看下成品就知道不行：

    result = fn(entries=None)
    except (TypeError, ...): return
    assert result is not None or result is None    # 永真

传 None 基本在函数第一行就抛 TypeError，被 except 吞掉。
结果：零分支覆盖，但覆盖率数字会涨，门禁因此放行。
**虚增的覆盖率比空白更危险**，所以整条路废掉。

## 现在做什么

覆盖率缺口绝大多数不是「函数没被调用」，而是「调用了但没走到失败路径」。
实测本项目的缺口分布：

- 写文件失败 / 注册表写不进（OSError 分支）
- 非 Windows 平台（_write_persistent 走另一条 return）
- 读不到状态文件（JSONDecodeError 分支）
- 子命令分发到错误名字（EXIT 2 分支）

这些都能机械化：**找函数体里 except 块绑定的异常类型，
生成一个「故意抛这个异常」的 mock，再把函数调一遍。**

这样测的是真分支，不是永真断言。断言的也是真东西：
「这个函数在依赖失败时返回的是 (False, 字符串) 而不是崩掉」。

## 边界

做不到的：需要具体业务数据的正确性验证（比如 parse_env 解析对没对）。
那部分仍然要人写。生成器只负责让失败路径至少被执行一次。
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class FailPath:
    """函数体里的一条失败路径。"""

    func: str
    exc_type: str              # 被 except 的异常类型名
    return_shape: str          # 返回值形状，用于生成断言
    lineno: int
    params: list[str] = field(default_factory=list)   # 函数形参名
    raises: list[str] = field(default_factory=list)   # except 块里 raise 的异常
    local_import: str = ""     # 函数体内部 import 的模块名（try: import X）
    call_targets: list[str] = field(default_factory=list)  # 函数体里调用的 X.y()


def find_fail_paths(module_path: Path) -> list[FailPath]:
    """扫函数体，找出 except 捕获的异常类型和该分支的 return。不执行代码。"""
    try:
        tree = ast.parse(module_path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, SyntaxError):
        return []

    found: list[FailPath] = []
    for fn in ast.walk(tree):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        # keyword-only 参数（`def f(pid, *, force)`）也要算进去。
        # 只读 args.args 会漏掉它们，生成的调用直接报 TypeError。
        params = [a.arg for a in fn.args.args if a.arg not in {"self", "cls"}]
        params += [a.arg for a in fn.args.kwonlyargs]
        for handler in ast.walk(fn):
            if not isinstance(handler, ast.ExceptHandler):
                continue
            exc = _exc_name(handler.type)
            if not exc:
                continue
            shape = _return_shape(handler)
            if not shape:
                continue
            raises = [
                _exc_name(n.exc)
                for n in ast.walk(handler)
                if isinstance(n, ast.Raise) and n.exc is not None
            ]
            found.append(FailPath(
                func=fn.name,
                exc_type=exc,
                return_shape=shape,
                lineno=handler.lineno,
                params=params,
                raises=[r for r in raises if r],
                local_import=_local_import_of(fn, handler),
                call_targets=_call_targets(fn, handler),
            ))
    return found


def _call_targets(fn: ast.AST, handler: ast.ExceptHandler | None = None) -> list[str]:
    """函数体里出现的 `X.y(...)` 形式的调用，X 是模块级名字。

    用来处理 `winreg.OpenKey(...)` 这种：要逼出 OSError，
    必须 patch winreg.OpenKey，patch 别的东西没用。

    关键约束：只有「位于这个 except 对应的 try 块内部」的调用才算。
    早先扫整个函数体，把 try 之前的调用也算了进去 ——
    比如 _installed_version 里 shutil.which 在 try 外面，
    patch 它抛异常会直接冒到测试里，根本进不了 except。
    """
    if handler is None:
        targets: list[str] = []
        for node in ast.walk(fn):
            if isinstance(node, ast.Call):
                targets.extend(_call_pairs(node))
        return list(dict.fromkeys(targets))

    # 找到包含这个 handler 的 Try，只看它的 body
    body_nodes: list[ast.AST] = []
    for node in ast.walk(fn):
        if isinstance(node, ast.Try) and handler in node.handlers:
            body_nodes = node.body
            break
    if not body_nodes:
        return []

    targets = []
    for stmt in body_nodes:
        for node in ast.walk(stmt):
            if isinstance(node, ast.Call):
                targets.extend(_call_pairs(node))
    return list(dict.fromkeys(targets))


def _call_pairs(node: ast.Call) -> list[str]:
    func = node.func
    if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
        return [f"{func.value.id}.{func.attr}"]
    return []


def _local_import_of(fn: ast.AST, handler: ast.ExceptHandler) -> str:
    """这条 except 是护着哪个「函数体内的 import」。

    典型写法：
        try:
            import winreg
        except ImportError:
            return False, "没有 winreg"
    这种情况不能 patch 模块属性，得动 sys.modules。
    """
    for node in ast.walk(fn):
        if not isinstance(node, ast.Try):
            continue
        if handler not in node.handlers:
            continue
        for stmt in node.body:
            if isinstance(stmt, ast.Import):
                for alias in stmt.names:
                    return alias.name
            if isinstance(stmt, ast.ImportFrom) and stmt.module:
                return stmt.module
    return ""


def _exc_name(node: ast.expr | None) -> str:
    """except 后面写的是什么异常。只认简单的名字和元组。"""
    if node is None:
        return ""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Tuple):
        names = [_exc_name(e) for e in node.elts]
        return ", ".join(n for n in names if n)
    if isinstance(node, ast.Attribute):
        return node.attr
    return ""


def _return_shape(handler: ast.ExceptHandler) -> str:
    """这个 except 块返回什么形状。

    只认三种能安全断言的：
      tuple  -> 检查它是不是 tuple、第一个元素是不是 bool
      str    -> 检查类型
      name   -> 检查类型
    认不出来就跳过 —— 宁可不生成，也不生成猜的断言。
    """
    for node in ast.walk(handler):
        if not isinstance(node, ast.Return) or node.value is None:
            continue
        value = node.value
        if isinstance(value, ast.Tuple) and value.elts:
            first = value.elts[0]
            if isinstance(first, ast.Constant) and isinstance(first.value, bool):
                return f"tuple_bool_{str(first.value).lower()}"
            return "tuple"
        if isinstance(value, ast.Constant) and isinstance(value.value, str):
            return "str"
        if isinstance(value, ast.Name):
            return "name"
        if isinstance(value, ast.Subscript):
            return "indexable"
    return ""


def _arg_hint(param: str) -> str:
    """按参数名猜一个能用的值。

    查表命中率比随机猜高得多，猜错了门禁会拦住。
    宁可给一个可能不对的值让测试失败再来调，也不要写成永真断言。

    注意别一律给 None：像 _installed_version(cmd) 第一行就 shutil.which(cmd)，
    传 None 会在进 try 之前就炸，except 根本走不到 —— 实测踩过。
    """
    name = param.lower()
    if name in {"scope", "name", "kind", "text", "key", "target", "cmd",
                "command", "exe", "label"}:
        return '"python"'
    if name in {"kept", "entries", "names", "files", "lines", "items", "args",
                "argv", "parts"}:
        return "[]"
    if name in {"path", "p", "file", "folder", "repo", "root", "dest", "src"}:
        return "Path('.')"
    if name in {"port", "pid", "line_no", "line", "number", "index", "count",
                "port_num", "lineno"}:
        return "1"
    if name in {"limit", "threshold", "max_mb", "log_lines", "lines_max"}:
        return "10"
    if name in {"force", "apply", "dry_run", "staged", "as_json", "check",
                "json", "quiet"}:
        return "False"
    if name in {"pattern", "query", "keyword", "message", "intent", "topic"}:
        return '""'
    return "None"


def _all_imported_modules(module_path: Path) -> set[str]:
    """文件里所有以 import 形式出现过的模块名（含函数体内的）。"""
    try:
        tree = ast.parse(module_path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, SyntaxError):
        return set()

    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                names.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module.split(".")[0])
    return names


def _imported_names(module_path: Path) -> list[str]:
    """模块顶层 import 进来的名字。只有这些才能被 mock.patch.object 打补丁。

    早先写死 patch target 里的 'Path' / 'subprocess' / 'run' 是错的：
    path.py 根本没有 subprocess 和 run 这两个属性，
    mock.patch.object 会直接抛 AttributeError，测试全挂。
    """
    try:
        tree = ast.parse(module_path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, SyntaxError):
        return []

    names: list[str] = []
    for node in tree.body:
        if isinstance(node, ast.Import):
            for alias in node.names:
                names.append(alias.asname or alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            if node.module == "__future__":
                continue
            for alias in node.names:
                if alias.name != "*":
                    names.append(alias.asname or alias.name)
    return names


# 优先拿这些名字做注入点：它们最可能抛 OSError 之类的环境异常
_PREFERRED_PATCH = ("subprocess", "Path", "os", "shutil", "path_entries",
                    "list_listeners", "port_owner", "atomic_write", "backup",
                    "read_text", "run")


def _pick_patch_targets(module_path: Path, limit: int = 2) -> list[str]:
    """挑最可能抛环境异常的依赖名。

    只挑「调用即失败」那一层的，不挑它上游的。
    比如 _installed_version 先调 shutil.which 再调 subprocess.run，
    如果把 shutil 整个换掉，which 返回一个 MagicMock，后面就走进另一条路，
    except 根本进不去。所以优先挑 subprocess / Path 这种叶子依赖。
    """
    imported = _imported_names(module_path)
    # 叶子优先：这些被替换后，异常会直接冒到 except
    leaves = ("subprocess", "path_entries", "list_listeners", "port_owner",
              "atomic_write", "backup")
    picked = [n for n in leaves if n in imported]
    if picked:
        return picked[:limit]
    # 没有叶子依赖才退回这些
    fallback = [n for n in ("Path", "os") if n in imported]
    return fallback[:limit]


def _inject_lines(path: FailPath, module_path: Path) -> list[str]:
    """生成把函数逼进失败分支的代码。

    两种情况分开处理，因为触发方式完全不同：

    1. 这条 except 护着函数体内的 `import X` —— 要动 sys.modules，
       让那次 import 抛错。patch 模块属性对这种写法无效。
    2. 其它 —— 挑模块里真实存在的依赖名，换成抛异常的桩。
    """
    exc = path.exc_type.split(",")[0].strip()
    args = _call_args(path)

    # 它自己是往外抛的，直接断言抛出类型
    if path.raises:
        return [
            f"    with pytest.raises(({', '.join(path.raises)})):",
            f"        fn({args})",
        ]

    # 情况 1：函数体内 import
    if path.local_import:
        lines = [
            "    import sys",
            "",
            f"    real = sys.modules.get({path.local_import!r})",
            f"    sys.modules[{path.local_import!r}] = None",
            "    try:",
        ]
        lines.extend(_asserts_wrapped(path, "        "))
        lines.extend([
            "    finally:",
            "        if real is None:",
            f"            sys.modules.pop({path.local_import!r}, None)",
            "        else:",
            f"            sys.modules[{path.local_import!r}] = real",
        ])
        return lines

    targets = _pick_patch_targets(module_path)

    # 情况 2：函数体里调了 X.y()，且 X 是函数内 import 的模块。
    # 注意这里用 path.local_import 靠不住 —— 一个函数可能有多个 try 块，
    # 只有护着 import 的那个能识别到模块名，其它 try 块（比如护着 winreg.OpenKey 的）
    # 拿不到。所以退一步：扫整个函数体，找出所有 "模块.成员()" 调用，
    # 只要那个模块名在文件里以 import 形式出现过，就 patch 它的成员。
    member_calls = [c for c in path.call_targets if "." in c]
    if member_calls:
        mod_name, member = member_calls[0].split(".", 1)
        if mod_name in _all_imported_modules(module_path) or mod_name == path.local_import:
            lines = [
                f"    import {mod_name} as _mod",
                "",
                "    def boom(*a, **k):",
                f"        raise {exc}('注入的失败')",
                "",
                f"    with mock.patch.object(_mod, {member!r}, side_effect=boom):",
            ]
            lines.extend(_asserts_wrapped(path))
            return lines

    if not targets:
        return ["    pytest.skip('没有可注入的依赖')"]

    patches = [f"mock.patch.object(target, {name!r}, side_effect=boom)"
               for name in targets]
    lines = ["    def boom(*a, **k):"]
    lines.append(f"        raise {exc}('注入的失败')")
    lines.append("")
    lines.append("    with (")
    for p in patches:
        lines.append(f"        {p},")
    lines.append("    ):")
    lines.extend(_asserts_wrapped(path))
    return lines

def _call_args(path: FailPath) -> str:
    return ", ".join(f"{p}={_arg_hint(p)}" for p in path.params)


def _asserts_wrapped(path: FailPath, indent: str = "        ") -> list[str]:
    """失败分支应该返回什么。

    断言从代码里读（except 块 return 的形状），不自己编。
    缩进由调用方指定：普通 with 块里是 8 空格，try/finally 里是 8 空格。
    """
    args = _call_args(path)
    pad = indent
    if path.return_shape == "tuple_bool_false":
        return [
            f"{pad}result = fn({args})",
            f"{pad}# except 块里写的是 return False, \"...\"",
            f"{pad}assert result[0] is False",
        ]
    if path.return_shape == "tuple_bool_true":
        return [
            f"{pad}result = fn({args})",
            f"{pad}assert result[0] is True",
        ]
    if path.return_shape == "tuple":
        return [
            f"{pad}result = fn({args})",
            f"{pad}assert isinstance(result, tuple)",
        ]
    if path.return_shape == "str":
        return [
            f"{pad}result = fn({args})",
            f"{pad}assert isinstance(result, str)",
        ]
    if path.return_shape in {"name", "indexable"}:
        return [
            f"{pad}result = fn({args})",
            f"{pad}assert result is not None",
        ]
    return [f"{pad}fn({args})"]


def _module_needs(repo: Path, relative: str) -> tuple[str, list[str], list[str]]:
    """读模块，拿到 import 路径、顶层 import 名、模块级常量名。"""
    path = repo / relative
    text = path.read_text(encoding="utf-8", errors="replace")
    import_path = relative.replace("\\", "/").removesuffix(".py").replace("/", ".")
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return import_path, [], []
    imports: list[str] = []
    constants: list[str] = []
    for node in tree.body:
        if isinstance(node, ast.Import):
            for alias in node.names:
                imports.append(alias.asname or alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if alias.name != "*":
                    imports.append(alias.asname or alias.name)
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id.isupper():
                    constants.append(target.id)
        elif isinstance(node, ast.AnnAssign):
            if isinstance(node.target, ast.Name) and node.target.id.isupper():
                constants.append(node.target.id)
    return import_path, imports, constants


def generate(repo: Path, relative: str) -> str | None:
    """生成失败路径测试。写不出来就 None。"""
    module_path = repo / relative
    if not module_path.is_file():
        return None

    paths = find_fail_paths(module_path)
    if not paths:
        return None

    leaf = relative.split("/")[-1].removesuffix(".py")
    test_name = f"test_{leaf}_failpaths.py"
    if (repo / "tests" / test_name).is_file():
        return None

    import_path, imports, _constants = _module_needs(repo, relative)

    lines: list[str] = [
        f'"""{relative} 的失败路径测试。',
        "",
        "由无人值守循环生成。做法是：找出函数体里 except 捕获的异常类型，",
        "用一个会抛那个异常的依赖把它逼进去，确认失败分支返回的东西是对的，",
        "而不是直接崩掉。",
        "",
        "它测的是失败路径，不测业务正确性 —— 后者仍然要人写。",
        '"""',
        "",
        "from __future__ import annotations",
        "",
        "from unittest import mock",
        "",
        "import pytest",
        "",
        "from pathlib import Path",
        "",
        f"import {import_path} as target",
        "",
        "",
    ]

    # 按函数分组，同名函数的多条路径放一起
    by_func: dict[str, list[FailPath]] = {}
    for path in paths:
        by_func.setdefault(path.func, []).append(path)

    emitted = 0
    for func, group in by_func.items():
        for path in group:
            exc = path.exc_type.split(",")[0].strip()
            if not exc:
                continue
            test_fn = f"test_{func}_on_{_snake(exc)}_line{path.lineno}"
            lines.extend([
                f"def {test_fn}() -> None:",
                f'    """{func} 遇到 {exc} 时走失败分支，不该崩。"""',
                f"    fn = getattr(target, {func!r}, None)",
                "    if fn is None:",
                f"        pytest.skip('{func} 不在该模块')",
                "",
            ])
            lines.extend(_inject_lines(path, module_path))
            lines.extend(["", ""])
            emitted += 1

    if emitted == 0:
        return None
    return "\n".join(lines)


def _snake(name: str) -> str:
    out = []
    for ch in name:
        if ch.isupper() and out:
            out.append("_")
        out.append(ch.lower())
    return "".join(out)


def write_test(repo: Path, relative: str) -> tuple[bool, str]:
    content = generate(repo, relative)
    if content is None:
        return False, f"{relative} 找不到可生成的失败路径"
    leaf = relative.split("/")[-1].removesuffix(".py")
    test_path = repo / "tests" / f"test_{leaf}_failpaths.py"
    test_path.parent.mkdir(exist_ok=True)
    test_path.write_text(content, encoding="utf-8")
    return True, f"写入 tests/test_{leaf}_failpaths.py"


if __name__ == "__main__":
    import sys

    if len(sys.argv) < 2:
        print("用法: python test_gen.py <仓库> [相对路径]")
        raise SystemExit(2)
    repo = Path(sys.argv[1]).resolve()
    rel = sys.argv[2] if len(sys.argv) > 2 else "desk_kit/commands/path.py"
    print(f"模块: {rel}")
    paths = find_fail_paths(repo / rel)
    for p in paths:
        print(f"  {p.func}  except {p.exc_type}  -> {p.return_shape}  (行 {p.lineno})")
    ok, msg = write_test(repo, rel)
    print(f"{'已写' if ok else '未写'}: {msg}")
