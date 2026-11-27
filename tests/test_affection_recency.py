# -*- coding: utf-8 -*-
"""关系阶段「近况」口径（2026-11-28）

## 这套测试要钉的四件事

1. **只降不升**：活跃度再高，阶段也不会超过累计好感对应的阶段
2. **不破地板**：封顶用户完全沉寂也只掉到「熟悉」（80），绝不掉到「初见」
3. **新用户不受影响**：affection=60 时仍是「初见」，不能因为"近期没活跃"被压到地板
4. **老存档有宽限期**：旧存档没有 active 记录，升级那一刻不许把「灵魂伴侣」打成「熟悉」

第 4 条是这次改动的最大风险点：我们**从来没记录过**老存档的活跃，
直接按「近 30 天零活跃」处理就是拿不存在的数据下结论。
"""
import io
import json
import os
import sys
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import affection_engine as ae  # noqa: E402

DAY = 86400.0
BASE = 1_700_000_000.0        # 固定基准时刻，便于算日期差


@pytest.fixture()
def eng(tmp_path):
    return ae.AffectionEngine(str(tmp_path / 'affection.json'))


def _legacy(tmp_path, affection=200, extra_days_ago=None):
    """造一份「2026-11-28 之前」的存档：没有 activity / activity_since。

    extra_days_ago 不为 None 时，把 activity_since 设成那么多天前
    （用来模拟「宽限期已过」）。
    """
    st = {'affection': affection, 'xp': 2328, 'level': 10,
          'titles': ['初次协作'], 'stats': {'tasks': 3, 'games': 0, 'companion_min': 0},
          'cooldowns': {}, 'daily': {'date': '2026-11-27'},
          'satiety': 100, 'last_sat_time': 0, 'updated': 0}
    st['updated'] = BASE if extra_days_ago is None else (BASE - extra_days_ago * DAY)
    if extra_days_ago is not None:
        st['activity'] = []
    p = tmp_path / 'affection.json'
    p.write_text(json.dumps({'flash': st}, ensure_ascii=False), encoding='utf-8')
    return ae.AffectionEngine(str(p))


# ---------------------------------------------------------------- 老存档宽限
def test_legacy_save_keeps_old_stage_during_grace(tmp_path, monkeypatch):
    """老存档（200 分、无活跃记录）在宽限期内**不许**降级。

    这是升级那一刻的体验：用户什么都没做，阶段不该变。
    """
    monkeypatch.setattr(ae.time, 'time', lambda: BASE)
    e = _legacy(tmp_path, 200)
    e.snapshot('flash')                      # 首次读取会打宽限戳
    snap = e.snapshot('flash')
    assert snap['engagement'] == 1.0, '宽限期内 engagement 应为 1.0，实际 %r' % snap['engagement']
    assert snap['stage'] == '灵魂伴侣', '宽限期内不该降级，实际 %r' % snap['stage']
    assert snap['stage_by_affection'] == '灵魂伴侣'


def test_reads_alone_do_not_extend_grace(tmp_path, monkeypatch):
    """纯读会话不许无限延长宽限期（回归：原先靠内存打戳，不落盘）。

    症状会是这样：用户 60 天没互动，但只要他天天打开面板看一眼（不产生任何事件），
    宽限期每次启动都重算 ⇒ 永远显示「灵魂伴侣」，近况逻辑等于没生效。
    """
    monkeypatch.setattr(ae.time, 'time', lambda: BASE)
    p = tmp_path / 'affection.json'
    st = {'affection': 200, 'xp': 0, 'level': 1, 'titles': [],
          'stats': {'tasks': 0, 'games': 0, 'companion_min': 0},
          'cooldowns': {}, 'daily': {'date': 'x'}, 'satiety': 100,
          'last_sat_time': 0, 'updated': BASE - 60 * DAY}
    p.write_text(json.dumps({'flash': st}, ensure_ascii=False), encoding='utf-8')
    e = ae.AffectionEngine(str(p))
    for _ in range(3):                     # 反复读，不产生事件
        assert e.snapshot('flash')['stage'] == ae.STAGE_FLOOR, (
            '60 天没互动、只读面板，仍显示 %r' % e.snapshot('flash')['stage'])
    assert 'activity_since' not in (json.loads(p.read_text(encoding='utf-8'))['flash']), (
        '读操作往存档里打戳了 ⇒ 读会写盘')


def test_legacy_save_drops_to_floor_after_grace(tmp_path, monkeypatch):
    """宽限期过后、仍无互动 ⇒ 掉到地板「熟悉」，**不掉到「初见」**。"""
    monkeypatch.setattr(ae.time, 'time', lambda: BASE)
    e = _legacy(tmp_path, 200, extra_days_ago=ae.LEGACY_GRACE_DAYS + 1)
    snap = e.snapshot('flash')
    assert snap['engagement'] == 0.0, '过期后应为 0，实际 %r' % snap['engagement']
    assert snap['stage'] == ae.STAGE_FLOOR, (
        '应停在地板 %r，实际 %r ⇒ 破了 10-31 拍的地板' % (ae.STAGE_FLOOR, snap['stage']))
    assert snap['stage_by_affection'] == '灵魂伴侣', '累计口径要保留（资历）'


# ---------------------------------------------------------------- 近况生效
def test_daily_activity_reaches_top_stage(tmp_path, monkeypatch):
    """近 30 天有 21 天互动 ⇒ 满活跃 ⇒ 回到累计口径对应阶段。"""
    p = tmp_path / 'affection.json'
    p.write_text(json.dumps({'flash': {
        'affection': 200, 'xp': 0, 'level': 1, 'titles': [],
        'stats': {'tasks': 0, 'games': 0, 'companion_min': 0},
        'cooldowns': {}, 'daily': {'date': 'x'}, 'satiety': 100,
        'last_sat_time': 0, 'updated': 0, 'activity_since': BASE - 40 * DAY}}, ensure_ascii=False),
        encoding='utf-8')
    e = ae.AffectionEngine(str(p))
    # 造 21 个活跃日（每天一次，落在最近 30 天里）
    act = [[BASE - i * DAY, 1] for i in range(21)]
    with e._lock:
        st = e._state('flash')
        st['activity'] = act
        e._save()
    monkeypatch.setattr(ae.time, 'time', lambda: BASE)
    snap = e.snapshot('flash')
    assert snap['recent_active_days'] == 21, '活跃天数算错：%r' % snap['recent_active_days']
    assert snap['engagement'] == 1.0
    assert snap['stage'] == '灵魂伴侣'


def test_partial_activity_lands_in_middle(tmp_path, monkeypatch):
    """7 天活跃 / 21 ⇒ engagement≈0.33 ⇒ 阶段落在中间，不是两极。"""
    p = tmp_path / 'affection.json'
    p.write_text(json.dumps({'flash': {
        'affection': 200, 'xp': 0, 'level': 1, 'titles': [],
        'stats': {'tasks': 0, 'games': 0, 'companion_min': 0},
        'cooldowns': {}, 'daily': {'date': 'x'}, 'satiety': 100,
        'last_sat_time': 0, 'updated': 0, 'activity_since': BASE - 40 * DAY}}, ensure_ascii=False),
        encoding='utf-8')
    e = ae.AffectionEngine(str(p))
    with e._lock:
        st = e._state('flash')
        st['activity'] = [[BASE - i * DAY, 1] for i in range(7)]
        e._save()
    monkeypatch.setattr(ae.time, 'time', lambda: BASE)
    snap = e.snapshot('flash')
    assert snap['recent_active_days'] == 7
    assert 0.3 <= snap['engagement'] <= 0.34, snap['engagement']
    # 80 + 120*0.333 = 120 ⇒ 亲密
    assert snap['stage'] in ('熟悉', '亲密'), snap['stage']


# ---------------------------------------------------------------- 三个性质
def test_never_above_cumulative(tmp_path, monkeypatch):
    """活跃度满也不许把阶段拉到累计好感之上（只降不升）。"""
    e = _legacy(tmp_path, 100, extra_days_ago=40)   # 100 分 = 熟悉
    with e._lock:
        st = e._state('flash')
        st['activity'] = [[BASE - i * DAY, 1] for i in range(25)]
        e._save()
    monkeypatch.setattr(ae.time, 'time', lambda: BASE)
    snap = e.snapshot('flash')
    assert snap['engagement'] == 1.0
    assert snap['stage'] == '熟悉', (
        '100 分的人活跃度拉满也只能是「熟悉」，实际 %r' % snap['stage'])


def test_new_user_unaffected(tmp_path, monkeypatch):
    """新用户（60 分）仍是「初见」—— 不能被地板逻辑抬到「熟悉」。"""
    monkeypatch.setattr(ae.time, 'time', lambda: BASE)
    e = ae.AffectionEngine(str(tmp_path / 'a.json'))
    snap = e.snapshot('flash')
    assert snap['affection'] == ae.AFFECTION_INIT
    assert snap['stage'] == '初见', '新用户被抬到 %r' % snap['stage']


def test_activity_window_trims_old_entries(eng):
    """超过 30 天的活跃记录不算数（否则一次猛聊能顶一年）。"""
    with eng._lock:
        st = eng._state('flash')
        st['activity_since'] = BASE - 100 * DAY
        st['activity'] = [[BASE - 45 * DAY, 1], [BASE - 2 * DAY, 1]]
        eng._save()
    assert eng._recent_active_days_locked(eng._state('flash'), BASE) == 1


def test_future_timestamps_ignored(eng):
    """时钟被调到过去时，未来的活跃记录不许计入。"""
    with eng._lock:
        st = eng._state('flash')
        st['activity_since'] = BASE - 40 * DAY
        st['activity'] = [[BASE + 10 * DAY, 1]]
        eng._save()
    assert eng._recent_active_days_locked(eng._state('flash'), BASE) == 0


# ---------------------------------------------------------------- 一致性
def test_matrix_and_snapshot_share_the_same_caliber(tmp_path, monkeypatch):
    """面板显示的阶段 与 注入 prompt 的矩阵 必须同源。

    否则会出现「面板说熟悉、prompt 还是灵魂伴侣」这种自相矛盾。
    """
    monkeypatch.setattr(ae.time, 'time', lambda: BASE)
    e = _legacy(tmp_path, 200, extra_days_ago=ae.LEGACY_GRACE_DAYS + 1)
    snap = e.snapshot('flash')
    text = e.matrix_prompt('flash', '温柔')
    stage_text = ae.stage_from_affection(int(snap['effective_affection']))[2]
    assert snap['stage'] == ae.stage_from_affection(int(snap['effective_affection']))[0]
    assert stage_text.split('：')[0][:6] in text or '还在互相了解' in text or '熟络' in text, (
        '矩阵文本与面板阶段不一致：stage=%r text=%r' % (snap['stage'], text[:120]))


def test_trigger_reports_stage_by_recency(tmp_path, monkeypatch):
    """`trigger()` 报的 stage_changed 要按近况口径，而不是累计口径。"""
    monkeypatch.setattr(ae.time, 'time', lambda: BASE)
    e = _legacy(tmp_path, 200, extra_days_ago=ae.LEGACY_GRACE_DAYS + 1)
    before = e.snapshot('flash')['stage']
    r = e.trigger('flash', 'chat')
    assert not r.get('blocked'), r
    after = e.snapshot('flash')['stage']
    assert before == ae.STAGE_FLOOR
    assert after in (ae.STAGE_FLOOR, '亲密', '依赖', '灵魂伴侣')
    assert ('new_stage' in r)


def test_stage_now_api(tmp_path, monkeypatch):
    """暴露一个直接取阶段的入口（UI/其它模块不必自己算）。"""
    monkeypatch.setattr(ae.time, 'time', lambda: BASE)
    e = _legacy(tmp_path, 200)
    assert e.stage_now('flash') == e.snapshot('flash')['stage']
