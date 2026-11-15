# -*- coding: utf-8 -*-
"""给 DeepSeek TTS 的引擎分派加锁（2026-11-16 02:12）

钉的是 2026-11-16 修掉的那条：
`VOICE_CHOICES` 里有 DeepSeek 音色（设置里能选），但 `engine_plan()`
没有 deepseek 分支 ⇒ 选了静默降级到 edge，用户以为换了声线实际没换。

这条锁要保证：**只要设置里能选到某种引擎，engine_plan 就必须认识它**。
"""
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture(scope='module')
def vio():
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    import voice_io
    return voice_io


def _plan(vio, engine='', voice=''):
    v = vio.VoiceIO.__new__(vio.VoiceIO)     # 不跑 __init__（会建线程）
    v.engine = engine
    v.voice = voice
    return vio.VoiceIO.engine_plan(v)


def test_deepseek_voice_is_honoured(vio):
    """选 DeepSeek 音色 ⇒ 真走 DeepSeek（不是静默换 edge）。

    这是 2026-11-16 修掉的缺陷：`_set_voice_name` 只写 voice_name 不写 engine，
    而 engine_plan 原先没有 deepseek 分支 ⇒ 返回 ['edge','offline']。
    """
    for voice in ('deepseek:stella', 'deepseek:tide'):
        got = _plan(vio, '', voice)
        assert got[0] == 'deepseek', (
            '选了 %r 却没优先用 deepseek，实际 %r ⇒ 用户以为换了声线、其实没换'
            % (voice, got))
        assert 'offline' in got, '降级链里必须保留 offline（否则没声音）'


def test_every_choice_in_voice_choices_is_recognized(vio):
    """`VOICE_CHOICES` 里出现的每个引擎，`engine_plan` 都必须认识。

    这条是通用防线：以后往选单里加新引擎（比如又接一家 TTS），
    忘了在 engine_plan 加分支时，这里会红。
    """
    engines = {e for _v, _lab, e in vio.VOICE_CHOICES}
    for eng in sorted(engines):
        # 取该引擎的第一条声线做样本
        sample = next(v for v, _l, e in vio.VOICE_CHOICES if e == eng)
        got = _plan(vio, '', sample)
        assert got[0] == eng, (
            '选单里有引擎 %r（声线 %r），但 engine_plan 返回 %r ⇒ '
            '选了不生效（静默降级）' % (eng, sample, got))


def test_edge_and_offline_unchanged(vio):
    """另外两种不能被我改坏。"""
    assert _plan(vio, '', 'edge:zh-CN-XiaoxiaoNeural') == ['edge', 'offline']
    assert _plan(vio, '', 'offline:Huihui') == ['offline']


def test_explicit_engine_engine_still_wins(vio):
    """显式设了 engine 时以它为准（原有语义不变）。"""
    got = _plan(vio, 'deepseek', 'deepseek:stella')
    assert got == ['deepseek', 'offline'], got
