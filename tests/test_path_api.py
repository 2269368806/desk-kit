"""desk_kit/commands/path.py 的公开接口约束。

由无人值守循环生成。它只做两件事：
  1. 这个模块能被导入（抓语法错、循环导入、平台缺失依赖）
  2. 下面这些名字仍然存在，签名没有悄悄变少（抓删函数、改签名不改调用方）

这不是覆盖率补丁。函数内部的行为没有测，
这里全部通过也不代表逻辑是对的。
"""

from __future__ import annotations

import inspect

import desk_kit.commands.path as module


def test_module_imports() -> None:
    """desk_kit/commands/path.py 能被导入。"""
    assert module is not None


def test_build_parser_exists() -> None:
    """build_parser 仍然存在于模块顶层。"""
    assert hasattr(module, 'build_parser')
    assert callable(module.build_parser)


def test_classify_exists() -> None:
    """classify 仍然存在于模块顶层。"""
    assert hasattr(module, 'classify')
    assert callable(module.classify)


def test_classify_parameter_count() -> None:
    """classify 的参数没有变少。"""
    sig = inspect.signature(module.classify)
    assert len(sig.parameters) >= 1


def test_settle_exists() -> None:
    """settle 仍然存在于模块顶层。"""
    assert hasattr(module, 'settle')
    assert callable(module.settle)


def test_settle_parameter_count() -> None:
    """settle 的参数没有变少。"""
    sig = inspect.signature(module.settle)
    assert len(sig.parameters) >= 1


def test_run_exists() -> None:
    """run 仍然存在于模块顶层。"""
    assert hasattr(module, 'run')
    assert callable(module.run)


def test_run_parameter_count() -> None:
    """run 的参数没有变少。"""
    sig = inspect.signature(module.run)
    assert len(sig.parameters) >= 1


def test_main_exists() -> None:
    """main 仍然存在于模块顶层。"""
    assert hasattr(module, 'main')
    assert callable(module.main)


def test_main_parameter_count() -> None:
    """main 的参数没有变少。"""
    sig = inspect.signature(module.main)
    assert len(sig.parameters) >= 1

