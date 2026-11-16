# -*- coding: utf-8 -*-
"""锁住 `build_relationship_matrix` 的兜底路径（2026-11-16 13:00）

## 为什么单独测兜底

R-16-08：这个函数的 `except` 分支用了未定义的 `_log`，一进就 NameError。
线上从来没触发（`affection` 永远是 int），所以**正常路径怎么测都发现不了**。

兜底路径的特殊性：它只在出错时跑，因此是全仓最少被执行、也最少被验证的代码 ——
而它恰恰在真出事时才需要工作。

判据只钉两件事：
① 传入非法值 → 不抛异常，而是降级返回字符串（哪怕是空串）
② 正常值 → 仍然给出非空的矩阵文本（不许把正常路径改坏）
"""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture(scope='module')
def ae():
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    import affection_engine
    return affection_engine


def test_fallback_does_not_raise_name_error(ae):
    """传非法 affection 时，兜底分支不许自己崩。

    修前实测：`NameError: name '_log' is not defined` ——
    一个本可以降级的异常被升级成崩溃。
    """
    try:
        r = ae.build_relationship_matrix('not-a-number', '温柔')
    except NameError as exc:
        pytest.fail('兜底分支自己崩了（NameError: %s）⇒ 说明又出现了未定义名' % exc)
    except Exception as exc:
        pytest.fail('兜底分支抛了 %s: %s ⇒ 兜底不该抛异常，只该降级' % (type(exc).__name__, exc))
    assert isinstance(r, str), '兜底应返回字符串，实际 %r' % type(r)


def test_normal_path_still_produces_text(ae):
    """正常值必须给出非空矩阵 —— 防止为了修兜底把主路径改坏。"""
    for aff, per in ((200, '傲娇'), (60, '温柔'), (120, '吐槽')):
        m = ae.build_relationship_matrix(aff, per)
        assert isinstance(m, str) and len(m) > 50, (
            'matrix(%r, %r) 只给出 %d 字，人格描述等于消失了' % (aff, per, len(m or '')))


def test_no_undefined_logger_in_module():
    """结构锁：本模块只许用它自己的 logger `_log_aff`。

    这条比行为断言更直接 —— 未定义名在语法层能被静态看出来，
    不该等"跑到那一行"才发现。
    """
    import io
    import re
    src = io.open(os.path.join(ROOT, 'affection_engine.py'), encoding='utf-8').read()
    stray = re.findall(r'(?<![\w])_log\.', src)
    assert not stray, (
        'affection_engine.py 里还有 %d 处裸 `_log.`（本模块 logger 叫 `_log_aff`）'
        % len(stray))
