# -*- coding: utf-8 -*-
"""日记模块的锁（P2，2026-11-27）

## 这些测试在防什么

1. **编造** —— 这是本模块存在的唯一理由。没有素材时正文里**不许**出现任何
   看起来像事件的内容；有素材时每一句提到的事都必须在素材里
2. **覆盖** —— 日记是留档，重跑不能把当天已写的内容改掉
3. **同样输入同样输出** —— 否则「这句话是不是编的」没法复核
4. **文件名安全** —— day 参数来自外部，`../` 这类必须被拒
"""
import io
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import pet_diary as pd  # noqa: E402


DAY = '2026-11-27'


class FakeMemories:
    """最小替身：只实现 .all(role)，与 memory_events.Memories.all 同形。

    ⚠ 用替身而不是真 Memories，是因为这里要验的是「筛选与拼装」，
      不是存储层（存储层有自己的测试）。字段与真库一致：time/title/detail/type/emotion。
    """

    def __init__(self, rows):
        self._rows = rows

    def all(self, role=None):
        if role is None:
            return list(self._rows)
        return [r for r in self._rows if r.get('role') == role]


def rows_for(*args):
    out = []
    for day, title in args:
        out.append({'time': day + ' 10:00', 'title': title, 'detail': '',
                    'type': 'event', 'emotion': 'happy', 'role': 'flash'})
    return out


# ---------------------------------------------------------------- 素材筛选
def test_only_that_day_is_picked():
    mem = FakeMemories(rows_for((DAY, '今天的事'), ('2026-11-26', '昨天的事')))
    mat = pd.materials_from(mem, DAY, role='flash')
    titles = [e['title'] for e in mat['events']]
    assert titles == ['今天的事']
    assert '昨天的事' not in str(mat)


def test_role_filter():
    mem = FakeMemories([{'time': DAY + ' 09:00', 'title': 'A', 'detail': '',
                         'type': 'event', 'emotion': '', 'role': 'flash'},
                        {'time': DAY + ' 09:00', 'title': 'B', 'detail': '',
                         'type': 'event', 'emotion': '', 'role': 'pro'}])
    assert [e['title'] for e in pd.materials_from(mem, DAY, role='flash')['events']] == ['A']
    assert len(pd.materials_from(mem, DAY, role='pro')['events']) == 1


def test_bad_day_rejected():
    with pytest.raises(ValueError):
        pd.materials_from(FakeMemories([]), '2026/11/27')
    with pytest.raises(ValueError):
        pd.path_for(r'C:\tmp', '../etc/passwd')


# ---------------------------------------------------------------- 不编造
def test_empty_day_says_nothing_special(tmp_path):
    mat = pd.materials_from(FakeMemories([]), DAY)
    body = pd.compose(mat, day=DAY)
    assert '没什么特别' in body
    # 空素材时不许出现「和…一起经历了」这类事件句式
    assert '经历了' not in body and '完成了' not in body


def test_every_mentioned_event_comes_from_materials():
    """正文里出现的每个「」内文本，必须能在素材里找到同名条目。"""
    mem = FakeMemories(rows_for((DAY, '第一次一起熬夜')))
    mat = pd.materials_from(mem, DAY, role='flash',
                            todos_done=['写实验报告'], todos_overdue=['复习高数'],
                            failures=['超时'])
    body = pd.compose(mat, role_name='小蓝', day=DAY)
    import re
    quoted = re.findall(r'「([^」]+)」', body)
    assert quoted, '有素材却没写出任何具体事件'
    pool = {e['title'] for e in mat['events']} | set(mat['tasks_done']) | set(mat['tasks_overdue'])
    for q in quoted:
        assert q in pool, '正文提到了素材里没有的东西：%r' % q


def test_footer_counts_match_materials():
    mem = FakeMemories(rows_for((DAY, 'A'), (DAY, 'B')))
    mat = pd.materials_from(mem, DAY, role='flash', todos_done=['x'])
    footer = pd.materials_footer(mat)
    assert '共同经历 2 条' in footer and '完成 1 项' in footer
    empty_footer = pd.materials_footer(pd.materials_from(FakeMemories([]), DAY))
    assert '无' in empty_footer


# ---------------------------------------------------------------- 稳定性
def test_same_input_same_output():
    mem = FakeMemories(rows_for((DAY, 'A')))
    mat = pd.materials_from(mem, DAY, role='flash')
    assert pd.compose(mat, day=DAY) == pd.compose(mat, day=DAY)
    assert pd.render(mat, day=DAY) == pd.render(mat, day=DAY)


def test_different_days_may_vary_but_are_stable():
    """开场句按日期哈希选：不同天可以不同，同一天必须固定。"""
    a1 = pd.compose(pd.materials_from(FakeMemories([]), '2026-11-27'), day='2026-11-27')
    a2 = pd.compose(pd.materials_from(FakeMemories([]), '2026-11-27'), day='2026-11-27')
    assert a1 == a2


def test_body_respects_max_chars():
    many = FakeMemories(rows_for(*[(DAY, '一件特别长的事情标题' * 6)] * 2))
    mat = pd.materials_from(many, DAY, role='flash',
                            todos_done=['很长很长的任务名' * 8] * 5)
    body = pd.compose(mat, day=DAY)
    assert len(body) <= pd.DIARY_MAX_CHARS


# ---------------------------------------------------------------- 落盘
def test_write_then_read(tmp_path):
    mat = pd.materials_from(FakeMemories([]), DAY)
    r = pd.write_day(str(tmp_path), DAY, pd.render(mat, day=DAY))
    assert r['ok'] and not r['skipped']
    assert os.path.isfile(r['path'])
    assert DAY in pd.read_day(str(tmp_path), DAY)


def test_second_write_does_not_overwrite(tmp_path):
    """日记是留档：重跑不能改掉当天已写的措辞。"""
    pd.write_day(str(tmp_path), DAY, '第一版\n')
    r2 = pd.write_day(str(tmp_path), DAY, '第二版\n')
    assert r2['skipped'] is True
    assert '第一版' in pd.read_day(str(tmp_path), DAY)


def test_overwrite_flag_still_works(tmp_path):
    pd.write_day(str(tmp_path), DAY, '第一版\n')
    r = pd.write_day(str(tmp_path), DAY, '第二版\n', overwrite=True)
    assert r['skipped'] is False
    assert '第二版' in pd.read_day(str(tmp_path), DAY)


def test_list_days_sorted_desc(tmp_path):
    for d in ('2026-11-25', '2026-11-27', '2026-11-26'):
        pd.write_day(str(tmp_path), d, 'x')
    assert pd.list_days(str(tmp_path)) == ['2026-11-27', '2026-11-26', '2026-11-25']


def test_list_days_ignores_non_date_files(tmp_path):
    pd.write_day(str(tmp_path), DAY, 'x')
    io.open(os.path.join(str(tmp_path), 'diary', 'README.md'), 'w', encoding='utf-8').write('x')
    assert pd.list_days(str(tmp_path)) == [DAY]


def test_generate_end_to_end(tmp_path):
    mem = FakeMemories(rows_for((DAY, '一起修好了 bug')))
    r = pd.generate(str(tmp_path), mem, 'flash', role_name='小蓝', day=DAY,
                    todos_done=['交报告'])
    assert r['ok'] and not r['empty']
    text = pd.read_day(str(tmp_path), DAY)
    assert '一起修好了 bug' in text and '交报告' in text
    assert '小蓝' in text


def test_generate_empty_day_is_marked(tmp_path):
    r = pd.generate(str(tmp_path), FakeMemories([]), 'flash', day=DAY)
    assert r['empty'] is True
    assert '没什么特别' in r['body']
