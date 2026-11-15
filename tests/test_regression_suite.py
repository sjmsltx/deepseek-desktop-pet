# -*- coding: utf-8 -*-
"""把手动回归器纳入自动检查（2026-11-16 00:05，Owner「纳入」）

## 为什么要包装、不直接改 regresson_test.py

`tests/test_verify_collection_policy.py` 里有硬约束：脚本式模块
（模块级代码 + `sys.exit()`）**不得被 pytest 直接收集**，否则断言失败
会在收集期炸掉整套测试（2026-09-25 外部评审撞过 INTERNALERROR）。

`regression_test.py` 正是这种脚本（`def test(name, fn)` 需人工传参）。
⇒ 正确做法是**包装**：用子进程跑它，读它的汇总行。

## 为什么它此前长期没人管

它登记在 `tests/test_verify_collection_policy.py` 的 `NOT_RUN_BY_VERIFY` 里，
理由写着「不属自动检查」⇒ 40 项里 6 项红，谁也不知道。

## 它现在靠得住吗

2026-11-15 已修（提交 `9704ddb` + 本批）：
· 写盘隔离：不再往用户真实 `chat_memory*.json` 塞假消息
· D2/D3 从假保险改成真测（变异验证：拆掉白名单/语法校验会红）
· H11/H21 断言跟上产品（8 项菜单、联网搜索按钮新名）
· A3 去掉两个文件的 BOM
· H3 不再依赖未入库的本地数据（`models.json` 是 gitignore 的用户数据）
"""
from __future__ import annotations

import io
import os
import re
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, 'regression_test.py')

# 窗口内必须跑到这么多项（防止「脚本半路崩了但汇总行仍是 0 FAIL」）
MIN_ITEMS = 40


def _run():
    env = dict(os.environ)
    env['QT_QPA_PLATFORM'] = 'offscreen'      # 与脚本自己的设置一致，双保险
    env.pop('AC_PET_ALLOW_SELF_EDIT', None)   # 不让外部环境影响闸门相关项
    return subprocess.run(
        [sys.executable, 'regression_test.py'],
        cwd=ROOT, capture_output=True, text=True,
        encoding='utf-8', errors='replace', timeout=600, env=env)


def _chat_display():
    """读用户对话历史的 display（不存在返回 None）"""
    import json
    p = os.path.join(ROOT, 'chat_memory_flash.json')
    if not os.path.isfile(p):
        return None
    try:
        with io.open(p, encoding='utf-8') as f:
            return json.load(f).get('display') or []
    except Exception as exc:
        pytest.skip('读不了 chat_memory_flash.json：%s' % exc)


@pytest.fixture(scope='module')
def result():
    assert os.path.isfile(SCRIPT), '找不到 regression_test.py'
    before = _chat_display()
    proc = _run()
    after = _chat_display()
    setattr(proc, '_before', before)
    setattr(proc, '_after', after)
    return proc


def test_manual_regression_suite_has_no_failures(result):
    """手动回归器必须 0 FAIL。

    失败时把 ❌ 行原样带出来 —— 只报「有几个失败」等于让人重跑一遍才知道是哪项。
    """
    out = result.stdout or ''
    fails = [l.strip() for l in out.split('\n') if '❌' in l]
    # 汇总行形如「总计 40 项：PASS 40 / FAIL 0」
    m = re.search(r'总计\s*(\d+)\s*项：PASS\s*(\d+)\s*/\s*FAIL\s*(\d+)', out)
    assert m, '没找到汇总行（脚本可能半路崩了）\n--- stdout 尾部 ---\n%s\n--- stderr ---\n%s' % (
        out[-1500:], (result.stderr or '')[-800:])
    total, passed, failed = (int(x) for x in m.groups())
    assert failed == 0, '手动回归器有 %d 项失败：\n%s' % (
        failed, '\n'.join(fails[:20]))
    assert total >= MIN_ITEMS, (
        '只跑了 %d 项（应 ≥%d）—— 脚本可能被截断或提前退出' % (total, MIN_ITEMS))
    assert passed + failed == total, 'PASS+FAIL 与总数对不上：%d+%d != %d' % (
        passed, failed, total)


def test_manual_regression_suite_did_not_pollute_user_data(result):
    """跑这一遍不能**新增**任何条目到用户对话历史。

    ⚠ 判据是**增量**，不是绝对存在：
    历史上留过污染（2026-11-06 那 7 组、2026-11-15 那 2 组）时，
    绝对判据会一直红，分不出「这次写坏的」和「以前留下的」。

    这条钉的是 2026-11-06 的原始形状：跑回归器会往真实 chat_memory 里塞
    「（刚才分析到一半走神了…）」+「正文」。即使有人回退隔离，这条会红。
    """
    before = getattr(result, '_before', None)
    after = getattr(result, '_after', None)
    if before is None or after is None:
        pytest.skip('本机没有 chat_memory_flash.json（干净环境）')
    added = len(after) - len(before)
    assert added == 0, (
        '跑回归器后用户对话历史多了 %d 条 ⇒ 写盘隔离失效（或隔离代码排在断言之后）\n'
        '新增内容：%r' % (added, [m.get('text', '')[:30] for m in after[len(before):]]))
