# -*- coding: utf-8 -*-
"""加一条结构性锁：日记的界面接线不许断（2026-11-28 00:30）

## 为什么用源码断言而不是点一遍

点一遍要起 Qt + 造存档 + 建目录，重且容易互相污染；而这里要钉的是
**「接线还在不在」**这种结构事实：

· 右键菜单里有「📔 日记」（否则功能有了没入口 —— 本项目有过死键前科）
· `DiaryDialog` 用 setMarkdown 显示（2026-11-28 实测：用 setPlainText 会把
  `#`、`---`、反引号原样显示出来，看起来像格式没生效）
· 日记写入不覆盖（这条在 pet_diary 的行为测试里已经真验过，这里只钉调用点没被改成 overwrite=True）

真实行为已在端到端验证里跑过（写一篇 → 读回 → 按钮文字 → 截图），这条锁只管防回退。
"""
import io
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _src(name):
    with io.open(os.path.join(ROOT, name), encoding='utf-8') as f:
        return f.read()


def test_menu_has_diary_entry():
    """右键菜单必须有日记入口。"""
    s = _src('desktop_pet.py')
    assert "stmenu.addAction('📔 日记')" in s, (
        "右键「📊 状态」里没有日记入口 ⇒ 功能做了但用户点不到")
    assert 'self._open_diary' in s, '菜单项没接到 _open_diary'


def test_diary_dialog_uses_markdown():
    """日记窗口必须用 Markdown 渲染，否则 # / --- / 反引号会原样露出来。"""
    s = _src('affection_ui.py')
    assert 'setMarkdown' in s, (
        'DiaryDialog 不再用 setMarkdown ⇒ 日记文件里的标题与分隔线会显示成明文符号')
    assert 'def setMarkdown' not in s


def test_diary_never_overwritten_by_ui():
    """界面调用 generate 时不许传 overwrite=True —— 日记是留档。"""
    s = _src('affection_ui.py')
    seg = s[s.find('class DiaryDialog'):]
    assert 'overwrite' not in seg, 'DiaryDialog 里出现了 overwrite ⇒ 可能覆盖当天原稿'


def test_traits_prompt_not_wired_into_prompt_yet():
    """P0 明确「只做数据层」：traits_prompt / mood_prompt 不许被拼进 system prompt。

    这条是**反向锁**：如果哪天有人把性格接进 prompt 却没做实验，
    这里会红，提醒他先读设计方案 §四（档间差 > 3× 同档 SD 才算生效）。
    """
    s = _src('desktop_pet.py')
    assert 'traits_prompt(' not in s, (
        '系统提示里出现了 traits_prompt ⇒ 性格已进 prompt。'
        '接之前必须先跑实验 A（同档离散度基线），否则无法证明它有效')
    assert 'mood_prompt(' not in s, (
        '系统提示里出现了 mood_prompt ⇒ 心境已进 prompt，同上')
