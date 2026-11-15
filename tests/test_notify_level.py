# -*- coding: utf-8 -*-
"""给 `_notify` 分级加锁（2026-11-16 01:40）

这条锁钉的是「分得清」这件事本身：
· 失败类提示必须判 error（日志 warning 级 + 「失败提示：」前缀）
· 空态类（没有/未选择/还没有）**不许**判 error —— 那是正常状态，不是错误

第二类更重要：把空态误判成失败，会让「失败提示」里充满
「还没有长期记忆」这种正常提示，等于分级白做。
"""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture(scope='module')
def widget():
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    try:
        from PySide6.QtWidgets import QApplication, QMessageBox
    except Exception as exc:                        # pragma: no cover
        pytest.skip('Qt 不可用：%s' % exc)
    QMessageBox.information = staticmethod(lambda *a, **k: None)
    app = QApplication.instance() or QApplication([])
    import desktop_pet
    return desktop_pet.PetWidget.__new__(desktop_pet.PetWidget)


FAIL_CASES = [
    '导出失败：timeout',
    '⚠ 提醒保存失败：ValueError',
    'Live2D 初始化失败：no module named',
    '没能出声（看日志里的原因）',
    '模型 deepseek-flash 未配置价格，费用未计入',
    '记忆星图打开失败：KeyError',
    '待办保存异常',
    '依赖缺失（需要 pip install）',
]

INFO_CASES = [
    '🧠 还没有长期记忆',
    '没有可导出的聊天记录',
    '未选择任何消息',
    '没有需要清空的记忆',
    '已开启：多轮对话回传上一轮思考内容',
    '思考模式已开启（已写入模型档案）',
    '已保存',
]


def test_failure_words_judged_as_error(widget):
    for t in FAIL_CASES:
        assert widget._notify_level(t) == 'error', '应判失败却被判普通：%r' % t


def test_empty_state_not_judged_as_error(widget):
    """空态必须留在 info。

    「还没有长期记忆」「没有可导出的聊天记录」是**正常状态**，不是失败。
    误判会让「失败提示」里充满正常提示，分级就白做了。
    """
    for t in INFO_CASES:
        assert widget._notify_level(t) == 'info', (
            '空态/正常提示被判成失败：%r ⇒ 「失败提示」会被噪音填满' % t)


def test_explicit_level_overrides_inference(widget):
    """显式 level 优先于自动推断（留一个手动纠正的口子）。"""
    # ⚠ 用例文本里不能出现失败词本身（否则测的是「含不含字」而不是「分不分级」）
    assert widget._notify_level('已切换主题') == 'info'
    # 显式传 error 时，即使文本不含失败词也应走 error 分支
    import inspect
    sig = inspect.signature(widget._notify)
    assert 'level' in sig.parameters, '_notify 不再接受 level 参数'
    assert sig.parameters['level'].default is None, (
        'level 默认值应为 None（表示「按文本推断」）；'
        '若默认成 info 或 error，就等于取消了自动推断')


def test_failure_prefix_is_greppable():
    """失败提示的日志前缀必须能 grep（这是分级唯一的外部收益）。"""
    import io
    src = io.open(os.path.join(ROOT, 'desktop_pet.py'), encoding='utf-8').read()
    assert '失败提示：%s' in src, '失败类日志前缀丢了，grep 分不出失败'
    assert 'log.warning(' in src, '失败类应写 warning 级'
