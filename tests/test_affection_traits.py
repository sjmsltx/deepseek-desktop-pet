# -*- coding: utf-8 -*-
"""性情 + 心境数据层（P0，2026-11-27）

## 这些测试在防什么

1. **老存档必须能用** —— 上线前所有人的 `affection.json` 都没有 traits/mood，
   一个 KeyError 就会让关系面板整个打不开
2. **周结算幂等** —— 读一次结算一次的话，一天开十次面板就结算十次，性格一周能跳 50 分
3. **死区与限幅真的生效** —— 不是写在注释里，是要能拦住「一条证据就跳 5 分」
4. **双向** —— 性情能降（好感度只升不降，这两者必须区分开）
5. **未知轴/未知事件不许静默吞** —— 拼错一个轴名就当 0 处理，等于白记

⚠ 本文件里所有状态推进都走产品自己的入口（`note_trait_evidence` / `settle_traits` /
`note_mood`），**不直接改 state 字典**。
"""
import io
import json
import os
import sys
import tempfile
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import affection_engine as ae  # noqa: E402


@pytest.fixture()
def eng(tmp_path):
    return ae.AffectionEngine(str(tmp_path / 'affection.json'))


# ---------------------------------------------------------------- 默认值与兼容
def test_defaults_are_neutral(eng):
    assert eng.traits('flash') == {'initiative': 50, 'orderliness': 50}
    assert eng.mood('flash') == 0.0


def test_old_save_without_new_fields_still_works(tmp_path):
    """2026-11-27 之前的存档只有 affection/xp/level —— 必须照样读得出来。"""
    p = tmp_path / 'affection.json'
    p.write_text(json.dumps({
        'flash': {'affection': 200, 'xp': 2328, 'level': 10,
                  'titles': ['初次协作'], 'stats': {'tasks': 3, 'games': 0, 'companion_min': 0},
                  'cooldowns': {}, 'daily': {'date': '2026-11-15'},
                  'satiety': 100, 'last_sat_time': 0, 'updated': 0}
    }, ensure_ascii=False), encoding='utf-8')
    e = ae.AffectionEngine(str(p))
    assert e.snapshot('flash')['affection'] == 200
    assert e.traits('flash') == {'initiative': 50, 'orderliness': 50}
    assert e.mood('flash') == 0.0
    # 而且还能正常写回去（不能只读不写）
    assert e.note_trait_evidence('flash', 'initiative', True) is True


def test_corrupt_field_types_do_not_crash(tmp_path):
    """存档里 traits 被手改成字符串/列表也不能崩 —— 一律归一成默认。"""
    p = tmp_path / 'affection.json'
    p.write_text(json.dumps({'flash': {'affection': 100, 'xp': 0, 'level': 3,
                                       'traits': {'initiative': 'abc', 'orderliness': 999},
                                       'mood_events': 'oops'}},
                            ensure_ascii=False), encoding='utf-8')
    e = ae.AffectionEngine(str(p))
    t = e.traits('flash')
    assert t['initiative'] == 50, '非法字符串应回落默认 50'
    assert t['orderliness'] == 100, '超上限应夹到 100'
    assert e.mood('flash') == 0.0


# ---------------------------------------------------------------- 周结算
NEXT_WEEK = time.time() + 7 * 86400     # 下一周的某个时刻（跨周判据用）


def test_first_read_does_not_burn_the_week(eng):
    """回归测试：**第一次读取不许烧掉本周标记**。

    2026-11-27 的真 bug：新存档 trait_week 为空，第一次 traits() 读取时
    以「证据 0 条」结算并把本周标记写入 ⇒ 这一周之后攒的证据全部作废 ⇒
    traits 永远停在 50（端到端实测 changed={}）。
    """
    assert eng.traits('flash')['initiative'] == 50      # 先读一次（触发首次结算）
    for _ in range(4):
        eng.note_trait_evidence('flash', 'initiative', True)
    r = eng.settle_traits('flash', now=NEXT_WEEK)
    assert r['changed'], '首次读取后攒的证据必须还能结算'
    assert r['changed']['initiative']['delta'] == ae.TRAIT_WEEKLY_CAP


def test_same_week_read_does_not_settle(eng):
    """同一周内反复读，证据必须还在（不许被提前结算掉）。"""
    for _ in range(4):
        eng.note_trait_evidence('flash', 'initiative', True)
    eng.traits('flash')
    eng.traits('flash')
    ev = eng.trait_evidence('flash')['initiative']
    assert ev['pos'] == 4, '同周读取把证据吃掉了：%r' % ev
    assert eng.traits('flash')['initiative'] == 50, '同周就改分值了'


def test_settlement_needs_enough_evidence(eng):
    """证据 3 条 < 门槛 4 条 → 一分不动。"""
    for _ in range(3):
        eng.note_trait_evidence('flash', 'initiative', True)
    r = eng.settle_traits('flash', now=NEXT_WEEK)
    assert r['changed'] == {}
    assert 'initiative' in r['skipped']
    assert eng.traits('flash')['initiative'] == 50


def test_settlement_applies_direction_and_cap(eng):
    """全正面 4 条 → 方向 +1，幅度取限幅 5。"""
    for _ in range(4):
        eng.note_trait_evidence('flash', 'initiative', True)
    r = eng.settle_traits('flash', now=NEXT_WEEK)
    assert r['changed']['initiative']['delta'] == ae.TRAIT_WEEKLY_CAP
    assert eng.traits('flash')['initiative'] == 50 + ae.TRAIT_WEEKLY_CAP


def test_deadzone_blocks_small_change(eng):
    """3 正 1 负 → ratio 0.5 → 2.5 取整 2 → 落在死区（≤3）⇒ 不动。

    这条防的是「稍微有点波动就改性格」，那样用户会觉得她一天一个样。
    """
    for _ in range(3):
        eng.note_trait_evidence('flash', 'orderliness', True)
    eng.note_trait_evidence('flash', 'orderliness', False)
    r = eng.settle_traits('flash', now=NEXT_WEEK)
    assert r['changed'] == {}
    assert '死区' in (r['skipped'].get('orderliness') or '')
    assert eng.traits('flash')['orderliness'] == 50


def test_traits_can_go_down(eng):
    """双向：全负面也能降。好感度只升不降，性情必须能降。"""
    for _ in range(4):
        eng.note_trait_evidence('flash', 'initiative', False)
    r = eng.settle_traits('flash', now=NEXT_WEEK)
    assert r['changed']['initiative']['delta'] == -ae.TRAIT_WEEKLY_CAP
    assert eng.traits('flash')['initiative'] == 45


def test_settlement_is_idempotent_within_week(eng):
    """同一时间段内再结算一次必须 blocked —— 否则开十次面板跳十次。"""
    for _ in range(4):
        eng.note_trait_evidence('flash', 'initiative', True)
    first = eng.settle_traits('flash', now=NEXT_WEEK)
    assert first['blocked'] is False
    after1 = eng.traits('flash')['initiative']
    second = eng.settle_traits('flash', now=NEXT_WEEK + 3600)
    assert second['blocked'] is True, '同一周内二次结算没被拦住'
    assert eng.traits('flash')['initiative'] == after1


def test_evidence_carries_across_weeks_without_loss(eng, monkeypatch):
    """跨周时，上一周攒的证据必须被结算，而不是被清掉。

    ⚠ 这里必须冻住时钟：`note_trait_evidence` 内部按 time.time() 判跨周，
      不动时间的话「下一周第一次记证据」根本不会发生。
    """
    base = 1_700_000_000.0
    monkeypatch.setattr(ae.time, 'time', lambda: base)
    for _ in range(4):
        eng.note_trait_evidence('flash', 'orderliness', False)
    assert eng.traits('flash')['orderliness'] == 50, '同周内不该已经变了'

    monkeypatch.setattr(ae.time, 'time', lambda: base + 7 * 86400)
    eng.note_trait_evidence('flash', 'orderliness', True)   # 跨周：先结算上周
    assert eng.traits('flash')['orderliness'] == 50 - ae.TRAIT_WEEKLY_CAP
    assert eng.trait_evidence('flash')['orderliness']['pos'] == 1
    assert eng.trait_evidence('flash')['orderliness']['neg'] == 0


def test_traits_clamped_at_bounds(eng):
    """连续多周全正面，最多到 100 不许溢出。"""
    base = time.time() + 7 * 86400
    for week in range(30):
        for _ in range(4):
            eng.note_trait_evidence('flash', 'initiative', True)
        eng.settle_traits('flash', now=base + week * 7 * 86400)
    assert eng.traits('flash')['initiative'] == ae.TRAIT_MAX


def test_unknown_axis_rejected_loudly(eng):
    assert eng.note_trait_evidence('flash', 'creativity', True) is False
    assert eng.trait_evidence('flash')['initiative'] == {'pos': 0, 'neg': 0}


# ---------------------------------------------------------------- 心境
def test_mood_accumulates_and_decays_by_half_life(eng, monkeypatch):
    """4 小时前的 +1 事件，现在应只剩一半。"""
    base = 1_700_000_000.0
    monkeypatch.setattr(ae.time, 'time', lambda: base)
    eng.note_mood('flash', 'praise')          # +0.8，时间戳 = base
    assert eng.mood('flash', now=base) == pytest.approx(0.8)
    assert eng.mood('flash', now=base + 4 * 3600) == pytest.approx(0.4)
    assert eng.mood('flash', now=base + 8 * 3600) == pytest.approx(0.2)


def test_mood_clamped(eng, monkeypatch):
    base = 1_700_000_000.0
    monkeypatch.setattr(ae.time, 'time', lambda: base)
    for _ in range(20):
        eng.note_mood('flash', 'praise')
    assert eng.mood('flash', now=base) == ae.MOOD_MAX


def test_mood_label_and_reason(eng, monkeypatch):
    """标签按四舍五入分档：-1 是「有点沉」，-2 才是「低落」。

    ⚠ 本条测试的预期自己错过一次：2 次 tool_fail 合计 -1.0，我原先写成「低落」。
      改成按合计值推算（-0.5×2=-1 → 有点沉；-0.5×4=-2 → 低落）。
    """
    base = 1_700_000_000.0
    monkeypatch.setattr(ae.time, 'time', lambda: base)
    assert eng.mood_label('flash') == '平常'
    eng.note_mood('flash', 'tool_fail')
    assert eng.mood('flash') == pytest.approx(-0.5)
    eng.note_mood('flash', 'tool_fail')
    assert eng.mood('flash') == pytest.approx(-1.0)
    assert eng.mood_label('flash') == '有点沉'
    eng.note_mood('flash', 'tool_fail')
    eng.note_mood('flash', 'tool_fail')
    assert eng.mood('flash') == pytest.approx(-2.0)
    assert eng.mood_label('flash') == '低落'
    assert eng.mood_reason('flash') == ae.MOOD_REASONS['tool_fail']


def test_unknown_mood_kind_rejected(eng):
    assert eng.note_mood('flash', 'chaos') is False
    assert eng.mood('flash') == 0.0


def test_mood_future_timestamp_ignored(eng):
    """时钟被调到未来（或系统时间回拨）时，未来事件不许计入。"""
    assert eng.note_mood('flash', 'late_night', weight=-0.3) is True
    future = ae.time.time() + 999999
    assert eng.mood('flash', now=future) >= ae.MOOD_MIN


# ---------------------------------------------------------------- prompt 文本
def test_prompts_respect_budget(eng):
    assert len(eng.traits_prompt('flash')) <= 120
    assert len(eng.mood_prompt('flash')) <= 60


def test_mood_prompt_empty_when_plain(eng):
    """平常且无原因时不注入任何东西 —— 不要为「今天很正常」占 60 字上下文。"""
    assert eng.mood_prompt('flash') == ''


def test_snapshot_exposes_new_fields(eng):
    snap = eng.snapshot('flash')
    assert 'traits' in snap and 'mood' in snap and 'mood_label' in snap
