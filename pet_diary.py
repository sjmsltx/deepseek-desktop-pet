# -*- coding: utf-8 -*-
"""pet_diary.py — 桌宠每日日记（P2，2026-11-27）

## 为什么单独一个模块

`desktop_pet.py` 已经 70 万字节，本项目纪律是「主文件只做 import 和接线」。
日记要与 `memories.json`（共同经历）对齐，是纯数据逻辑，适合独立、可单测。

## 最重要的一条：不许编造

日记**不经过模型**，全部由当天真实素材拼成（模板式）。理由有两条：

1. 本项目实测过：**无素材注入时模型会直接编**（问「我会考据哪些古文」，它答
   《论语》《孟子》韩愈柳宗元，全错）。日记每天写，编造概率会天天兑现。
2. 「宁可空，不许编」：当天没有可写的事，就写「今天没什么特别的」。
   空一天不影响什么，编一天就是永久留档的假话。

所以本模块对外只承诺一件事：**日记里出现的每一件事，都能在素材里找到出处。**
`materials_footer()` 会把素材计数附在末尾，方便人肉核对。

## 素材只取真实记录

· 共同经历：`memories.json` 当天 `time` 以 `YYYY-MM-DD` 开头的条目
· 待办完成 / 逾期：调用方传入（本模块不自己去读待办文件，保持解耦）
· 失败摘要：调用方传入（只取类型名，不带堆栈）

## 时间口径

`day` 一律 `YYYY-MM-DD`；文件 `diary/YYYY-MM-DD.md`，**一天一个文件、只写一次**
（已存在则不覆盖，返回 `skipped=True`）。理由：日记是留档不是缓存，
后补写会覆盖掉当时的措辞，那也是一种丢失。
"""
import hashlib
import io
import logging
import os
import re
import time

_log_diary = logging.getLogger('pet.diary')

DAY_RE = re.compile(r'^\d{4}-\d{2}-\d{2}$')

#: 正文硬上限（字符）。超了截断并留痕 —— 日记不是作文，60~200 字够用。
DIARY_MAX_CHARS = 260

#: 开场句（按日期哈希选一个，保证同一天永远同一句、不同天会换）
_OPENINGS = (
    '今天是这样过的。',
    '把今天记一下。',
    '今天的流水账。',
    '记一笔今天。',
)

#: 没素材时的正文（Owner 2026-11-27 采纳「写没什么特别的」那一档）
_QUIET_LINES = (
    '今天没什么特别的。安安静静地过了一天，也挺好。',
    '今天没什么特别的。就这样安静地过去了。',
)


def today_str(ts=None):
    return time.strftime('%Y-%m-%d', time.localtime(time.time() if ts is None else ts))


def _pick(pool, day):
    """按日期哈希稳定选一句（不是随机 —— 同一天重跑必须得到同样文本）"""
    h = hashlib.sha256(str(day).encode('utf-8')).hexdigest()
    return pool[int(h[:8], 16) % len(pool)]


# ---------------------------------------------------------------- 素材收集
def materials_from(memories, day, todos_done=None, todos_overdue=None,
                   failures=None, role=None):
    """从已有对象抽当天素材（**只读，不改任何输入**）。

    memories：`memory_events.Memories` 实例（用 .all(role) 或 .recent()）
    role：只取该角色的共同经历；传 None 表示不筛
    """
    day = str(day)
    if not DAY_RE.match(day):
        raise ValueError('day 必须是 YYYY-MM-DD，收到 %r' % day)

    events = []
    try:
        raw = memories.all(role) if role else memories.all()
    except TypeError:
        raw = memories.all()
    for m in raw or []:
        t = str(m.get('time') or '')
        if not t.startswith(day):
            continue
        events.append({
            'title': str(m.get('title') or '').strip(),
            'detail': str(m.get('detail') or '').strip(),
            'type': str(m.get('type') or 'event'),
            'emotion': str(m.get('emotion') or ''),
        })

    def _clean(seq, limit=6):
        out = []
        for x in (seq or [])[:limit]:
            s = str(x or '').strip()
            if s:
                out.append(s)
        return out

    return {
        'day': day,
        'events': events,
        'tasks_done': _clean(todos_done),
        'tasks_overdue': _clean(todos_overdue),
        'failures': _clean(failures, limit=4),
    }


def is_empty(mat):
    return not (mat.get('events') or mat.get('tasks_done')
                or mat.get('tasks_overdue') or mat.get('failures'))


def materials_footer(mat):
    """素材计数（附在日记末尾，供人肉核对「这句是不是编的」）"""
    parts = []
    if mat.get('events'):
        parts.append('共同经历 %d 条' % len(mat['events']))
    if mat.get('tasks_done'):
        parts.append('完成 %d 项' % len(mat['tasks_done']))
    if mat.get('tasks_overdue'):
        parts.append('逾期 %d 项' % len(mat['tasks_overdue']))
    if mat.get('failures'):
        parts.append('出错 %d 次' % len(mat['failures']))
    return '素材：' + ('·'.join(parts) if parts else '无')


# ---------------------------------------------------------------- 正文组装
def compose(mat, role_name='她', day=None):
    """按素材拼正文（**纯函数**：同样输入永远同样输出）。

    ⛔ 每一句都必须能指到素材里的某一条。没有素材就只写「没什么特别的」。
    """
    day = str(day or mat.get('day') or today_str())
    if is_empty(mat):
        lines = [_pick(_QUIET_LINES, day)]
    else:
        lines = [_pick(_OPENINGS, day)]

        titles = [(ev['title'] or ev['detail'][:30]) for ev in mat['events'][:2]]
        titles = [t for t in titles if t]
        if len(titles) == 1:
            lines.append('和%s一起经历了「%s」。' % (role_name, titles[0]))
        elif len(titles) >= 2:
            # 两句都写成「和…一起经历了」读起来像机翻，合成一句
            lines.append('和%s一起经历了「%s」，还有「%s」。'
                         % (role_name, titles[0], titles[1]))

        done = mat['tasks_done']
        if done:
            if len(done) == 1:
                lines.append('帮着做完了「%s」。' % done[0])
            else:
                lines.append('帮着做完了 %d 件事，其中「%s」花了点功夫。'
                             % (len(done), done[0]))

        if mat['tasks_overdue']:
            lines.append('还有「%s」没做完，明天接着来。' % mat['tasks_overdue'][0])

        if mat['failures']:
            lines.append('也出过 %d 次岔子（%s），不过都记下来了。'
                         % (len(mat['failures']), mat['failures'][0]))

    body = ''.join(lines)
    if len(body) > DIARY_MAX_CHARS:
        body = body[:DIARY_MAX_CHARS]
        _log_diary.warning('日记正文超 %d 字已截断（day=%s）', DIARY_MAX_CHARS, day)
    return body


def render(mat, role_name='她', day=None):
    """完整文件内容：标题 + 正文 + 素材脚注"""
    day = str(day or mat.get('day') or today_str())
    body = compose(mat, role_name=role_name, day=day)
    return ('# %s · %s\n\n%s\n\n---\n\n`%s`\n'
            % (day, role_name, body, materials_footer(mat)))


# ---------------------------------------------------------------- 落盘
def diary_dir(base_dir):
    d = os.path.join(str(base_dir), 'diary')
    if not os.path.isdir(d):
        os.makedirs(d, exist_ok=True)
    return d


def path_for(base_dir, day):
    day = str(day)
    if not DAY_RE.match(day):
        raise ValueError('day 必须是 YYYY-MM-DD，收到 %r' % day)
    return os.path.join(diary_dir(base_dir), '%s.md' % day)


def exists(base_dir, day):
    return os.path.isfile(path_for(base_dir, day))


def write_day(base_dir, day, text, overwrite=False):
    """写一天的日记。已存在且 overwrite=False 时**不覆盖**，返回 skipped=True。

    原子写（.tmp → replace），防写到一半崩掉留下半个文件。
    """
    p = path_for(base_dir, day)
    if os.path.isfile(p) and not overwrite:
        return {'ok': True, 'skipped': True, 'path': p, 'reason': '当天已有日记'}
    tmp = p + '.tmp'
    try:
        with io.open(tmp, 'w', encoding='utf-8', newline='') as f:
            f.write(text)
        os.replace(tmp, p)
    except Exception as e:
        _log_diary.warning('写日记失败（%s）：%s', p, e)
        try:
            os.remove(tmp)
        except OSError as exc:
            # 落痕：清理临时文件失败不影响主流程，但要能查到（静默护栏口径）
            _log_diary.debug('清理日记临时文件失败（%s）：%s', tmp, exc)
        return {'ok': False, 'skipped': False, 'path': p, 'error': str(e)[:200]}
    return {'ok': True, 'skipped': False, 'path': p}


def read_day(base_dir, day):
    """读一天日记；没有返回空串"""
    p = path_for(base_dir, day)
    try:
        with io.open(p, encoding='utf-8') as f:
            return f.read()
    except FileNotFoundError:
        return ''
    except Exception as e:
        _log_diary.warning('读日记失败（%s）：%s', p, e)
        return ''


def list_days(base_dir, limit=60):
    """已有日记的日期列表（新→旧）"""
    d = os.path.join(str(base_dir), 'diary')
    if not os.path.isdir(d):
        return []
    days = []
    for fn in os.listdir(d):
        if fn.endswith('.md') and DAY_RE.match(fn[:-3]):
            days.append(fn[:-3])
    days.sort(reverse=True)
    return days[:limit]


def generate(base_dir, memories, role, role_name='她', day=None,
             todos_done=None, todos_overdue=None, failures=None):
    """一条龙：收素材 → 拼正文 → 落盘。返回结果字典（含 skipped / body）"""
    day = str(day or today_str())
    mat = materials_from(memories, day, todos_done=todos_done,
                         todos_overdue=todos_overdue, failures=failures, role=role)
    text = render(mat, role_name=role_name, day=day)
    r = write_day(base_dir, day, text)
    r['day'] = day
    r['body'] = compose(mat, role_name=role_name, day=day)
    r['empty'] = is_empty(mat)
    return r
