# -*- coding: utf-8 -*-
"""给「出卡也进审计」加锁（2026-11-16 01:22）

## 这锁防的是什么

2026-11-16 之前：`_silent_log(user_facing=True)` 只出卡、**不进审计**。
后果是用户看到卡，去「🧯 最近错误」却找不到 —— 因为那个入口读审计。

这条锁钉两件事：
① `_on_user_facing_failure` 里必须有 `_audit_failure(...)` 调用
② 顺序：审计必须在 `_notify_failure_card` 之前
   （出卡会被去重门丢掉，审计不该被去重影响）

## 为什么用源码断言而不是跑一遍

跑一遍要构造 PetWidget、要改 `governance.LOG_DIR`、要清临时目录 ——
放进 pytest 会让用例变重且容易互相污染。
而这里要钉的是**结构性约束**（有没有这一行、在前还是在后），
源码断言更稳，也不会误报。

真实行为已有端到端验证（见提交正文），这条锁只负责防回退。
"""
import io
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _src():
    with io.open(os.path.join(ROOT, 'desktop_pet.py'), encoding='utf-8') as f:
        return f.read()


def _block():
    s = _src()
    i = s.find('def _on_user_facing_failure')
    assert i > 0, '找不到 _on_user_facing_failure'
    # 取到下一个同类缩进的 def 为止
    j = s.find('\n    def ', i + 10)
    return s[i:(j if j > 0 else i + 3000)]


def test_user_facing_failure_writes_audit():
    """用户可见失败必须落审计（否则「最近错误」看不到它）。"""
    b = _block()
    assert '_audit_failure(' in b, (
        '_on_user_facing_failure 里没有 _audit_failure 调用 ⇒ '
        '用户看到的那张卡在「最近错误」里查不到（2026-11-16 治碎片化前的形状）')


def test_audit_happens_before_card():
    """审计必须在出卡**之前**。

    理由：出卡会被两道去重门丢掉（同代次 / 当天同因），
    但「这件事发生过」是事实记录，不该被去重影响。
    顺序反了就会出现「卡被去重、审计也没写」的双重丢失。
    """
    b = _block()
    i_audit = b.find('_audit_failure(')
    i_card = b.find('_notify_failure_card(')
    assert i_audit > 0 and i_card > 0, '缺审计或出卡调用'
    assert i_audit < i_card, (
        '审计写在了出卡之后 ⇒ 出卡被去重时审计也会被跳过。'
        '顺序应为：先 _audit_failure，后 _notify_failure_card')


def test_audit_uses_distinct_actor():
    """审计的 actor 必须是 ui.failure，与 ai.calls 区分开。"""
    b = _block()
    assert "actor='ui.failure'" in b, (
        '没指定 actor=ui.failure ⇒ 与普通 AI 调用混在一起，无法按来源筛选')


def test_plain_silent_log_does_not_write_audit():
    """普通 `_silent_log`（不带 user_facing）**不许**写审计。

    反方向也要钉：312 处普通降级如果都灌进审计，
    审计会被降级噪音撑爆，「最近错误」反而不好用。
    """
    s = _src()
    i = s.find('def _silent_log')
    j = s.find('\ndef ', i + 10)
    body = s[i:(j if j > 0 else i + 1200)]
    assert '_audit_failure' not in body and 'log_event' not in body, (
        '普通 _silent_log 里出现了审计写入 ⇒ 312 处降级会灌满审计')


def test_recent_errors_reads_audit_not_silent_log():
    """「最近错误」必须读审计（防止有人改成读 pet.log）。"""
    s = _src()
    i = s.find('def recent_errors_text')
    assert i > 0
    j = s.find('\n    def ', i + 10)
    body = s[i:(j if j > 0 else i + 2000)]
    assert 'recent_failure_records' in body, (
        'recent_errors_text 不再读 governance.recent_failure_records ⇒ '
        '「最近错误」与审计脱钩，出卡与可查会再次不一致')
