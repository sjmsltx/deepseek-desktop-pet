# -*- coding: utf-8 -*-
"""
DeepSeek 桌宠助手 v5
====================
动画系统 v2（自然版）：
- 呼吸：整图缩放 1%（轻微起伏）
- 呆毛摆动：头顶头发层独立 ±8° 旋转
- 眨眼：blink 立绘局部替换眼睛区域（整图切换，150ms）
- 尾巴动感：整图 ±1.5° 低频摇摆（幅度小，不显全身晃动）
- 保留：双角色、位置记忆、打字机、托盘、连击等全部功能

运行：python desktop_pet.py
"""
import sys
import os
import json
import random
import math
import time
import ctypes
import threading  # v6.18 ApiStats 需要
import datetime  # v6.18 ApiStats 需要（record/调试日志）
import winsound

# P1 模块化：系统工具层 / 存储层（拆自本文件，纯函数无 UI 依赖）
from pet_sysutils import (
    check_dangerous as _check_dangerous,
    read_clipboard_text as _read_clipboard_text,
    write_clipboard_text as _write_clipboard_text,
    run_ps as _run_ps,
    volume_ps as _volume_ps,
    quote_ps_single as _ps_quote,
    open_shell_target as _open_shell_target,
    open_url as _open_url,
    open_search_url as _open_search_url,
    is_safe_process_name as _is_safe_process_name,
)
from pet_storage import atomic_write_json as _atomic_write_json_impl, atomic_write_text as _atomic_write_text
from pet_log import get_logger
from pet_docs import (read_docx_text, read_pdf_text, read_xlsx_text, read_pptx_text,
                        ocr_image, read_own_file, TEXT_BY_KIND)
from pet_selfcode import search_code, write_file_tool, edit_own_code

log = get_logger('ui')
from api_stats import ApiStats
from deepseek_client import chat_completions, stream_chat_completions, beta_endpoint
from memory_store import load_memory, save_memory, remember_fact
from memory_engine import search_memory, search_memory_for_injection, extract_memories
from chat_render import split_rich_blocks, split_md_blocks, md_to_html, md_table, looks_like_table
from chat_cards import CodeCard as _CodeCard, TableCard as _TableCard
from prompt_builder import guess_status, build_memory_block, build_todo_block, build_system_prompt
from recycle_box import (human_size as _human_size,
                         recycle_available as _recycle_available,
                         recycle_paths as _recycle_paths,
                         refuse_reason as _recycle_reason)

from memory_engine import build_l0_block
# v3.7（2026-11-06）：写入边界 —— 决定这条记忆该进 facts 还是 events
import memory_write_policy as mwp
import memory_ledger as mledger
import memory_usage as musage
from memory_events import is_recomputable_notice
import memory_fact_evict as _mfe      # 事实层权重/淘汰（2026-11-04）
from code_checker import check_python_blocks
import pet_bubble as pb  # 气泡/Markdown 渲染装配层（批 3）
import pet_anim as anim  # 状态机与动画（低耦合段，批 4）
from pet_anim import SCENE_ACTIONS  # 场景动作表（批 4）
from care_engine import user_idle_minutes, judge_wakeup, followup_message
import care_engine  # v6.60 批4：兜底关心措辞库（fallback_lines / pick_fallback）
import pet_foreground as fgwin  # 前台程序感知（v6.59，可选·默认关闭；隐私边界见模块头部）
from model_registry import (ModelRegistry, clamp_tokens, clamp_effort, DEFAULT_ENDPOINT,
                            DEFAULT_EFFORT, MAX_OUTPUT_TOKENS, MIN_OUTPUT_TOKENS)
from model_manager_ui import ModelManagerDialog  # Phase 2 模型管理对话框
from vision_helper import build_vision_content  # v6.62 图片直送模型（视觉）
from side_panel import SidePanel            # v6.65 右侧信息栏（多页签，可增删）
from asr import AsrEngine                   # v6.66 离线语音输入（WinRT）
from files_api import FilesCache, build_content_via_files  # v6.62 图片走 Files API 复用
from voice_io import (VoiceIO, VOICE_CHOICES as _VOICE_CHOICES, DEFAULT_VOICE,  # v6.63/6.64 语音
                       DEFAULT_MAX_CHARS as _VOICE_MAX_CHARS_DEFAULT)
from settings_ui import SettingsDialog  # Phase 5 统一设置窗口
from tools_registry import AI_TOOLS, TOOL_STATUS, tools_for_mode, strict_tools
from tools_executor import get_time_str, calculate_expr, lock_screen_now, query_weather, parse_choices
from PySide6.QtCore import (Qt, QTimer, QPoint, QRect, QRectF, Signal, Slot as QtSlot,
                            QObject, QEvent)
from PySide6.QtGui import (QPixmap, QPainter, QColor, QAction, QPainterPath, QFont, QIcon, QImage, QTransform, QCursor,
                           QFontMetrics)
from PySide6.QtWidgets import (
    QApplication, QWidget, QLabel, QMenu, QGraphicsOpacityEffect,
    QVBoxLayout, QHBoxLayout, QPushButton, QFrame, QSizePolicy,
    QSystemTrayIcon, QTextBrowser, QTextEdit, QLineEdit, QInputDialog, QScrollArea,
    QListWidget, QListWidgetItem, QAbstractItemView,
    QMessageBox,
)
from mcp_bridge import McpBridge  # v6.20 MCP 桥接（外部 MCP server 工具接入）
from plugin_manager import PluginManager  # v6.21 插件系统（tool/menu/rules/theme/skill）
from affection_engine import AffectionEngine  # v6.30 好感度引擎
from memory_events import MemoryEvents  # v6.30 回忆日志
from affection_ui import RelationDialog, CostBubble, MemoriesDialog  # v6.30 关系面板/费用气泡/回忆相册
from affection_ui import DiaryDialog   # 2026-11-27 P2 日记
from pet_minigames import GameWindow  # v6.30 小游戏（v6.58 主题接入见 _publish_theme）
from pet_theme import DEFAULT_THEME, TOKEN_GROUPS  # v6.57 主题 token 唯一源（A1：原内联在本文件）
import pet_theme                                  # v6.58 A2-2：生效主题通道（set_active/subscribe）
import platform_layer as pl  # v6.72 批次2：平台能力统一门面（自启/窗口特效已收编）

# Windows DWM 常量（保留 DWMWA_NCRENDERING_POLICY 备用于未来阴影处理）
DWMWA_NCRENDERING_POLICY = 2
DWMNCRP_DISABLED = 1
WS_EX_TOOLWINDOW = 0x80

if getattr(sys, 'frozen', False):
    # PyInstaller 打包：资源在 exe 同目录（用户放 assets/config.json 在旁边）
    BASE_DIR = os.path.dirname(sys.executable)
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))
OCR_PS1 = os.path.join(BASE_DIR, 'ocr_helper.ps1')
LIVE2D_MODEL = os.path.join(BASE_DIR, 'assets', 'live2d', 'mao', 'Mao.model3.json')
ASSETS = os.path.join(BASE_DIR, 'assets')
ASSETS_POOL = os.path.join(BASE_DIR, 'assets_3.0')   # ⭐ 素材池（Owner 2026-10-03 批「接入」✓ 未跟踪 ✓ 零拷贝）
CONFIG_PATH = os.path.join(BASE_DIR, 'config.json')

#: 记忆抽取/摘要用的采样温度。**固定 0，不受设置里的「采样温度」影响。**
#:
#: 为什么必须固定（2026-11-08 实测）：
#:   原来这条请求没传 temperature，走 API 默认值（偏高）。同一段对话、同一提示词跑两遍，
#:   3 段里只有 1 段抽出相同结果，另一段的条目数在 1 与 0 之间跳。
#:   后果不是「有点随机」，而是**任何对抽取策略的改动都无法验证** —— 条数一跳，
#:   「改好了还是变差了」全成噪声（我据此做过一次 A/B，结论不可用）。
#: 语义上也该固定：记忆写入是「记录事实」，不是「创作」，同一段对话不该每次抽出不同的条目。
#: 设置里的「采样温度」只作用于主对话，与本常量无关（那条走的是另一条调用路径）。
EXTRACT_TEMPERATURE = 0.0

#: 检索重排（rerank）请求的固定参数。**不受设置里的「思考模式 / 思考强度 / 采样温度」影响。**
#:
#: 为什么要写死（2026-11-14 三轮实测，29 用例 × 5 档 max_tokens）：
#:   ① 必须关思考。这个请求原先没走 `_thinking_fields()`，走的是 API 默认
#:      （思考开启 + effort=high），而推理 token 与正文**共享** max_tokens：
#:          默认思考 + mt=60  ⇒ 27/29 截断，正文 0 字，拿到 1 条
#:          默认思考 + mt=800 ⇒ 仍有 1/29 截断（false/f03 该例推理要 >800）
#:          关思考   + mt=60  ⇒ 0 截断，正文 10~15 字
#:      ⇒ **抬上限治不好**（某些输入的推理长度没有上界），关思考才是有界的解。
#:      这一档任务只是「从 2~3 条候选里挑编号」，不需要推理链。
#:   ② 上限给 200 而不是 60：关思考后正文实测 10~15 字，200 是余量。
#:      max_tokens 不按上限计费，只按实际输出计费 ⇒ 留余量不额外花钱。
#:   ③ 温度固定 0，但**它只在关思考之后才生效**（2026-11-14 二次实测更正）。
#:
#:      官方文档：「思考模式不支持 temperature、top_p、presence_penalty、
#:      frequency_penalty。设置参数不会报错，但也不会生效。」
#:
#:      ⇒ 我原先把「同一候选集两次跑出 13 与 16 条」归因为「没传温度」是错的 ——
#:        那两次在**开思考**状态下跑，温度根本不起作用；真凶是思考链采样。
#:
#:      2×2 实测（5 用例 × 6 次/格，生产库 memory.json）：
#:          开思考 + temp=0      → 均 1.2 种结果（83~100%）┐ 两者一致
#:          开思考 + 不传 temp   → 均 1.2 种结果（67~100%）┘ ⇒ 证实温度被忽略
#:          关思考 + temp=0      → **均 1.0 种结果（全部 100%）**
#:          关思考 + 不传 temp   → 均 1.6 种结果（50~100%）
#:      ⇒ 温度是「关思考之后才生效」的**必要保险**，不是可选装饰。
#:
#:   ④ **不要试图「保留思考、只把推理调小」——协议里没有比 high 更低的合法档位**
#:      （2026-11-14，外部复核指出、我核实文档确认）：
#:
#:      官方文档：思考强度只有 `high` / `max` 两档；出于兼容考虑
#:      `low`、`medium` 会被映射为 `high`，`xhigh` 映射为 `max`。
#:      ⇒ 传 low 等于传 high，不是「更省的档」。
#:
#:      我一度把 low 当成独立低档来比较（测出 low 均值 74 > high 均值 58，
#:      当时解读为「压低不了」）。那个解读是错的 —— 两个数字本就是同一档的两次采样。
#:      ⚠ 正确理由是「没有这个档」，不是「实测压不下来」：
#:        前者能终结这个方向，后者会诱使人再拿大样本重测一遍。
#:
#:      另：传文档外的值（none / minimal）服务端静默接受、不报错、也不起作用。
#:      ⇒ 参数写错不会红，只会静默变成默认行为 —— 这也是为什么必须显式关思考。
#:
#:      ⛔ 因此不要把 thinking 改回 enabled 而指望温度兜底：
#:         一旦开启思考，temperature 静默失效，结果重新变得不确定，
#:         而所有参数类测试仍然是绿的（字段还在、值还是 0.0）。
#:         数据集：tools/eval/experiment/results/rerank-determinism-20261114.json
#:
#: ⚠ 修完后仍有约 55% 返回空，但那是**真弃权**（模型输出 `{"ids": []}`），
#:   不是截断。设计如此，不是故障（上层语义：空 = 这一轮不注入）。
RERANK_THINKING_FIELDS = {'thinking': {'type': 'disabled'}}
RERANK_MAX_TOKENS = 200
RERANK_TEMPERATURE = 0.0
# D1（2026-09-26）：闸门卡片“当日同因只一张”的**落盘态**（跨重启/多实例有效 ✓；
# ⛔ 不写 config.json ✗ —— 守 09-25「挂起不落盘」口径 ✓）
GATE_CARD_STATE_PATH = os.path.join(BASE_DIR, 'logs', 'gate_card_state.json')

# ⭐ D11-2（2026-10-11）：受「当天同因只一张」**日门**保护的类别 ✓
#   ⛔ 不是所有卡一刀切 ✗ —— 单次失败提示（工具失败/上游超时等）本就该即时出 ✓
#   这两类都是**结论卡**：本地闸门=日成本上限；额度=账户余额不足（后者正是 _post_stream 那条路 ✓）
#   key 按 kind 归类 ✓（与既有落盘形状 keys: ['balance','daily_cost'] 对齐 ✓）
#   ⭐ 刻意放**模块级** ✓（非类属性 ✗）：出口 `_notify_failure_card` 会被非 PetWidget 替身调用，
#      类属性会 AttributeError ✗（本次实测踩到 ✓）
GATE_CARD_KINDS = ('本地闸门', '额度')
GATE_CARD_KIND_KEY = {'本地闸门': 'daily_cost', '额度': 'balance'}


def _gate_card_key_for(diag, kind=''):
    """⭐ D11-2：出口内日门的**归类** ✓（模块级 ✓ 供非 PetWidget 替身调用 ✓）

    优先级：**先按 Diag.cause 文本细分** ✓ > kind 兜底映射 ✓
    ⛔ 只按 kind 太粗 ✗ —— `本地闸门` 这一个 kind **同时**装了两件事：
      · 「达到日上限」→ 应归 `daily_cost`
      · 「账户余额不足」→ 应归 `balance`
    ⇒ 若只按 kind ⇒ 两类被压成一张 ✗（会误吞真的告警 ✓ 实测被用例抓到 ✓）
    """
    _w = str(getattr(diag, 'cause', '') or '')
    if '余额' in _w:
        return 'balance'
    if '上限' in _w:
        return 'daily_cost'
    return GATE_CARD_KIND_KEY.get(kind, 'other')
MODELS_PATH = os.path.join(BASE_DIR, 'models.json')   # 模型档案（模型身份的唯一来源）
MEMORY_PATH = os.path.join(BASE_DIR, 'memory.json')
TODO_PATH = os.path.join(BASE_DIR, 'todos.json')
AFFECTION_PATH = os.path.join(BASE_DIR, 'affection.json')   # v6.30 好感度
MEMORIES_PATH = os.path.join(BASE_DIR, 'memories.json')     # v6.30 回忆日志

# ---------- v6.54：静默异常统一出口 ----------
# 背景：全面体检发现 122 处 `except ...: pass/continue`——出问题时“它怎么不记得了 / 怎么不动了”
# 完全无痕。这里提供统一出口：**只记日志**（logs/pet.log，INFO 级），不改变任何行为。
# 重点覆盖“用户可感知失败”的路径：AI 任务链 / 数据落盘 / 记忆提取 / 工具执行 / 用量统计 / 系统集成。
def _silent_log(where, exc, *, user_facing=False):
    """静默异常统一出口（v6.54）；v1-B 增加 ``user_facing``。

    ``user_facing=True`` = **用户能看懂也能行动**的失败（用户直接触发 / 影响用户可感知资产）✓
    → 除写日志外，再经**唯一出口** ``App._notify_failure_card`` 出一张四段卡片 ✓。
    ⛔ 默认 ``False``：内部清理、降级、自身审计、逐条跳过等一律**不出卡** ✗（防刷屏）。
    """
    try:
        get_logger('silent').info('%s | %s: %s', where, type(exc).__name__, exc)
    except Exception:
        pass          # 日志系统自己不能把主程序拖垮
    if user_facing:
        try:
            _hook = _FAIL_CARD_HOOK
            if _hook is not None:
                _hook(where, exc)
        except Exception:
            pass      # v1-B：出卡失败绝不影响主流程 ✓


_FAIL_CARD_HOOK = None      # v1-B：由 App 在 __init__ 注入（卡片唯一出口的桥）✓

# 缺陷 1：饥饿气泡的**食物类表情池**（随机取 ✓ 不写死单一个 ✗；Owner 2026-09-25 22:58 裁定）
HUNGRY_EMOJI_POOL = ('🍚', '🍜', '🍗', '🥢', '🍴', '😋', '🍖', '🥟', '🍞', '🍎')
def _set_fail_card_hook(fn):
    global _FAIL_CARD_HOOK
    _FAIL_CARD_HOOK = fn


def _audit_failure(exc, *, actor='ai.calls', action='对话', context='对话', detail='', count=True):
    """L5：把一次失败写进审计（kind=error），并返回归因结构（供卡片复用）。

    为什么要两条路都走：``_silent_log`` 只给排查的人看 ✓ 而审计是“可解释”的根 ✗
    —— 今天两个缺陷正是从 silent 日志里捞出来的 ✓ 所以关键失败要**同时**落审计（可被“最近错误”类入口读到 ✓）。
    约束：不抛异常 ✓ 审计不可用不影响主流程 ✓ 归因不可用时仍写一条退化的审计 ✓

    v1-B：``count=False`` 表示**弃权**（本轮已被用户 /stop 顶替）→ 只留 silent 日志，
    **不计入判错统计**（外部评审 v1-B 定案 ②）✗。
    """
    diag = None
    try:
        import pet_diagnosis as _diag
        diag = _diag.explain_error(exc, detail=detail, context=context)
    except Exception as _exc:
        _silent_log('_audit_failure:diag', _exc)
    try:
        import governance as _gov
        if not count:
            get_logger('silent').info('yielded（弃权不计判错） | %s: %s', type(exc).__name__, exc)
            return diag
        if diag is not None:
            _detail = '%s ｜ 层=%s ｜ %s' % (diag.cause, diag.layer, diag.raw)
        else:
            _detail = '%s: %s' % (type(exc).__name__, exc)
        _gov.log_event('error', actor, action, _detail, allowed=False)
    except Exception as _exc:
        _silent_log('_audit_failure:audit', _exc)
    return diag


def _asset_prefix(role):
    """⭐ 立绘绑定（Owner 2026-10-03）：档案 `appearance.portrait` 有值 → 当作该角色的**资产目录前缀** ✓

    · 留空 / 未配 / 目录不存在 → ⭐ **回落角色 key** ✓（**行为与从前完全一致** ✓）
    · 查档案失败 → 回落 key ✓ **不崩** ✗
    · ⭐ 允许在两个根下解析：`assets/<名前缀>/` ✓ 或 ⭐ **`assets_3.0/<名前缀>/`（素材池 ✓ 零拷贝 ✓）** ✓
      —— ⛔ **不复制任何图片** ✗（池子故意不入库 ✓ 复制会把仓库撑爆 ✗）
    · ⛔ 不缓存（免得界面改完不生效 ✗）；`registry.get()` 是内存字典查找 ✓ 开销可忽略 ✓
    """
    r = str(role)
    try:
        reg = globals().get('MODEL_REGISTRY')
        p = reg.get(r) if reg is not None else None
        v = str(getattr(p, 'portrait', '') or '').strip()
        # ⛔ 只接受单段目录名 ✗（防路径穿越 ✓）
        if v and ('/' not in v and '\\' not in v and '..' not in v):
            for _root in (ASSETS, ASSETS_POOL):
                if os.path.isdir(os.path.join(_root, v)):
                    return v
    except Exception as _exc:
        _silent_log('_asset_prefix', _exc)
    return r


def _asset_dir_for(pfx, role):
    """按前缀找**存在的**目录（先 `assets/` ✓ 后 `assets_3.0/` ✓）；都无 → `assets/<role>/` ✓。"""
    for _root in (ASSETS, ASSETS_POOL):
        d = os.path.join(_root, pfx)
        if os.path.isdir(d):
            return d
    return os.path.join(ASSETS, role)


# ⭐ 贴边系（peek*）**不得跨角色回落**（2026-10-22 Owner 报「待机与吸附不是同一个人」）：
#   素材池里没有贴边图时，原逻辑会跳到 `assets/<role>/` 拿**老角色**的贴边图 ✗
#   ⇒ 换角色后待机是新角色、贴边是老角色。现改为只在本角色前缀目录内回落（最终落到自己的 idle）。
_PEEK_STATES = frozenset((
    'peek', 'peek_top', 'peek_bottom',
    'peek_sleep', 'peek_bottom_sleep',
    'peek_hungry', 'peek_top_hungry', 'peek_bottom_hungry',
))


def _pick_asset(d, stem):
    """在目录 d 里取 `<stem>.png`；**优先 `<stem>_alpha.png`**。

    ⭐ 素材池（assets_3.0）约定：裸版是白底或绿幕，`_alpha` 才是抠好的透明版。
      此前直接拼裸名 ⇒ 待机背景不透明（Owner 2026-10-22 报的第二个问题）。
    ⭐ 没有 `_alpha` 变体时（flash/pro 等老素材）行为与从前完全一致 ✓
    """
    for name in ('%s_alpha.png' % stem, '%s.png' % stem):
        p = os.path.join(d, name)
        if os.path.exists(p):
            return p
    return None


def asset(role, state):
    pfx = _asset_prefix(role)          # ⭐ 立绘绑定：优先用档案指定的资产目录 ✓ 否则用 key ✓
    _dir = _asset_dir_for(pfx, role)
    p = _pick_asset(_dir, '%s_%s' % (pfx, state))
    if p:
        return p
    if pfx != role and state not in _PEEK_STATES:
        # ⭐ 前缀目录里没这张 → 再试角色 key 目录（两个根都试 ✓）
        #   ⛔ 贴边系除外 ✗ —— 见 _PEEK_STATES 上方注释
        p0 = _pick_asset(_asset_dir_for(role, role), '%s_%s' % (role, state))
        if p0:
            return p0
    # v6.30 兜底：新状态素材缺失时降级到已有状态
    fallback = {'hungry': 'eating', 'victory': 'happy', 'defeat': 'sad',
                'kiss': 'hug_whale', 'shy_hug': 'hug_whale'}
    fb = fallback.get(state)
    if fb:
        p2 = _pick_asset(_dir, '%s_%s' % (pfx, fb))
        if p2:
            return p2
    p3 = _pick_asset(_dir, '%s_idle' % pfx)
    if p3:
        return p3
    p4 = _pick_asset(_asset_dir_for(role, role), '%s_idle' % role)   # 最终回落：原行为 ✓
    if p4:
        return p4
    return os.path.join(_asset_dir_for(role, role), f'{role}_idle.png')

# ============ 国际化（v6.20，右键菜单/提示/AI 回复语言） ============
UI_ZH = {
    'menu_role': '🎭 角色', 'menu_chat': '🤖 和 AI 聊天', 'menu_interact': '💬 互动',
    'say': '💬 说句话', 'think': '🤔 思考一下', 'random': '🎲 随机动作', 'sleep': '💤 睡觉/唤醒',
    'toggle_chat': '💬 隐藏/显示聊天窗口', 'active_care': '💗 主动关心',
    'edge_mode': '📌 贴边模式：', 'edge_hidden': '完全消失', 'edge_peek': '扒边',
    'menu_actions': '🎬 动作', 'menu_personality': '🎭 性格切换', 'menu_settings': '⚙️ 设置',
    'api_setting': '🔑 API 设置…', 'search_setting': '🌐 联网搜索', 'dlg_search': '联网搜索设置', 'attach_tip': '附加文件', 'model_menu': '🎯 角色模型', 'current': '当前', 'thinking': '思考模式', 'temperature': '采样温度', 'model_mgr': '🎯 模型管理…',
    'style_menu': '💬 回复风格', 'token_menu': '📝 回复长度', 'custom': '🎯 自定义…',
    'city': '🌆 默认城市…', 'custom_personality': '🎭 自定义性格…',
    'memory_menu': '🧠 记忆管理', 'view_memory': '📋 查看记忆', 'delete_memory': '🗑 删除一条…', 'clear_memory': '🧹 清空全部…',
    'export_chat': '📤 导出聊天记录', 'mem_who': '谁', 'mem_select_all': '全选', 'mem_select_none': '全不选', 'mem_select_me': '只选我', 'mem_select_pet': '只选桌宠', 'mem_export': '导出', 'autostart': '🚀 开机自启', 'on': '（已开）', 'off': '（已关）',
    'hide_tray': '🏠 最小化到托盘', 'exit': '✕ 退出',
    'dsh_panel': '🐳 打开 DSH 面板（3.0）', 'dsh_panel_fail': '🫧 DSH 面板打不开：',
        'dsh_opening': '⏳ 正在打开 DSH…（后台进行，不卡界面）',
        'dsh_starting': '⏳ DSH 服务没在运行，正在启动它（约 10~30 秒，界面不会卡）…',
        'confirm_timeout_note': '⚠️ 等了你 %(s)d 秒没回应（可能窗口被挡住）→ 已按「不确认」处理，随时可以再点一次 ✓',
        'dsh_start_ask': 'DSH 服务没在运行。\n\n是否现在启动它？（约 10~30 秒，期间界面不会卡）',
        'dsh_start_cancelled': '已取消：没有启动 DSH（服务未运行）。',
        'dsh_panel_missing': '🐳 DSH 面板（⚠️ 未检测到 DSH，需先安装或设置 DSH_ROOT）',
        'collab_panel': '🍵 打开协作台（本机 %(port)d）',
        'collab_opening': '⏳ 正在打开协作台…（后台进行，不卡界面）',
        'collab_starting': '⏳ 协作台没在运行，正在启动它（本机只读面，界面不会卡）…',
        'collab_start_ask': '协作台没在运行。\n\n是否现在启动它？（只监听本机 127.0.0.1:%(port)d，界面不会卡）',
        'collab_start_cancelled': '已取消：没有启动协作台（服务未运行）。',
        'collab_fail': '🫧 协作台打不开：',
    'language_menu': '🌐 语言', 'language_zh': '中文', 'language_en': 'English',
    'chat_placeholder': '和桌宠聊天…（Enter 发送，Shift+Enter 换行，/clear 清空）',
    'person_gentle': '温柔', 'person_tsundere': '傲娇', 'person_sarcastic': '吐槽', 'person_energetic': '元气', 'person_cold': '高冷',
    'style_short': '极简', 'style_normal': '标准', 'style_detailed': '详细',
    'tok_short': '短（500）', 'tok_normal': '标准（1000）', 'tok_long': '长（2000）', 'tok_xlong': '超长（4000）', 'tok_max': '极长（16000）', 'tok_big': '超长2（32000）', 'tok_huge': '超长3（64000）', 'tok_xhuge': '极限（128000）',
    'lang_hint': '请用中文回复。', 'lang_switched': '语言已切换为中文',
    'dlg_api': '🔑 API 设置', 'dlg_model': '模型设置', 'dlg_city': '默认城市',
    'dlg_personality': '自定义性格', 'dlg_tokens': '回复长度',
    'dlg_delete_mem': '删除记忆', 'dlg_clear_mem': '清空记忆', 'dlg_confirm': '⚠️ 危险操作确认',
    'allow': '允许执行', 'deny': '拒绝', 'show_pet': '🏠 显示桌宠',
    'archive': '📦 存档并清空对话', 'mem_mgr': '🖥️ 管理窗口…', 'mem_add': '➕ 添加记忆', 'mem_delete': '🗑 删除选中', 'mem_all': '全部',
    'mem_search': '🔍 搜索记忆…', 'mem_imp': '重要度', 'mem_content': '内容', 'mem_role': '角色', 'mem_time': '时间', 'mem_edit': '编辑',
    'reminder_menu': '⏰ 提醒管理', 'rem_left': '剩余', 'rem_type': '类型', 'rem_cancel': '🗑 取消选中',
    'rem_clear': '🧹 清空全部', 'rem_none': '暂无提醒', 'rem_followup': '回访', 'rem_normal': '提醒',
    'mem_backup': '💾 备份记忆', 'mem_import': '📥 导入记忆',
    'l2d_preview': '🔧 Live2D 调试窗口', 'mode_menu': '🎭 显示模式', 'mode_static': '🖼️ 静态立绘', 'mode_live2d': '🎬 Live2D 模式',
    'l2d_model_menu': '🤖 Live2D 模型', 'l2d_no_model': '未找到模型',
    'main_area': '🗂 主区', 'main_area_hint': '主区只装侧栏放不下的东西：待办管理、便签长文、用量分析。关掉不影响桌面宠物。',
    'main_area_empty': '还没有注册任何面板',
    'main_stats': '📈 用量分析',
    'main_stats_hint': '按天表格 + 三张趋势图（花费/构成/活跃度）。'
                       '内容比主区高，上下滚动看全部。',
    'main_starmap': '🌌 记忆星图',
    'main_starmap_hint': '记忆的宏观形状：拖动平移、滚轮缩放、点星看详情。每 3 秒自动同步新记忆。',
    'main_overview': '概览',
    'main_note': '📝 便签长文',
    'main_note_hint': '侧栏便签只有 186px 宽，长文在这里写；与侧栏同一份数据，改哪边都一样。',
    'main_note_new': '＋ 新建便签',
    'main_note_empty': '还没有便签 —— 点「＋ 新建便签」开始',
    'main_note_chars': '%d / %d 字',
    'main_note_title_hint': '标题（留空则用正文第一行）',
    'main_note_del': '🗑 删除本便签',
    'main_note_del_title': '删除便签',
    'main_note_del_confirm': '确定删掉「{name}」？删了就找不回来了。',
    'main_note_unnamed': '空便签',
    'todo_menu': '📋 待办管理', 'todo_status': '状态', 'todo_time': '时间', 'todo_add': '➕ 添加',
    'todo_done': '✅ 完成选中', 'todo_del': '🗑 删除选中', 'todo_clear_done': '🧹 清空已完成',
    'todo_placeholder': '输入待办事项，回车添加…', 'todo_empty': '暂无待办',
}
UI_EN = {
    'menu_role': '🎭 Characters', 'menu_chat': '🤖 Chat with AI', 'menu_interact': '💬 Interact',
    'say': '💬 Say something', 'think': '🤔 Think', 'random': '🎲 Random action', 'sleep': '💤 Sleep/Wake',
    'toggle_chat': '💬 Show/Hide chat', 'active_care': '💗 Proactive care',
    'edge_mode': '📌 Edge mode: ', 'edge_hidden': 'Hidden', 'edge_peek': 'Peek',
    'menu_actions': '🎬 Actions', 'menu_personality': '🎭 Personality', 'menu_settings': '⚙️ Settings',
    'api_setting': '🔑 API Settings…', 'search_setting': '🌐 Web Search', 'dlg_search': 'Web Search Settings', 'attach_tip': 'Attach files', 'model_menu': '🎯 Models', 'current': 'Current', 'thinking': 'Thinking', 'temperature': 'Temperature', 'model_mgr': '🎯 Model Manager…',
    'style_menu': '💬 Reply style', 'token_menu': '📝 Reply length', 'custom': '🎯 Custom…',
    'city': '🌆 Default city…', 'custom_personality': '🎭 Custom personality…',
    'memory_menu': '🧠 Memory', 'view_memory': '📋 View memory', 'delete_memory': '🗑 Delete one…', 'clear_memory': '🧹 Clear all…',
    'export_chat': '📤 Export chat', 'mem_who': 'Who', 'mem_select_all': 'All', 'mem_select_none': 'None', 'mem_select_me': 'Me only', 'mem_select_pet': 'Pet only', 'mem_export': 'Export', 'autostart': '🚀 Auto-start', 'on': ' (ON)', 'off': ' (OFF)',
    'hide_tray': '🏠 Minimize to tray', 'exit': '✕ Exit',
    'dsh_panel': '🐳 Open DSH panel (3.0)', 'dsh_panel_fail': '🫧 Cannot open DSH panel: ',
        'dsh_opening': '⏳ Opening DSH… (background, UI stays responsive)',
        'dsh_starting': '⏳ DSH service not running; starting it (10-30s, UI stays responsive)…',
        'confirm_timeout_note': '⚠️ No answer in %(s)ds (window may be covered) → treated as "No"; you can click again anytime ✓',
        'dsh_start_ask': 'DSH service is not running.\n\nStart it now? (about 10-30s, UI will not freeze)',
        'dsh_start_cancelled': 'Cancelled: DSH was not started (service not running).',
        'dsh_panel_missing': '🐳 DSH panel (⚠️ DSH not detected; install it or set DSH_ROOT)',
        'collab_panel': '🍵 Open collab console (local %(port)d)',
        'collab_opening': '⏳ Opening collab console… (background, UI stays responsive)',
        'collab_starting': '⏳ Collab console not running; starting it (local read-only)…',
        'collab_start_ask': 'Collab console is not running.\n\nStart it now? (local only 127.0.0.1:%(port)d, UI will not freeze)',
        'collab_start_cancelled': 'Cancelled: collab console was not started (service not running).',
        'collab_fail': '🫧 Cannot open collab console: ',
    'language_menu': '🌐 Language', 'language_zh': '中文', 'language_en': 'English',
    'chat_placeholder': 'Chat with pet… (Enter send, Shift+Enter newline, /clear reset)',
    'person_gentle': 'Gentle', 'person_tsundere': 'Tsundere', 'person_sarcastic': 'Sarcastic', 'person_energetic': 'Energetic', 'person_cold': 'Cold',
    'style_short': 'Minimal', 'style_normal': 'Normal', 'style_detailed': 'Detailed',
    'tok_short': 'Short (500)', 'tok_normal': 'Normal (1000)', 'tok_long': 'Long (2000)', 'tok_xlong': 'Extra (4000)', 'tok_max': 'Very long (16000)', 'tok_big': 'XXLong (32000)', 'tok_huge': 'XXXLong (64000)', 'tok_xhuge': 'Max (128000)',
    'lang_hint': 'Please reply in English.', 'lang_switched': 'Language switched to English',
    'dlg_api': '🔑 API Settings', 'dlg_model': 'Model Settings', 'dlg_city': 'Default City',
    'dlg_personality': 'Custom Personality', 'dlg_tokens': 'Reply Length',
    'dlg_delete_mem': 'Delete Memory', 'dlg_clear_mem': 'Clear Memory', 'dlg_confirm': '⚠️ Confirm Dangerous Operation',
    'allow': 'Allow', 'deny': 'Deny', 'show_pet': '🏠 Show pet',
    'archive': '📦 Archive & Clear Chat', 'mem_mgr': '🖥️ Manager Window…', 'mem_add': '➕ Add Memory', 'mem_delete': '🗑 Delete Selected', 'mem_all': 'All',
    'mem_search': '🔍 Search memory…', 'mem_imp': 'Importance', 'mem_content': 'Content', 'mem_role': 'Role', 'mem_time': 'Time', 'mem_edit': 'Edit',
    'reminder_menu': '⏰ Reminders', 'rem_left': 'Left', 'rem_type': 'Type', 'rem_cancel': '🗑 Cancel Selected',
    'rem_clear': '🧹 Clear All', 'rem_none': 'No reminders', 'rem_followup': 'Follow-up', 'rem_normal': 'Reminder',
    'mem_backup': '💾 Backup Memory', 'mem_import': '📥 Import Memory',
    'l2d_preview': '🔧 Live2D Debug Window', 'mode_menu': '🎭 Display Mode', 'mode_static': '🖼️ Static Art', 'mode_live2d': '🎬 Live2D Mode',
    'l2d_model_menu': '🤖 Live2D Model', 'l2d_no_model': 'No models found',
    'main_area': '🗂 Main Area', 'main_area_hint': 'Only what the sidebar cannot hold: todo manager, long notes, usage stats. Closing it does not affect the pet.',
    'main_area_empty': 'No panels registered yet',
    'main_stats': '📈 Usage Stats',
    'main_stats_hint': 'Daily table + three trend charts. Taller than the main area — scroll to see all.',
    'main_starmap': '🌌 Memory Star Map',
    'main_starmap_hint': 'Macro shape of memories: drag to pan, wheel to zoom, click a star for details. Syncs every 3s.',
    'main_overview': 'Overview',
    'main_note': '📝 Long Note',
    'main_note_hint': 'The sidebar note is only 186px wide; write long text here. Same data as the sidebar.',
    'main_note_new': '＋ New Note',
    'main_note_empty': 'No notes yet — click “＋ New Note” to start',
    'main_note_chars': '%d / %d chars',
    'main_note_title_hint': 'Title (blank = first line of the text)',
    'main_note_del': '🗑 Delete this note',
    'main_note_del_title': 'Delete Note',
    'main_note_del_confirm': 'Delete “{name}”? This cannot be undone.',
    'main_note_unnamed': 'Empty note',
    'todo_menu': '📋 Todo Manager', 'todo_status': 'Status', 'todo_time': 'Time', 'todo_add': '➕ Add',
    'todo_done': '✅ Done', 'todo_del': '🗑 Delete', 'todo_clear_done': '🧹 Clear Done',
    'todo_placeholder': 'Enter todo, press Enter to add…', 'todo_empty': 'No todos',
}

# ============ 模型档案（模型身份配置化）============
# models.json 是模型身份的唯一来源：显示名 / 模型 ID / 接口地址 / 参数 / 价格 / 外观 / 人设。
# 原先写死在这里的 CHARACTERS 字典已整体迁入档案（见 model_registry.BUILTIN_PROFILES），
# 本处改为运行时从档案构建，结构与旧字典完全兼容（下游用法无需改动）。
MODEL_REGISTRY = ModelRegistry(MODELS_PATH, CONFIG_PATH)


def build_characters(registry=None):
    """由模型档案构建角色表（color 由档案里的 hex 转 QColor）"""
    reg = registry or MODEL_REGISTRY
    out = {}
    for ckey, conf in reg.characters().items():
        conf = dict(conf)
        try:
            conf['color'] = QColor(conf.get('color') or DEFAULT_THEME['char_default_color'])
        except Exception:
            conf['color'] = QColor(176, 196, 222)
        out[ckey] = conf
    return out


CHARACTERS = build_characters()

GREET_INTERVAL = (20 * 60 * 1000, 40 * 60 * 1000)

# 场景动作立绘
# SCENE_ACTIONS 已搬至 pet_anim（批 4），由下方 import 引入

# ============ AI 工具定义（function calling） ============


# ============ PowerShell 安全执行（v6） ============
import re as _re
import subprocess as _subprocess

# blink 图相对 idle 的平移偏移（相位相关测得）：用于对齐整图切换眨眼
# 切换时其他部位完全重合，只有眼睛变化，不闪
BLINK_OFFSETS = {
    'flash': (0, 0),
    'pro': (0, 0),
}


# ---------- API 统计（v6.18 自监控：解析 usage，无代理无断链） ----------
# 主题 token（v6.23 主题系统）已于 v6.57 迁到 pet_theme.py（唯一源，theme 插件同名键可覆盖）
# 顶部 import 已再导出 DEFAULT_THEME，既有引用（self.theme = dict(DEFAULT_THEME)）无需改动


class _DropChatEdit(QTextEdit):
    """支持文件拖放的聊天输入框（QTextEdit 默认不接受 uri-list 拖放，需子类化）"""
    def __init__(self, on_files, parent=None):
        super().__init__(parent)
        self._on_files = on_files
        self.setAcceptDrops(True)
        self.viewport().setAcceptDrops(True)  # 关键：拖放事件实际到达 viewport

    def viewportEvent(self, e):
        """viewport 级拖放：接受文件拖入，drop 后把路径插入输入框"""
        from PySide6.QtCore import QEvent as _QE
        t = e.type()
        if t in (_QE.Type.DragEnter, _QE.Type.DragMove):
            if e.mimeData().hasUrls():
                e.acceptProposedAction()
                return True
        elif t == _QE.Type.Drop:
            if e.mimeData().hasUrls():
                self._on_files(e.mimeData().urls())
                e.accept()
                return True
        return super().viewportEvent(e)


# ⭐ D1（2026-09-26）：闸门卡片“当日同因只一张”的**落盘态读写**（**模块级 ✓ 零新增实例依赖 ✓**
# —— 批 A 既有护欄的替身无需感知本改动 ✓）
def _gate_card_day_load():
    """读**落盘**的当日闸门卡状态 ✓（缺失/损坏 → 空 dict ✓ 不报错 ✗）

    形状：``{'day': 'YYYY-MM-DD', 'keys': ['balance', 'daily_cost']}`` ✓
    （**按天存多个 key** ✗ —— 单槽会被第二个 category 覆盖 ✗ → 第一个又能再出 ✗）
    """
    try:
        with open(GATE_CARD_STATE_PATH, encoding='utf-8') as _f:
            _d = json.load(_f)
        if not isinstance(_d, dict):
            return {}
        _d['keys'] = [str(x) for x in (_d.get('keys') or [])]
        return _d
    except Exception:
        return {}


def _gate_card_day_mark(key, day):
    """把“当日同因已出卡”**落盘** ✓（按天多 key ✓ 原子写 ✓ 失败不拖垮主程序 ✗）"""
    try:
        cur = _gate_card_day_load()
        keys = list(cur.get('keys') or []) if str(cur.get('day') or '') == str(day) else []
        if str(key) not in keys:
            keys.append(str(key))
        _d = os.path.dirname(GATE_CARD_STATE_PATH)
        if _d:
            os.makedirs(_d, exist_ok=True)
        _tmp = GATE_CARD_STATE_PATH + '.tmp'
        with open(_tmp, 'w', encoding='utf-8') as _f:
            json.dump({'day': str(day), 'keys': keys}, _f)
        os.replace(_tmp, GATE_CARD_STATE_PATH)
    except Exception as _exc:
        _silent_log('_gate_card_day_mark', _exc)


class PetWidget(QWidget):
    # 类级信号：AI 回复（跨线程安全）
    ai_reply_signal = Signal(str)
    ai_status_signal = Signal(str)  # AI 处理状态（思考中/正在执行xx）
    stream_signal = Signal(str)     # v6.40 流式正文 chunk
    reasoning_signal = Signal(str)  # v6.40 流式思考 chunk
    stream_done_signal = Signal()   # v6.40 流式结束
    # v3.6（2026-11-06）：agent 循环每轮开始（参数=轮号，从 1 起）。
    #   思考过程要分父子层级，就得知道「现在是第几轮」——reasoning 是一整段无结构文本，
    #   模型不给层级，只有 worker 的循环知道。这是树形折叠唯一可靠的切分点。
    round_begin_signal = Signal(int)
    #: v3.6：工具调用留给思考树（参数=工具名, 结果摘要）。与 round_begin 配套：
    #:   轮是父，工具是它的子节点 —— 这样「工具调用」在界面上有位置、可展开。
    tool_trace_signal = Signal(str, str)
    wakeup_signal = Signal(str)    # 主动消息（心跳/回访触发）
    confirm_signal = Signal(object)  # 危险操作确认请求（跨线程回调）
    weather_signal = Signal(str)   # 早安日报天气结果（跨线程安全）
    ocr_signal = Signal(str)       # OCR 识别结果（截图粘贴，跨线程安全）
    cost_bubble_signal = Signal(float)  # v6.30 API 费用气泡（跨线程）
    balance_signal = Signal(dict)       # v6.61 余额查询结果（跨线程）
    ui_call_signal = Signal(object)     # v6.58 通用"回主线程执行"通道（工作线程里 QTimer.singleShot 不触发）

    def __init__(self):
        super().__init__()
        self._init_state_and_config()
        self._init_signals_and_hotkeys()
        self._init_services_and_data()
        self._init_ui_tree()
        self._init_finish()

    def _init_state_and_config(self):
        """基础状态/定时器 + 读取配置 + 养成·回忆引擎 + 饱食度巡检"""
        self.current = 'flash'
        self.pet_size = 260
        self.dragging = False
        self.drag_offset = QPoint()
        # 2026-11-01：原来只在 mousePressEvent 里赋值。若 release 先到
        #   （press 被别的控件吃掉 / 平台差异），mouseReleaseEvent 会 AttributeError。
        self._drag_from_dock = False
        self.sleeping = False
        self.state = 'idle'          # idle / thinking / happy
        self.phase = 0
        self.base_x = None
        self.base_y = None
        self.type_timer = QTimer(self)
        self.type_timer.timeout.connect(self._type_next)
        self.type_buffer = ''
        self.type_index = 0
        # v6.60 气泡节奏与队列（拟人化：思考停顿 / 标点停顿 / 排队不覆盖 / 悬停暂停）
        self._speak_busy = False      # 当前是否正在显示一条
        self._speak_queue = []        # 排队中的下几条：(文本, immediate)
        self._speak_think_ticks = 0   # “思考”阶段的点数计数
        self._bubble_hover_paused = False
        # v6.60 批 3：关心气泡（独立外观 + 可点开接话 + 回忆日志留痕）
        self._bubble_mode = 'say'     # 'say' 普通说话 / 'care' 关心
        self._care_click_text = ''    # 当前关心文本（点一下展开到聊天）
        self._care_kind = 'care'      # care / remind / greet
        self._dock_rehide = False     # 扒边探头后待收回
        # v6.60 批 4：关心节流与场景触发状态
        self._care_last_at = 0                 # 上次关心的时刻（冷却用）
        self._care_today = None                # {'date': 'YYYY-MM-DD', 'n': 当日次数}
        self._fg_cat = ''                      # 上次采样的前台程序类别
        self._fg_break_at = 0                  # 从「专注」切到「不表态」的时刻
        self._scene_used = True                # 本次休息间隙是否已用过
        self._last_care_line = ''              # 上一条兜底措辞（避免重复）
        self.chat_type_timer = QTimer(self)  # 聊天面板打字机（AI 回复流式显示）
        self.chat_type_timer.timeout.connect(self._chat_type_tick)
        self.chat_type_buffer = ''
        self.chat_type_index = 0
        self.click_times = []
        self.thinking_timer = None
        self._emotion_restore_timer = None  # 情绪立绘恢复定时器（10 秒）
        self.bubble_hide_timer = QTimer(self)
        self.bubble_hide_timer.setSingleShot(True)
        self.bubble_hide_timer.timeout.connect(self._hide_bubble)
        self.ai_enabled = False
        self.display_mode = 'static'  # static/live2d（_load_ai_config 会覆盖）
        self.live2d_model = 'mao'
        self._load_ai_config()
        self.app_aliases = self._load_aliases()
        # v6.30 好感度与成长系统（引擎 + 回忆日志）
        # 2026-10-31：减分三档，档位从 config 读（默认 full，由引擎自己兜底）
        self.affection = AffectionEngine(
            AFFECTION_PATH, mode=getattr(self, 'affection_mode', 'full'))
        self.memories = MemoryEvents(MEMORIES_PATH)
        self._relation_dialog = None
        self._game_window = None
        self._pending_choices = None   # v6.30 情感选项
        self._choices_requested = False
        # v6.30 饱食度巡检（每 5 分钟，低饱食提示）
        # 2026-10-31（评审-237）：隐藏面板后随机演动作。
        #   237 里我承诺「先用 260 尺寸渲染 12 个动作再定池子」——已兑现：
        #   12 张动作图全是 1024×1024 正方形，260 方块内不裁切、逐个可辨，
        #   所以池子用全部 12 个（见 random_action()）。
        self._random_action_timer = QTimer(self)
        self._random_action_timer.setSingleShot(True)
        self._random_action_timer.timeout.connect(self._random_action_tick)
        self._satiety_timer = QTimer(self)
        self._satiety_timer.timeout.connect(self._check_satiety)

    def _init_signals_and_hotkeys(self):
        """跨线程信号连接 + 全局快捷键注册"""
        self._satiety_timer.start(5 * 60 * 1000)
        # 2026-10-31：随机动作定时器（首轮延后，别一启动就演）
        self._start_random_action_timer()
        # 2026-11-01：定时截图（默认关 ⇒ 这里只会把定时器停掉，不会截）
        self._sync_screenshot_timer()
        # 2026-11-01（Owner 报「拖出屏幕后关都没法关」）：
        #   托盘图标**常驻**，不再只在「最小化到托盘」时才创建。
        #   原来 `_ensure_tray()` 唯一调用点是 `hide_to_tray()` ⇒ 平时没有托盘入口，
        #   窗口一旦跑到屏幕外就彻底摸不到（窗口是 Qt.Tool，任务栏/Alt+Tab 也不显示）。
        try:
            self._ensure_tray()
        except Exception as _exc:
            _silent_log('__init__:tray_resident', _exc)
        # 周期自检：万一还是丢在屏幕外，5 秒内拉回。
        # ⚠ 离屏（测试）环境不启动 —— 见 _lost_timer_allowed 的实测理由。
        self._lost_timer = QTimer(self)
        self._lost_timer.timeout.connect(self._check_lost)
        # 先 setInterval 再按需 start —— 这样即使没启动，interval() 也是正确值
        # （start(ms) 只在启动时才设间隔，没启动时 interval() 是 0，会误导排查）
        self._lost_timer.setInterval(self.LOST_RESCUE_MS)
        if self._lost_timer_allowed():
            self._lost_timer.start()
        # 召回热键：Ctrl+Alt+H（托盘被折叠/隐藏时也能用）
        try:
            if pl.register_hotkey(3, pl.MOD_CONTROL | pl.MOD_ALT, 0x48):   # 'H'
                self._rescue_hotkey_ok = True
        except Exception as _exc:
            _silent_log('__init__:rescue_hotkey', _exc)
        self.cost_bubble_signal.connect(self._on_cost_bubble)
        self.balance_signal.connect(self._on_balance_result)   # v6.61 余额查询回主线程
        self._last_satiety_warn = 0.0
        # v6.40 真流式：信号连接
        self.stream_signal.connect(self._on_stream)
        self.reasoning_signal.connect(self._on_reasoning)
        self.stream_done_signal.connect(self._on_stream_done)
        self.round_begin_signal.connect(self._on_round_begin)
        self.tool_trace_signal.connect(self._on_tool_trace)
        self._stream_active = False
        self._stream_rendered = False
        self._stream_text = ''
        self._stream_label = None
        self._thinking_label = None
        # v3.6：思考过程树（轮次为父、工具为子；见 chat_trace / _chat_type_stream_begin）
        self._trace_tree = None
        self._trace_round = 0          # 当前轮号（0 = 还没有轮）
        self._trace_round_t0 = 0.0     # 当前轮开始时刻（算耗时）
        # v3.7：本轮注入的记忆（供「注入但未引用」回填）——
        #   ⚠ 必须在 __init__ 给默认值：只在分支里赋值会漏（本项目重复踩过 5 次）
        self._mem_usage_turn = None
        # v3.6：增量重渲染已覆盖到 _stream_text 的哪个长度（见 _maybe_incremental_render）
        #   0 = 富文本块还没接过任何内容，流式 label 负责显示全文。
        self._stream_render_len = 0
        # AI 回复信号（类级定义，connect 跨线程槽）
        self.ai_reply_signal.connect(self._display_ai_reply)
        self.ai_status_signal.connect(self._update_ai_status)
        self.wakeup_signal.connect(self._display_wakeup)
        self.confirm_signal.connect(lambda fn: fn())  # 确认回调在主线程执行
        self.ui_call_signal.connect(lambda fn: fn())  # v6.58 通用回主线程通道（跨线程安全）
        # ── v3.0 B-乙：遥控消费器（⭐ 配置项开关 `remote_control`，**默认关** ✓）──
        # ⛔ 关着时：不读通道、不建对象、不起定时器 → **与接线前行为完全一致** ✗（用例钉住 ✓）
        self.remote_consumer = None
        self.remote_timer = None
        try:
            _rc_cfg = {}
            if os.path.exists(CONFIG_PATH):
                with open(CONFIG_PATH, 'r', encoding='utf-8') as _rcf:
                    _rc_cfg = json.load(_rcf) or {}
            if bool(_rc_cfg.get('remote_control', False)):
                import rt_remote
                self.remote_consumer = rt_remote.build_consumer_from_config(
                    _rc_cfg, base_dir=BASE_DIR, emit=self._remote_emit)
                if self.remote_consumer is not None:
                    self.remote_timer = QTimer(self)
                    self.remote_timer.timeout.connect(self._remote_poll_tick)
                    self.remote_timer.start(int(self.remote_consumer.interval_ms))
        except Exception as _rc_exc:              # ⭐ 不静默 ✗ 也不拖垮主程序 ✓
            _silent_log('remote_wiring', _rc_exc)
        # 全局快捷键 Ctrl+Alt+P 呼出 / Ctrl+Alt+S 截图 OCR
        self._hotkey_installed = False
        # 2026-11-01：召回热键（Ctrl+Alt+H）是否注册成功 —— 注册失败要能看出来
        self._rescue_hotkey_ok = False
        try:
            app = QApplication.instance()
            if app is not None:
                self._hotkey_filter = pl.hotkey_filter({
                    1: self._on_global_hotkey,
                    2: self._on_screenshot_hotkey,
                    3: self._on_rescue_hotkey,
                })
                app.installNativeEventFilter(self._hotkey_filter)
                if pl.register_hotkey(1, pl.MOD_CONTROL | pl.MOD_ALT, 0x50):  # MOD_CONTROL|MOD_ALT, 'P'
                    self._hotkey_installed = True
                # 2026-11-01：热键改成按配置注册（默认 ctrl+alt+d）。
                #   ⚠ 旧代码写死 `0x44`，而 docstring 写的是 Ctrl+Alt+S —— 文档与实现不符。
                #   现在由 _parse_hotkey 统一解析，注册失败能在设置里看出来。
                try:
                    self._apply_screenshot_hotkey(notify=False)
                except Exception as _exc:
                    _silent_log('__init__:shot_hotkey', _exc)   # v6.54
        except Exception:
            self._hotkey_installed = False
        # v1-B：注入失败卡片**唯一出口**（user_facing 的 silent 失败 → 四段卡片）✓
        self._fail_card_gen = None
        self._fail_card_kind = ''
        try:
            _set_fail_card_hook(self._on_user_facing_failure)
        except Exception as _exc:
            _silent_log('__init__:fail_card_hook', _exc)

    def _sync_screenshot_timer(self):
        """按配置启动/停止定时截图（默认关 ⇒ 什么都不做）

        单独抽出来是为了可测：直接写在 __init__ 里的话，测试只能靠「有没有
        QTimer 在跑」间接判断，而且会跟真实 config 耦合。
        """
        try:
            if getattr(self, 'screenshot_timer', False):
                return self._start_screenshot_timer()
            return self._stop_screenshot_timer()
        except Exception as _exc:
            _silent_log('_sync_screenshot_timer', _exc)
            return False

    def _init_services_and_data(self):
        """对话记忆/用量统计/MCP/插件/主题 + 记忆·待办·提醒加载 + 贴边与主动说话"""
        # 对话记忆 + 定时提醒 + 贴边
        self.chat_history_msgs = []
        self.display_msgs = []
        self.api_stats = ApiStats(os.path.join(BASE_DIR, 'api_stats.json'), config_path=CONFIG_PATH,
                                  registry=MODEL_REGISTRY)  # v6.18 API 自监控（价格表改读模型档案）
        self._files_cache = FilesCache(os.path.join(BASE_DIR, 'files_cache.json'))  # v6.62 Files API
        self._last_turn_reasoning = None   # v6.62 上一轮思考内容（带 tools 时回传）
        # v6.66：离线语音输入（WinRT，单句识别；点 🎤 开始，识别结果只填输入框不自动发）
        self.asr = AsrEngine(BASE_DIR, lang=str(getattr(self, 'asr_lang', 'zh-CN') or 'zh-CN'))
        # v6.77：可插拔后端（auto / winh / whisper / http）+ 各后端需要的配置
        _asr_cfg = {
            'backend_name': str(getattr(self, 'asr_backend', 'auto') or 'auto'),
            'whisper_exe': str(getattr(self, 'asr_whisper_exe', '') or ''),
            'whisper_model': str(getattr(self, 'asr_whisper_model', '') or ''),
            'asr_http_url': str(getattr(self, 'asr_http_url', '') or ''),
            'asr_http_key': str(getattr(self, 'asr_http_key', '') or ''),
            'record_seconds': int(getattr(self, 'asr_record_seconds', 6) or 6),
            'winh_hotkey': str(getattr(self, 'asr_winh_hotkey', 'win+h') or 'win+h'),
        }
        for _k, _v in _asr_cfg.items():
            try:
                setattr(self.asr, _k, _v)
            except Exception:
                pass
        self._listening = False
        # v6.63：语音朗读（P0）—— 默认关闭；离线合成（WinRT→SAPI 兜底）+ winsound 播放可打断
        self.voice = VoiceIO(BASE_DIR, enabled=bool(getattr(self, 'voice_enabled', False)),
                             engine=str(getattr(self, 'voice_engine', 'auto') or 'auto'),
                             voice=str(getattr(self, 'voice_name', '') or ''),
                             night_quiet=bool(getattr(self, 'voice_night_quiet', True)),
                             # 2026-10-30（Owner 要求可配多时段）：原先夜里只能 23:00–8:00，写死在常量里
                             quiet_ranges=getattr(self, 'voice_quiet_ranges', None),
                             local_url=str(getattr(self, 'voice_local_url', '') or ''),
                             local_ref=str(getattr(self, 'voice_local_ref', '') or ''),
                             local_prompt=str(getattr(self, 'voice_local_prompt', '') or ''),
                             max_chars=int(getattr(self, 'voice_max_chars', 1200) or 1200),
                             rate=str(getattr(self, 'voice_rate', '') or ''),
                             # 2026-10-25：这条原先漏了 ⇒ 首次构造后 fallback_voice 恒为 ''，
                             #   要等下次热加载才生效（'改完配置立刻重启'就等于没生效）
                             fallback_voice=str(getattr(self, 'voice_fallback', '') or ''))
        # v6.76：「朗读内容」策略（summary 要点优先 / full 全文 / manual 只念选中的）
        self._voice_summary = ''
        # 2026-10-26（评审-125）：上一轮「原 N 字 → 实际念 M 字」的实况，下一轮对话回灌给模型
        self._spoken_report = ''
        self.voice_content_mode = str(getattr(self, 'voice_content_mode', 'summary') or 'summary')
        # v6.62：峰谷计价要认法定节假日（表内置，可从公共静态 JSON 年度更新，不花搜索额度）
        ApiStats.HOLIDAYS_CACHE = os.path.join(BASE_DIR, 'holidays_cache.json')
        self._maybe_update_holidays()
        self._api_stats_win = None
        # v6.61：余额查询（低余额提醒阈值可在设置里手改；自动刷新间隔默认 10 分钟）
        self.balance_low_threshold = self.BALANCE_LOW_DEFAULT
        self.balance_auto_minutes = 10
        self._balance_busy = False
        self._balance_alerted = ''
        self.mcp = McpBridge(CONFIG_PATH)  # v6.20 MCP 桥接：后台连接配置的 MCP server
        self.mcp.connect_all()
        self.plugin_mgr = PluginManager(os.path.join(BASE_DIR, 'plugins'))  # v6.21 插件管理器
        self.current_theme = 'default'  # v6.23 主题系统：default / theme 插件名
        self.theme = dict(DEFAULT_THEME)
        self._pending_attachments = []  # 统一附件暂存（除 Ctrl+Alt+D 全局截图外，文件/图片先暂存）      # 聊天面板显示历史（含系统提示/提醒/唤醒，供回显与导出）
        self.personality = '温柔'
        self.memory_facts = []      # 长期事实记忆
        self.memory_summaries = []  # 会话摘要
        # 加权写盘节流（2026-11-04）：命中即加权会让「记忆变化才写盘」变成「每轮都写盘」。
        # 攒够 _BUMP_FLUSH_N 次或过 _BUMP_FLUSH_SEC 秒才落，退出时强制 flush。
        self._bump_pending = 0
        # 初始化为**启动时刻**，不是 0.0：
        # 0.0 会让「距上次已过 300 秒」恒真 ⇒ 第一次 bump 立刻落盘，节流形同虚设。
        # （这个错误是测试 test_flush_is_throttled_by_count 抓出来的）
        self._bump_last_save = time.time()
        self._load_memory()
        self.todos = []             # 待办清单
        self._load_todos()
        # 2026-11-01：`_cur_task_text` 原先只在 _run_task / _next_task 里赋值。
        #   而 `_refresh_task_sidebar()` 无条件读它，外层又是 `except Exception: pass`
        #   ⇒ 第一次跑任务前调用刷新会 AttributeError 并被**静默吞掉**（侧栏不更新、无痕迹）。
        #   产品注释里对「结构性默认值只写在某个分支里」已经记过一次教训，这里是同型问题。
        self._cur_task_text = None
        self._task_queue = []       # v6.79 缺陷 76：FCFS 任务队列
                                    # （原先在 __init__ 链路里**从未初始化** ✗ → _enqueue_task 抛 AttributeError、
                                    #   _next_task / _refresh_task_sidebar 全部静默失败 → 队列功能整体失效 ✗）
        self._load_chat_memory()
        self._display_offset = 0   # 显示历史已加载起点（显示更多用）
        self.reminders = []
        self._load_reminders()      # 加载持久化提醒（含关机期间错过的补发）
        self.reminder_timer = QTimer(self)
        self.reminder_timer.timeout.connect(self._check_reminders)
        self.reminder_timer.start(1000)
        self._edge_side = None
        self._edge_popped = False
        # 主动说话（v6.17）：随机间隔 8-20 分钟冒泡一句
        self.active_chat_enabled = False
        try:
            with open(CONFIG_PATH, 'r', encoding='utf-8') as _f:
                self.active_chat_enabled = bool(json.load(_f).get('active_chat', False))
        except Exception:
            self.active_chat_enabled = False
        self._active_chat_next = time.time() + random.uniform(480, 1200)
        self.active_chat_timer = QTimer(self)
        self.active_chat_timer.timeout.connect(self._check_active_chat)
        self.active_chat_timer.start(30000)  # 每 30 秒检查一次
        # v6.61：扒边探头开关（默认「关」：扒边时只冒气泡，不把整个人弹出来）
        self.dock_probe = False
        try:
            with open(CONFIG_PATH, 'r', encoding='utf-8') as _f:
                self.dock_probe = bool(json.load(_f).get('dock_probe', False))
        except Exception:
            self.dock_probe = False
        # v6.61：探头看门狗（探头后若一直没说出话 → 强制收回扒边，防卡在弹出态）
        self._probe_timer = QTimer(self)
        self._probe_timer.setSingleShot(True)
        self._probe_timer.timeout.connect(self._probe_watchdog)
        self._popup_y = 0
        self._popup_x = 0
        self._chat_hidden_for_dock = False

    def _init_ui_tree(self):
        """窗口标志 + 布局 + 气泡 + 立绘 + 聊天面板 + 任务侧栏 + 菜单"""
        self._edge_mode = 'peek'   # 'peek'=扒边模式(默认) / 'hidden'=完全消失模式

        pl.apply_pet_window(self)   # v6.72 批次2：窗口标志收口到平台抽象层（等值搬迁）
        self.setFixedSize(440, 560)
        # 窗口透明由 DPI awareness + WA_TranslucentBackground 保证（不再需要手工清边框）

        self.layout = QVBoxLayout(self)
        self.layout.setContentsMargins(0, 0, 0, 0)
        self.layout.setSpacing(0)

        self.bubble = QLabel(self)
        self.bubble.setWordWrap(True)
        self.bubble.setAlignment(Qt.AlignCenter)
        # v6.58 主题化：初值也走主题（与切主题时同一条规则）
        pb.apply_say_bubble_theme(self.bubble, self.theme)
        self.bubble.setMaximumWidth(400)
        self.bubble.setMaximumHeight(220)
        # 气泡不参与布局排版（悬浮定位，避免挤压控制栏导致上下跳动）
        self.bubble.setParent(self)
        self.bubble.hide()
        # v6.60：悬停暂停——鼠标移上去就不再自动隐藏（也不再打字），
        # 否则短气泡一闪而过，主动关心说了等于没说
        self.bubble.enterEvent = lambda e: self._bubble_hover(True)
        self.bubble.leaveEvent = lambda e: self._bubble_hover(False)
        # v6.60 批 3：点关心气泡 → 展开到聊天（普通气泡点击无副作用）
        self.bubble.mousePressEvent = self._bubble_clicked
        self._init_status_bar()   # v6.60 批 2：底部系统状态条

        self.pet_label = QLabel(self)
        self.pet_label.setAlignment(Qt.AlignCenter)
        self.pet_label.setFixedSize(self.pet_size, self.pet_size)
        # 显示模式容器：静态立绘 / Live2D 可切换
        from PySide6.QtWidgets import QStackedWidget
        self.pet_stack = QStackedWidget(self)
        self.pet_stack.addWidget(self.pet_label)
        self.layout.addWidget(self.pet_stack, 0, Qt.AlignHCenter)
        # 2026-10-31（Owner：「拖一个文件然后他假装把它吃掉了」）：
        #   立绘区接受拖放 —— 必须在这里（label 已创建）调用。
        #   QLabel 自身不处理 dropEvent，所以是挂 eventFilter 而不是重写 dropEvent。
        self._hook_pet_area_drops()

        # 聊天窗口（替代原功能按钮栏）
        self.chat_panel = QFrame(self)
        self.chat_panel.setStyleSheet(self._panel_qss())  # v6.23 主题变量化样式
        chat_layout = QVBoxLayout(self.chat_panel)
        chat_layout.setContentsMargins(8, 4, 8, 8)
        chat_layout.setSpacing(6)

        # 聊天历史（只读）
        self.chat_more_btn = QLabel('📜 显示更多历史', self.chat_panel)
        self._set_themed_qss(self.chat_more_btn,
                             lambda: f"color:{self._tk('accent')}; font-size:11px; padding:2px; cursor:pointer;")
        self.chat_more_btn.setAlignment(Qt.AlignCenter)
        self.chat_more_btn.setCursor(Qt.PointingHandCursor)
        self.chat_more_btn.mousePressEvent = lambda e: self._load_more_history()
        self.chat_more_btn.hide()
        chat_layout.addWidget(self.chat_more_btn)
        self.chat_history_scroll = QScrollArea(self.chat_panel)
        self.chat_history_scroll.setWidgetResizable(True)
        self.chat_history_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.chat_history_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.chat_history_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.chat_history_container = QWidget()
        self.chat_history_layout = QVBoxLayout(self.chat_history_container)
        self.chat_history_layout.setContentsMargins(2, 2, 4, 2)
        self.chat_history_layout.setSpacing(8)
        self.chat_history_layout.addStretch(1)  # 底部弹簧：消息从顶部排、滚动贴底
        self.chat_history_scroll.setWidget(self.chat_history_container)
        self._status_widget = None  # 当前状态行（⏳/思考中）
        # 2026-10-27：滚动跟随状态（见 _chat_scroll_bottom 的说明）
        self._chat_follow = True        # 用户是否贴着底部（贴底才自动跟随）
        self._chat_auto_scroll = False  # 正在程序滚动（用于排除自身触发的 valueChanged）
        self.chat_history_scroll.verticalScrollBar().valueChanged.connect(self._on_chat_scrolled)
        # 2026-10-27：内容变高后把视图补到新底部（修「新消息落地距底 50px」）
        self.chat_history_scroll.verticalScrollBar().rangeChanged.connect(
            self._on_chat_range_changed)

        # ===== v6.65 右侧信息栏：多页签（任务/状态/花费/待办/便签/系统）+ 可增删改 + 可折叠 =====
        # 原先只放任务队列，空着也占 1/3 宽 —— 改成“一栏多用”，并把页签做成可自定义
        self._side_cfg = self._read_side_cfg()
        self.side_panel = SidePanel(
            self.chat_panel,
            tabs=self._side_cfg.get('tabs'),
            collapsed=self._side_cfg.get('collapsed', False),
            save_cb=self._save_side_panel,
            data_cb=self._side_panel_data,
            theme_qss=lambda: (
                'QFrame{background:%s;border-radius:8px;}'
                'QLabel{color:%s;font-size:10.5px;}'
                'QListWidget{background:%s;color:%s;border:none;font-size:11px;}'
                'QPlainTextEdit{background:%s;color:%s;border:none;font-size:11px;}'
                'QTabBar::tab{background:%s;color:%s;padding:3px 7px;border-radius:5px;'
                'margin-right:2px;font-size:10px;}'
                'QTabBar::tab:selected{background:%s;}'
                % (self._solid(self._tk('ui_popup_bg')), self._tk('ui_text_dim'),
                   self._solid(self._tk('ui_popup_list_bg')), self._tk('ui_text'),
                   self._solid(self._tk('ui_popup_list_bg')), self._tk('ui_text'),
                   self._solid(self._tk('ui_popup_btn_bg')), self._tk('ui_text_soft'),
                   self._tk('ui_accent'))))
        # 兼容旧接线（宿主别处仍用这几个名字）
        self.chat_task_sidebar = self.side_panel
        self.task_collapse_btn = self.side_panel.collapse_btn
        self.task_list = self.side_panel._tasks_list
        self.side_panel.collapse_btn.clicked.connect(self._toggle_task_sidebar)
        self.side_panel._task_hooks['dblclick'] = self._cancel_queued_task
        self.side_panel._task_hooks['reorder'] = self._on_task_reorder
        # 2026-11-01：排队项右键「引导到当前任务」（照 AutoClaw 的运行中追加消息）
        self.side_panel._task_hooks['guide'] = self._guide_queued_task
        self.side_panel._note_save = lambda: self._save_side_panel(
            self.side_panel.dump_tabs(), self.side_panel.collapsed)
        self._side_start_ts = time.time()
        # v6.66 fix：删掉旧版遗留的常驻任务把手（chat 与侧栏之间那个 22×40 的 📋 方块）——
        # 它与侧栏自带的 ◀/▶ 按钮功能重叠，使用者反馈“折叠后多出个像任务栏的按钮”，只保留 ▶。
        chat_body = QHBoxLayout()
        chat_body.setSpacing(6)
        chat_body.addWidget(self.chat_history_scroll, 1)
        chat_body.addWidget(self.chat_task_sidebar, 0)
        chat_layout.addLayout(chat_body, 1)

        # 2026-10-27：「↓ N 条新消息」提示条
        #   用户正在往上翻历史时，新消息**不打断**他，只在这里提示条数；点一下跳到底。
        #   （Owner 报：翻历史时每次都一有更新就被重置到最底部。）
        self.chat_new_btn = QLabel('', self.chat_panel)
        self._set_themed_qss(self.chat_new_btn,
                             lambda: f"color:{self._tk('accent')}; font-size:11px;"
                                     f" padding:2px; cursor:pointer;")
        self.chat_new_btn.setAlignment(Qt.AlignCenter)
        self.chat_new_btn.setCursor(Qt.PointingHandCursor)
        self.chat_new_btn.setToolTip('跳到最新（你正在看历史，新消息没有打断你）')
        self.chat_new_btn.mousePressEvent = lambda e: self._jump_to_latest()
        self.chat_new_btn.hide()
        chat_layout.addWidget(self.chat_new_btn)
        self._pending_new_msgs = 0   # 未读新消息条数（仅用于提示条文案）

        # 3.0 主区入口：2026-10-25 B 方案 —— 从「独占一整行」挪进输入行。
        #   原先这里是一整行 22px、行内只有一个靠右按钮，白占聊天面板约 9% 高度
        #   （Owner：「单独占一行太浪费了」）。按钮改到 input_row，见 _make_main_area_button。

        # 输入框（多行自适应：内容多自动增高，超上限内部滚动）
        self.chat_input = _DropChatEdit(self._insert_dropped_paths, self.chat_panel)
        self.setAcceptDrops(True)  # 主窗口级拖放兜底（文件路径插入输入框）
        self.chat_input.setPlaceholderText(self._t('chat_placeholder'))
        self.chat_input.setAcceptRichText(False)  # 粘贴/拖入自动转纯文本，避免富文本格式污染背景
        self.chat_input.setFixedHeight(34)
        self.chat_input.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.chat_input.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.chat_input.setLineWrapMode(QTextEdit.LineWrapMode.WidgetWidth)
        self.chat_input.document().contentsChanged.connect(self._auto_resize_input)
        self.chat_input.installEventFilter(self)
        self.chat_attach_btn = QPushButton('📎', self.chat_panel)
        self.chat_attach_btn.setFixedSize(30, 34)
        self.chat_attach_btn.setToolTip(self._t('attach_tip') if hasattr(self, '_t') else '附加文件')
        self.chat_attach_btn.setCursor(Qt.PointingHandCursor)
        self.chat_attach_btn.clicked.connect(self._pick_attach_files)
        # 附件暂存栏（输入框上方，卡片形式）
        self.attach_bar = QWidget(self.chat_panel)
        self.attach_bar_layout = QHBoxLayout(self.attach_bar)
        self.attach_bar_layout.setContentsMargins(0, 2, 0, 2)
        self.attach_bar_layout.setSpacing(6)
        self.attach_bar_layout.addStretch(1)
        self.attach_bar.hide()
        chat_layout.addWidget(self.attach_bar)

        input_row = QHBoxLayout()
        input_row.setSpacing(4)
        input_row.addWidget(self.chat_input, 1)
        # v6.66：语音输入按钮（点一下开始听 → 离线识别 → 填进输入框，不自动发送）
        self.mic_btn = QPushButton('🎤', self.chat_panel)
        self.mic_btn.setFixedSize(30, 30)
        self.mic_btn.setCursor(Qt.PointingHandCursor)
        self.mic_btn.setToolTip('语音输入（离线识别；再点一次取消）')
        self._set_themed_qss(self.mic_btn, lambda: (
            'QPushButton{background:%s;color:%s;border:none;border-radius:6px;font-size:13px;}'
            'QPushButton:hover{background:%s;}'
            % (self._tk('ui_popup_btn_bg'), self._tk('ui_text_soft'), self._tk('ui_popup_btn_hover'))))
        self.mic_btn.clicked.connect(self._toggle_listen)
        input_row.addWidget(self.mic_btn)
        input_row.addWidget(self.chat_attach_btn)
        # 主区入口：与输入框/🎤/📎 同一行，不再单独占一行
        input_row.addWidget(self._make_main_area_button(self.chat_panel))
        chat_layout.addLayout(input_row)

        self.layout.addWidget(self.chat_panel, 0, Qt.AlignHCenter)
        self.chat_panel.setFixedWidth(420)
        self.chat_panel.setFixedHeight(240)
        self._chat_dragging = False
        self._chat_drag_mode = None   # None / 'h'（左/右边）/ 'v_bottom'（下边）/ 'corner_bl'/'corner_br'（下两角）
        self._chat_drag_side = None   # 'left' / 'right'（水平拖拽方向）
        self._chat_drag_start_y = 0
        self._chat_drag_start_h = 0
        self._chat_drag_start_x = 0
        self._chat_drag_start_w = 0
        # 边缘/下角拖拽（把手已全部移除 v6.19c：顶部 v6.19b 移除，底部 v6.19c 移除，改用边缘+下角）
        self.chat_panel.setMouseTracking(True)
        self.chat_panel.mousePressEvent = self._chat_panel_press
        self.chat_panel.mouseMoveEvent = self._chat_panel_move
        self.chat_panel.mouseReleaseEvent = self._chat_panel_release


    _env_logged = False        # 类属性：每进程只打一次（理由见下方 docstring）

    @classmethod
    def _log_startup_env(cls):
        """启动时打一行环境信息（2026-10-28，外部评审 评审-127 §5 建议）

        ⚠ **每进程只打一次**（`_env_logged` 类属性）：
        这条若按「每个实例打一次」，跑一轮全量会往真 `logs/pet.log` 漏 6~7 条
        （conftest 的 function 级日志隔离不完整，构造期日志仍有泄漏；
        2026-10-28 基线 5 轮实测漏了 31 条）。
        语义上「启动环境」本就是**进程级**信息，不是实例级 ⇒ 用类属性而非实例属性。

        为什么要有：2026-10-26「所有声线固定为一个」的根因是 **edge_tts 版本不一致**
        （pythoncore 里 7.2.8 vs AutoClaw toolchain 7.3.1，后者在 sys.path 里优先）。
        当时排查绕了很久，而最关键的三个数（python 版本 / edge_tts 版本 / PYTHONUSERBASE）
        **一个都没进日志**。

        ⚠ 为什么必须在启动时打、不能等语音被用：`config.json` 里 `voice_enabled=False`
        时语音路径根本不走，但**版本问题依然存在**（哪天打开语音就复发）。
        启动日志是唯一在「语音关着」时仍有诊断价值的东西。

        ⚠ 用 log.debug 兜底而不是 pass：静默护栏要求任何异常都要留下痕迹。
        """
        if cls._env_logged:
            return
        cls._env_logged = True
        try:
            import importlib.metadata as _md
            _ett = _md.version('edge_tts')
            _ett_note = ''
        except Exception as _exc:      # 读不到版本不是致命：写清原因再继续
            _ett = '未知'
            _ett_note = '（%s）' % type(_exc).__name__
            log.debug('读 edge_tts 版本失败：%s', _exc)

        try:
            log.info('环境：python=%s | edge_tts=%s%s | PYTHONUSERBASE=%s | sys.path[前3]=%s',
                     '%d.%d.%d' % sys.version_info[:3], _ett, _ett_note,
                     os.environ.get('PYTHONUSERBASE') or '（未设）',
                     ' | '.join(sys.path[:3]))
        except Exception as _exc:
            log.debug('启动环境日志失败：%s', _exc)

    def _init_finish(self):
        """动画/问候/眨眼/打盹日报/历史回显/显示模式应用"""
        self._log_startup_env()
        # 动画定时器 ~30fps
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.animate)
        self.timer.start(33)

        self.greet_timer = QTimer(self)
        # v3.1c（评审-107 §1）：原来这个定时器是**重复**的 ⇒ randint 只抽一次、
        #   之后按固定间隔重复（Owner 说的「固定刷」）。改 singleShot + 每次重排。
        self.greet_timer.setSingleShot(True)
        self.greet_timer.timeout.connect(self._on_greet)
        QTimer.singleShot(90000, self._schedule_greet)

        # v3.1：余额盯梢定时器（**独立于**「自己调用后才懒查」那条路 → 别处花钱也能发现）
        self.balance_watch_timer = QTimer(self)
        self.balance_watch_timer.timeout.connect(self._balance_watch_tick)
        QTimer.singleShot(self.BALANCE_WATCH_START_MS, self._balance_watch_arm)

        self.load_character('flash')
        self._restore_position()

        # 眨眼调度
        self.blink_timer = QTimer(self)
        self.blink_timer.timeout.connect(self._do_blink)
        self.blink_timer.start(random.randint(8000, 15000))
        self._blinking = False

        # 输入感知（打盹/久坐/光标跟随）+ 早安日报
        self._start_idle_system()
        self._start_morning_report()
        # v6.58：恢复上次主题（必须早于历史回显，回显出的气泡才会用上主题色）
        self._restore_saved_theme()
        self._echo_display_history()  # 面板已就绪，回显上次会话历史
        self.weather_signal.connect(self._on_weather_result)
        self.ocr_signal.connect(self._on_ocr_result)
        # 应用显示模式（config 为 live2d 时直接启用）
        self._apply_display_mode()


    # ---------- 窗口 ----------
    #: ⚠ 2026-11-01：`MIN_VISIBLE` 已删除。它一度用于「至少留 N 像素可见」的钳制，
    #:   但那套钳制与贴边吸附范围重叠（底部吸附被挡死 2px），Owner 要求只钳顶部。
    #:   留着一个没人用的常量 = 让人以为「可见性还在被它保护」，是死配置。
    #: 离屏判定改由 `_visible_area()`（真实面积占比）+ 救援/自检负责。
    #: 离屏超过这么久就强制拉回（毫秒）
    LOST_RESCUE_MS = 5000

    @staticmethod
    def _nearest_screen(x, y, w=0, h=0):
        """取「离这个窗口矩形最近」的屏幕；没有任何屏时回主屏（2026-11-01）

        ⚠ 不能用 `QApplication.screenAt(左上角)` 单点判断：窗口被拖到屏幕上方外时
          左上角落在所有屏之外，`screenAt` 返回 None —— 实测 y=-600 时就是 None。
          那样就会误判成「没有屏幕可用」，钳制逻辑直接失效。
        """
        try:
            cx, cy = int(x) + int(w) // 2, int(y) + int(h) // 2
            best = None
            for s in QApplication.screens():
                g = s.availableGeometry()
                dx = cx - max(g.left(), min(cx, g.right()))
                dy = cy - max(g.top(), min(cy, g.bottom()))
                d = dx * dx + dy * dy
                if best is None or d < best[0]:
                    best = (d, g)
            if best is not None:
                return best[1]
        except Exception as _exc:
            _silent_log('_nearest_screen', _exc)
        sc = QApplication.primaryScreen()
        return sc.availableGeometry() if sc else None

    def _clamp_visible(self, x, y):
        """**只钳顶部** —— 左/右/底一律不动（2026-11-01 Owner 指示）

        Owner 原话：「解决一下与贴边吸附范围重叠的问题，左右和下边不用搞这个，
                     只要上面就行」

        ⛔ 为什么左右和底部必须放开（实测证据，不是口味）：
           屏幕 800×800、窗口 440×560、pet_size=260 时——
             底吸附需要  y ≥ 521
             而我原先「留一半窗口」的钳制上界是 y ≤ 519
           ⇒ **差 2px，底部吸附永远触发不了**。
           左右虽然理论可达，但钳制把可拖范围收窄了，同样压着吸附区。
           这三条边是贴边吸附的地盘，钳制与它重叠 = 相互打架。

        ✅ 顶部保留（直接抵住，不留余量）：顶部贴边早已按 Owner 要求移除，
           所以「窗口跑到屏幕上方之外」没有任何合法用途，只会让用户失联
           —— 那正是 312 修掉的那个 bug。

        ⚠ 放开左右/底之后仍不会失联：松开救援（可见率<35% 即拉回）与周期自检
           会接住，且两者都跳过贴边状态，不打扰吸附。
        """
        try:
            g = self._nearest_screen(x, y, self.width(), self.height())
            if g is None:
                return int(x), int(y)
            return int(x), max(g.top(), int(y))
        except Exception as _exc:
            _silent_log('_clamp_visible', _exc)
            return int(x), int(y)

    def _visible_area(self):
        """窗口当前在各屏上的可见面积占比（0.0~1.0）"""
        try:
            geo = self.frameGeometry()
            w, h = max(1, geo.width()), max(1, geo.height())
            if w * h <= 0:
                return 0.0
            covered = 0
            for s in QApplication.screens():
                r = s.availableGeometry().intersected(geo)
                if r.isValid():
                    covered += max(0, r.width()) * max(0, r.height())
            return min(1.0, covered / float(w * h))
        except Exception as _exc:
            _silent_log('_visible_area', _exc)
            return 1.0          # 算不出来时按"可见"处理，避免误拉

    def _rescue_if_lost(self, reason=''):
        """窗口若已不可见（跑出屏幕 / 拔掉副屏）→ 拉回主屏中央附近

        返回 True 表示做了救援。贴边状态不救：贴边时窗口本来就在边缘外一点，
        那是设计行为，误拉会把扒边弄坏。
        """
        try:
            if getattr(self, '_edge_side', None) is not None:
                return False
            vis = self._visible_area()
            if vis >= 0.35:
                return False
            g = QApplication.primaryScreen().availableGeometry()
            nx = g.left() + (g.width() - self.width()) // 2
            ny = g.top() + (g.height() - self.height()) // 2
            nx, ny = self._clamp_visible(nx, ny)
            self.move(nx, ny)
            try:
                self.base_x, self.base_y = nx, ny
            except Exception as _exc:
                _silent_log('_rescue_if_lost:base', _exc)
            _silent_log('_rescue_if_lost', RuntimeError(
                '窗口不可见（可见 %.0f%%）已拉回 %s｜原因=%s' % (vis * 100, (nx, ny), reason)))
            return True
        except Exception as _exc:
            _silent_log('_rescue_if_lost', _exc)
            return False

    def _restore_position(self):
        try:
            if os.path.exists(CONFIG_PATH):
                with open(CONFIG_PATH, 'r', encoding='utf-8') as f:
                    cfg = json.load(f)
                x, y = cfg.get('x'), cfg.get('y')
                if x is not None and y is not None:
                    # v6.51 多显示器修正：原先只拿 primaryScreen 判界、且把 x<0 一律当越界，
                    # 副屏在主屏左侧时（x 恒为负）每次启动都被强行拉回主屏。
                    #
                    # ⛔ 2026-11-01 修（评审-164 §3.3）：这里原来用 `QApplication.screenAt(左上角)`
                    #   判「落在哪块屏」，而 `_clamp_visible` 已改用 `_nearest_screen`。
                    #   两处判据并存 = 「写两份必然只修一份」（我自己给敏感名单加 ast 护栏
                    #   要防的正是这个形状，却在自己刚写的钳制里留了同一份）。
                    #   实测 `screenAt(300,-600)` 返回 None ⇒ 老版本存下的离屏坐标走到这里，
                    #   `scr is None` 会跳出 if、落到下面的右下角 fallback，**位置会丢**。
                    #   现统一走 `_nearest_screen`：屏外坐标也能取到最近那块屏。
                    avail = self._nearest_screen(int(x), int(y), self.width(), self.height())
                    if avail is not None:
                        x = max(avail.left() - 4, min(int(x), avail.right() - self.width() + 8))
                        y = max(avail.top() - 4, min(int(y), avail.bottom() - self.height() + 8))
                        # 顶部仍按 313/314 的口径：不许跑到屏幕上方之外
                        y = max(avail.top(), y)
                        self.move(x, y)
                        self.base_x, self.base_y = x, y
                        return
        except Exception as _exc:
            _silent_log('_restore_position:653', _exc)   # v6.54
        screen = QApplication.primaryScreen()
        if screen:
            avail = screen.availableGeometry()   # v6.51：改用工作区，避免压到任务栏
            self.move(avail.right() - self.width() - 40, avail.bottom() - self.height() - 60)
            self.base_x, self.base_y = self.x(), self.y()

    @staticmethod
    def _atomic_write_json(path, data, pretty=True):
        """原子写 JSON（委托 pet_storage.atomic_write_json，P1 模块化）"""
        _atomic_write_json_impl(path, data, pretty)

    def _save_position(self):
        """保存位置，同时保留已有配置（api key 等不被覆盖）"""
        try:
            cfg = {}
            if os.path.exists(CONFIG_PATH):
                with open(CONFIG_PATH, 'r', encoding='utf-8') as f:
                    try:
                        cfg = json.load(f)
                    except Exception:
                        cfg = {}
            # ⛔ 2026-11-01：离屏坐标**绝不写进 config.json**。
            #   否则下次启动虽然 _restore_position 会把 None 情况拉回，
            #   但「窗口在屏幕外」的位置本身是脏数据，不该被持久化。
            _sx, _sy = self.x(), self.y()
            if getattr(self, '_edge_side', None) is None:
                _sx, _sy = self._clamp_visible(_sx, _sy)
            cfg['x'] = int(_sx)
            cfg['y'] = int(_sy)
            self._atomic_write_json(CONFIG_PATH, cfg)
        except Exception as _exc:
            _silent_log('_save_position:679', _exc, user_facing=True)   # v1-B：位置存不下→“又跑到别处了”

    def _schedule_greet(self):
        self.greet_timer.start(random.randint(*GREET_INTERVAL))

    def _on_greet(self):
        """定时问候：说一句后**重新抽间隔**再排下一次（v3.1c）

        旧行为：greet_timer 是重复定时器，`randint` 只在上电时抽一次
        ⇒ 之后每次都是同一个间隔，看着像「掐着点固定刷」。
        `finally` 保证即使 say_random 抛异常也会重排，不会永久静默。
        """
        try:
            self.say_random()
        finally:
            self._schedule_greet()

    # ---------- AI 对话 ----------
    def _t(self, key):
        """取当前语言的 UI 文本"""
        d = UI_EN if getattr(self, 'language', 'zh') == 'en' else UI_ZH
        return d.get(key, UI_ZH.get(key, key))

    def _load_ai_config(self):
        """读取 AI 配置：模型身份（模型 ID/显示名/参数）取自 models.json 档案，其余取自 config.json"""
        global CHARACTERS

        # ══ 结构性默认值区（2026-11-02 从下面的 259 行大 try 里移出）══════════════
        # ⚠ 起因（评审-167 §6.3，我实测核实）：这段原本写在 `try:` 的**内部**。
        #   判据 tests/test_structural_defaults.py 指出：5 个默认值的赋值点
        #   （tray / _guide_inbox / drag_to_bin / screenshot_timer / balance_watch）
        #   全部落在 try 里 ⇒ try 内任何一句先抛（某个类常量被改名、threading 被误删），
        #   这些属性就永远不存在，而 except 用 _silent_log 吞掉一切
        #   ⇒ 35 红那种 bug 会原样复发，且同样不报警。
        #   今天不出事，只因这几行恰好都是纯赋值、排在 os.path.exists(CONFIG_PATH) 之前
        #   —— 那是"碰巧安全"，不是"结构安全"。
        # ⇒ 纪律：结构性默认值一律放在 try 之外，无条件执行。
        # 结构性默认值：不依赖配置文件内容，没有 config.json 时也必须存在。
        # ⛔ 2026-10-25：原先这两行写在下面的 if 里 ⇒ 首次运行（还没有 config.json）时
        #    属性根本不存在，`_restore_saved_theme()` 读 self._saved_theme 直接 AttributeError。
        #    同一个性质的问题这一轮共照出三处（asr 段缩进、voice_fallback 构造参数、这里）。
        self._saved_theme = 'default'
        # 2026-10-31（评审-237）：随机动作开关的**结构性默认值**。
        # ⛔ 必须放在这里而不是下面的 cfg 分支 —— 没有 config.json 时
        #   （首次运行 / 测试隔离）cfg 分支不进，属性不存在 ⇒ getattr 兜底成 False，
        #   等于默认关掉了 Owner 要的功能。这个坑本函数注释里已记过一次。
        # 2026-10-31 起改成三档时机（always/hidden/off），见 RANDOM_ACTION_MODES。
        self.random_action_when = self.RANDOM_ACTION_DEFAULT
        # 2026-11-01（Owner 需求第 3 条）：拖文件是否真的送回收站。
        # ⛔ 结构性默认值必须放这里 —— 只写在 cfg 分支里的话，
        #   没有 config.json 时属意不存在（这个坑 2026-10-31 已经踩过一次）。
        self.drag_to_bin = False
        # 2026-11-01（Owner 需求：照 AutoClaw 的「引导」）：运行中追加消息的模式。
        #   queue = 排队，等这一轮结束后再处理（默认，与 AutoClaw 一致）
        #   guide = 引导，立即并入当前任务，**不打断模型**
        # ⛔ 结构性默认值必须放这里（只写在 cfg 分支里的话，没有 config.json
        #   时属性不存在 → getattr 兜底成错的档；这个坑 2026-10-31 踩过一次）
        self.follow_up_mode = self.FOLLOW_UP_DEFAULT
        # 已提交但还没注入的引导。主线程写、AI worker 线程取 → 用锁。
        self._guide_inbox = []
        self._guide_lock = threading.Lock()
        # Ctrl+Enter 的「本次临时改用另一种模式」标记，消费一次即清
        self._followup_alt = False
        # 2026-11-01（Owner 需求二：读屏截图 → 气泡反馈）
        # ⛔ 定时截图**默认关**：截图是敏感能力，必须由主人显式打开。
        # 2026-11-12：记忆注入的 LLM 重排开关，**默认关**。
        #   依据（两边各自实测）：19 条库上开与关在 78 条查询上逐项相同
        #   （holdout 11/12、tuning 7/8、误注入 8/58，只有 avg 0.50 vs 0.49 的差），
        #   而代价是每次查询多一次 LLM 调用、其中 49% 返回空、71% 的调用只有
        #   1 条候选（1 条时挑与不挑必然相同）。
        #   ⛔ 不删代码：库长大后才有实测收益（300 条以上），留开关便于回头看。
        self.rerank_memory = False
        # 2026-11-13：截图识别后端。'local' = Windows 自带（免费、不出机器）；
        #   'deepseek' = 官方识别（更准，但图片会上传、按页计费）。
        # ⛔ 必须在 __init__ 有默认值 —— 只在 _set_ocr_backend 里赋值的话，
        #   没动过设置的用户拿到的是 getattr 兜底值，属于「结构性默认值只写在分支里」那个坑。
        self.ocr_backend = 'local'
        # 2026-11-13：联网搜索的四个可调参数（设置 →「联网与识别」）。
        # ⛔ 同一条纪律：结构性默认值写在 try 之外，没有 config.json 时也必须存在。
        #   （我第一版把它们只写在读取分支里，真机一跑 AttributeError —— 项目踩过 5 次的坑）
        self.search_count = 5
        self.search_min_rerank = 1.5
        self.search_need_content = False
        self.search_gap_ms = 50
        self.read_url_max_chars = 6000
        self.screenshot_timer = False
        self.screenshot_interval = 60          # 秒，下限 30
        self.screenshot_region = 'full'        # full | pet（只截桌宠附近）
        self.screenshot_hotkey = 'ctrl+alt+d'
        self.screenshot_feedback = 'bubble'    # bubble（Owner 要的）| chat（老行为）
        self._shot_timer_obj = None
        # 2026-11-01：托盘对象的**结构性默认值**。
        # ⛔ 必须在这里初始化 —— `_ensure_tray()` 加了闸（离屏不建托盘）后会
        #   提前 return None，那时 `self.tray` 属性根本不存在，而
        #   `hide_to_tray()` 里写的是 `if self.tray:` ⇒ AttributeError。
        #   实测量级：一处根因 35 个测试红（都走 closeEvent → hide_to_tray）。
        #   这是「结构性默认值只写在分支里」这个坑的第五次（前四次：
        #   random_action_when / drag_to_bin / _cur_task_text / follow_up_mode）。
        self.tray = None
        self._shot_last_sig = None
        self._shot_busy = False
        self._theme_widgets = []

        # 2026-11-02：v3.1 余额盯梢开关的**结构性默认值**（默认开，与 cfg.get 的默认一致）。
        # ⛔ 原先只写在下面的 cfg 分支里 ⇒ 没有 config.json 时属性不存在，
        #   而 `toggle_balance_watch` 里是 `if self.balance_watch:` ⇒ AttributeError。
        #   这是「结构性默认值只写分支」的第 6 次（前五次见 评审-317/tray 那条注释）。
        self.balance_watch = True
        # 2026-11-02：三个**懒路径**默认值（只在 Live2D / 打字动画里赋值）。
        #   判据 test_structural_defaults 的读点：
        #     `_look`            → if self._look:            （_create_l2d_embedded / _open_live2d_preview）
        #     `model`            → if self.model:            （同上）
        #     `chat_type_blocks` → if self.chat_type_blocks:  （_chat_type_start）
        #   ⇒ Live2D 没起来时这些属性压根不存在，而读点全在 `if self.X:` 里。
        self._look = None
        self.model = None
        self.chat_type_blocks = None
        try:
            if os.path.exists(CONFIG_PATH):
                with open(CONFIG_PATH, 'r', encoding='utf-8') as f:
                    cfg = json.load(f)
                self._cfg = cfg            # 供 _api_key_for_field 按字段名取 key
                key = cfg.get('deepseek_api_key', '')
                if key:
                    self.ai_key = key
                    self.ai_enabled = True
                self.search_api_key = cfg.get('search_api_key', '')  # 旧 Tavily 搜索 key：2026-10-19 起搜索改用 DeepSeek 官方接口，本项仅作兼容保留
                self.pet_city = cfg.get('city', '重庆')
                self.personality = cfg.get('personality', '温柔')
                self.reply_style = cfg.get('reply_style', 'normal')  # short/normal/detailed
                self.language = cfg.get('language', 'zh')  # zh/en
                self.display_mode = cfg.get('display_mode', 'static')  # static/live2d
                self.live2d_model = cfg.get('live2d_model', 'mao')  # Live2D 模型目录名
                # v6.53：进阶工具模式（默认关 → 只放开 core 工具，省 token）
                # v6.58：core 已补回“外观/自改/插件/文件”9 个（用户能直接要求的能力）
                self.advanced_tools = bool(cfg.get('advanced_tools', False))
                # v6.59：前台程序感知（默认关闭；开启后仅向唤醒判断附带「当前前台程序」信号）
                self.foreground_aware = bool(cfg.get('foreground_aware', False))
                # v6.61：扒边探头（默认关 → 扒边时只冒气泡；开 → 关心时整个人弹出来说，说完缩回）
                self.dock_probe = bool(cfg.get('dock_probe', False))
                # v6.61：余额（低余额阈值可手改；自动刷新间隔分钟）
                try:
                    self.balance_low_threshold = max(0.0, float(
                        cfg.get('balance_low_threshold', self.BALANCE_LOW_DEFAULT) or 0))
                except Exception:
                    self.balance_low_threshold = self.BALANCE_LOW_DEFAULT
                try:
                    self.balance_auto_minutes = max(1, int(cfg.get('balance_auto_minutes', 10) or 10))
                except Exception:
                    self.balance_auto_minutes = 10
                # v3.1：余额盯梢（别的程序用同一账户花钱 → 冒一个关心气泡）
                #   开关与间隔可在 config.json 改，也可右键菜单「📈 API 用量 → 别处花费提醒」切换
                self.balance_watch = bool(cfg.get('balance_watch', True))
                # v3.6（Owner 2026-10-24 需求 5）：AI 可调用气泡
                #   默认开；关掉则工具直接回「已关闭」，不弹气泡（回退到随机台词行为）
                # 2026-10-31 好感度减分档位：off 只增不减 / gentle 只收情绪 / full 全开
                # ⛔ 这一项**故意不在 CONFIG_WHITELIST 里** —— 那个白名单是给 AI 改配置用的，
                #   模型若能改自己的减分档位，等于让它自己决定要不要被扣分。
                #   只由主人在设置界面改。
                self.affection_mode = str(cfg.get('affection_mode') or 'full').strip().lower()
                # 2026-10-31（评审-237 Owner 需求）：面板隐藏时随机演动作，默认开
                # 时机档：always / hidden / off（写错的值回落默认）
                self.random_action_when = self._normalize_random_action_mode(
                    cfg.get('random_action_when'))
                # 2026-11-01（Owner 需求第 3 条）：拖文件给桌宠 → **真的**送进回收站。
                # ⛔ 默认关。破坏性功能，开启后每次仍要二次确认。
                # 设置入口：记忆与数据 →「拖文件的处理方式」（有 UI，不是死配置）。
                self.drag_to_bin = bool(cfg.get('drag_to_bin', False))
                # 2026-11-01：运行中追加消息的模式（queue / guide）。
                # ⛔ 故意不进 CONFIG_WHITELIST —— 同 affection_mode 的理由：
                #   模型能改自己的交互模式，等于自己决定要不要被打断。
                #   只由主人在设置界面改（设置 → 记忆与数据）。
                self.follow_up_mode = self._normalize_follow_up_mode(
                    cfg.get('follow_up_mode'))
                # 2026-11-01：读屏截图（定时/快捷键 → 气泡反馈）
                # 2026-11-12：重排开关（默认关，见 __init__ 处的依据说明）
                self.rerank_memory = bool(cfg.get('rerank_memory', False))
                # 2026-11-13：联网搜索参数 + OCR 后端
                self.ocr_backend = str(cfg.get('ocr_backend', 'local') or 'local').strip().lower()
                if self.ocr_backend not in ('local', 'deepseek'):
                    self.ocr_backend = 'local'
                try:
                    self.search_count = max(1, min(50, int(cfg.get('search_count', 5) or 5)))
                except (TypeError, ValueError):
                    self.search_count = 5
                try:
                    self.search_min_rerank = max(0.0, min(3.0, float(cfg.get('search_min_rerank', 1.5))))
                except (TypeError, ValueError):
                    self.search_min_rerank = 1.5
                self.search_need_content = bool(cfg.get('search_need_content', False))
                try:
                    self.search_gap_ms = max(0, min(2000, int(cfg.get('search_gap_ms', 50) or 0)))
                except (TypeError, ValueError):
                    self.search_gap_ms = 50
                try:
                    self.read_url_max_chars = max(500, min(60000, int(cfg.get('read_url_max_chars', 6000) or 6000)))
                except (TypeError, ValueError):
                    self.read_url_max_chars = 6000
                self.screenshot_timer = bool(cfg.get('screenshot_timer', False))
                try:
                    self.screenshot_interval = max(30, min(3600, int(
                        cfg.get('screenshot_interval', 60) or 60)))
                except Exception as _exc:
                    _silent_log('_load_ai_config:shot_interval', _exc)
                    self.screenshot_interval = 60
                _rg = str(cfg.get('screenshot_region') or 'full').strip().lower()
                self.screenshot_region = _rg if _rg in ('full', 'pet') else 'full'
                self.screenshot_hotkey = str(
                    cfg.get('screenshot_hotkey') or 'ctrl+alt+d').strip().lower()
                _fb = str(cfg.get('screenshot_feedback') or 'bubble').strip().lower()
                self.screenshot_feedback = _fb if _fb in ('bubble', 'chat') else 'bubble'
                self.ai_bubble = bool(cfg.get('ai_bubble', True))
                try:
                    self.ai_bubble_max_chars = max(8, min(120, int(
                        cfg.get('ai_bubble_max_chars', 40) or 40)))
                except Exception as _exc:
                    _silent_log('_load_ai_config:ai_bubble_max_chars', _exc)
                    self.ai_bubble_max_chars = 40
                try:
                    self.balance_watch_minutes = max(1, min(60, int(
                        cfg.get('balance_watch_minutes', 5) or 5)))
                except Exception as _exc:
                    _silent_log('_load_ai_config:balance_watch_minutes', _exc)
                    self.balance_watch_minutes = 5
                # v6.58：记住 config 里保存的主题名（启动时在 UI 就绪后恢复；此前只写不读 → 重启被重置）
                self._saved_theme = str(cfg.get('theme') or 'default')
                self._theme_widgets = []   # 受主题着色的控件登记表（切主题时统一刷新）
                # 模型档案是模型身份的唯一来源：角色表每次从档案重建
                # （改 models.json 即可改显示名/台词，无需动代码）
                CHARACTERS = build_characters()
                if CHARACTERS and getattr(self, 'current', 'flash') not in CHARACTERS:
                    self.current = MODEL_REGISTRY.first_key()
                prof = self._current_profile()
                p_flash, p_pro = MODEL_REGISTRY.get('flash'), MODEL_REGISTRY.get('pro')
                if p_flash is not None:
                    self.model_flash = p_flash.model_id
                if p_pro is not None:
                    self.model_pro = p_pro.model_id
                self.ai_model = self._current_model()
                # 输出上限/思考开关/温度统一由档案提供
                # （原先只看 config.json、菜单里没有入口，且上限三处互相矛盾）
                if prof is not None:
                    self.max_tokens = prof.max_tokens
                    self.reasoning_enabled = prof.reasoning
                    self.reasoning_effort = prof.effort      # v6.62 思考强度
                    self.temperature = prof.temperature
                    self.vision_enabled = prof.supports_vision   # v6.62 图片是否可直送模型
                else:
                    self.max_tokens = clamp_tokens(cfg.get('max_tokens', 1000))
                    self.reasoning_enabled = cfg.get('reasoning', True)
                    self.reasoning_effort = clamp_effort(cfg.get('effort', DEFAULT_EFFORT))
                    self.temperature = float(cfg.get('temperature', 1.0))
                    self.vision_enabled = bool(cfg.get('use_vision', True))
                # v6.62：三项跨模型的 API 行为开关（全局 config.json）
                self.pass_reasoning_history = bool(cfg.get('pass_reasoning_history', True))
                self.strict_tools = bool(cfg.get('strict_tools', False))
                self.vision_files_api = bool(cfg.get('vision_files_api', False))
                self.holidays_auto_update = bool(cfg.get('holidays_auto_update', True))
                # v6.63：语音朗读开关与声线（默认在线神经声线，离线作兜底）
                self.voice_enabled = bool(cfg.get('voice_enabled', False))
                self.voice_engine = str(cfg.get('voice_engine', 'auto') or 'auto')
                self.voice_name = str(cfg.get('voice_name', '') or '')
                self.voice_night_quiet = bool(cfg.get('voice_night_quiet', True))
                # 2026-10-30：静音时段改成可配多时段（默认仍是 23:00–08:00）。
                # ⚠ 手改 config.json 写坏了不许静默：坏值回落默认 + 留痕，
                #   否则用户会以为「我设了新时段，怎么还是老时间」。
                try:
                    from voice_io import parse_quiet_ranges as _pqr, DEFAULT_QUIET_RANGES as _DQR
                    _raw_qr = cfg.get('voice_quiet_ranges')
                    _qr = _pqr(_raw_qr)
                    if _raw_qr and not _qr:
                        _silent_log('_load_ai_config:voice_quiet_ranges',
                    ValueError('配置里的时段一条都解析不出'))
                    self.voice_quiet_ranges = _qr or list(_DQR)
                except Exception as _exc:
                    _silent_log('voice_quiet_ranges', _exc)
                    self.voice_quiet_ranges = None
                # ===== 语音输入（asr_*）：与 voice_* 同体例 =====
                # ⛔ 2026-10-25 修：此前这一整组**从来没被加载过**（只加载 voice_*）。
                #   而构造参数用的是 getattr(self, 'asr_backend', 'auto') ⇒ 属性不存在时
                #   永远拿到 'auto'。后果：设置里把后端切到 winh/whisper/http，当次生效、
                #   也写进了 config.json，**重启后又变回 auto** ——
                #   使用者感受就是「一会儿行一会儿不行」，这也是"时灵时不灵"的直接成因之一。
                self.asr_backend = str(cfg.get('asr_backend', 'auto') or 'auto')
                self.asr_lang = str(cfg.get('asr_lang', 'zh-CN') or 'zh-CN')
                self.asr_whisper_exe = str(cfg.get('asr_whisper_exe', '') or '')
                self.asr_whisper_model = str(cfg.get('asr_whisper_model', '') or '')
                self.asr_http_url = str(cfg.get('asr_http_url', '') or '')
                self.asr_http_key = str(cfg.get('asr_http_key', '') or '')
                self.asr_winh_hotkey = str(cfg.get('asr_winh_hotkey', 'win+h') or 'win+h')
                try:
                    self.asr_record_seconds = max(1, min(30, int(
                        cfg.get('asr_record_seconds', 6) or 6)))
                except (TypeError, ValueError) as _exc:
                    _silent_log('_load_ai_config:asr_record_seconds', _exc)
                    self.asr_record_seconds = 6
                # 热加载时把配置同步到已存在的引擎（构造时也走这里，asr 可能还没建）
                if getattr(self, 'asr', None) is not None:
                    try:
                        self.asr.backend_name = self.asr_backend
                        self.asr.lang = self.asr_lang
                        self.asr.whisper_exe = self.asr_whisper_exe
                        self.asr.whisper_model = self.asr_whisper_model
                        self.asr.asr_http_url = self.asr_http_url
                        self.asr.asr_http_key = self.asr_http_key
                        self.asr.winh_hotkey = self.asr_winh_hotkey
                        self.asr.record_seconds = self.asr_record_seconds
                        self.asr._avail = None          # 语言可能变了 → 能力缓存作废
                    except Exception as _exc:
                        _silent_log('_load_ai_config:asr-apply', _exc, user_facing=True)
                # v6.64：本地自建 TTS 服务（自训练/克隆模型）
                self.voice_local_url = str(cfg.get('voice_local_url', '') or '')
                self.voice_local_ref = str(cfg.get('voice_local_ref', '') or '')
                self.voice_local_prompt = str(cfg.get('voice_local_prompt', '') or '')
                # 离线兜底声线（2026-10-25）：在线不可用降级时用谁。
                # 空 = 系统默认（此时会明确告诉你实际用了哪个声线）。
                self.voice_fallback = str(cfg.get('voice_fallback', '') or '')
                # v6.76 语速（2026-10-25 补）：原先只在 _set_voice_rate 里赋值，
                #   构造 VoiceIO 时用 getattr 兜底 ⇒ 重启后语速回到默认。
                #   与 asr_backend 同一个形态（配置有键、_load_ai_config 不读）。
                self.voice_rate = str(cfg.get('voice_rate', '') or '')
                # 朗读字数上限（2026-10-26 补）：原先全文件只有 L686 一处
                #   getattr(self, 'voice_max_chars', 1200)，而 self.voice_max_chars
                #   **从未被赋值** ⇒ 改配置等于没改；voice_io 的截断日志还明写
                #   「可在 config.json 改 voice_max_chars」，而那个键当时根本不存在。
                #   ⇒ 用户照提示去改，改完发现没生效，比不给提示更糟。
                try:
                    self.voice_max_chars = max(200, min(6000, int(
                        cfg.get('voice_max_chars', _VOICE_MAX_CHARS_DEFAULT)
                        or _VOICE_MAX_CHARS_DEFAULT)))
                except Exception as _exc:
                    self.voice_max_chars = _VOICE_MAX_CHARS_DEFAULT
                    _silent_log('_load_ai_config:voice_max_chars', _exc)
                # 朗读内容策略（同一形态，2026-10-26 一并修）：
                #   _set_voice_content_mode 会写进 config，但这里从来没读回
                #   ⇒ 用户选「全文」，重启后静默退回「要点优先」，选了个寂寞。
                #   这条直接卡住「念长文」：不修它，用户把模式改成 full 也白改。
                _vcm = str(cfg.get('voice_content_mode', 'summary') or 'summary').strip().lower()
                self.voice_content_mode = _vcm if _vcm in ('summary', 'full', 'manual') else 'summary'
                try:
                    if getattr(self, 'voice', None) is not None:
                        self.voice.set_config(enabled=self.voice_enabled, engine=self.voice_engine,
                                              voice=self.voice_name, night_quiet=self.voice_night_quiet,
                                              quiet_ranges=getattr(self, 'voice_quiet_ranges', None),
                                              local_url=self.voice_local_url,
                                              local_ref=self.voice_local_ref,
                                              local_prompt=self.voice_local_prompt,
                                              fallback_voice=getattr(self, 'voice_fallback', ''),
                                      rate=str(getattr(self, 'voice_rate', '') or ''),
                                      max_chars=int(getattr(self, 'voice_max_chars', 1200) or 1200))
                except Exception as _exc:
                    _silent_log('_load_ai_config:voice', _exc, user_facing=True)   # v1-B：配置读坏→用户要重设
        except Exception as _exc:
            _silent_log('_load_ai_config:734', _exc, user_facing=True)   # v1-B：配置读坏→用户要重设

    def _current_profile(self):
        """当前角色对应的模型档案（档案缺失时回退第一份 / None）"""
        prof = MODEL_REGISTRY.get(getattr(self, 'current', 'flash'))
        if prof is None and len(MODEL_REGISTRY):
            prof = MODEL_REGISTRY.profiles()[0]
        return prof

    def _current_endpoint(self):
        """当前角色使用的接口地址（由档案提供，不再每个模块各写一份）"""
        prof = self._current_profile()
        return prof.endpoint if prof is not None else DEFAULT_ENDPOINT

    def _api_key_for_field(self, field):
        """按字段名从 config.json 取 key。

        档案里的 api_key_field 决定这一份档案用哪把 key，因此同一台机器可以
        让不同档案分别指向不同的服务商 / 中转（各配各的 key）；
        该字段没配时回退到主 key deepseek_api_key。"""
        field = (str(field or '') or 'deepseek_api_key').strip()
        if field == 'deepseek_api_key':
            return getattr(self, 'ai_key', '') or ''
        cfg = getattr(self, '_cfg', None) or {}
        return str(cfg.get(field) or '').strip() or (getattr(self, 'ai_key', '') or '')

    def _current_api_key(self):
        """当前角色该用哪把 key：由档案的 api_key_field 决定"""
        prof = self._current_profile()
        return self._api_key_for_field(
            prof.api_key_field if prof is not None else 'deepseek_api_key')

    def _current_model(self):
        """按当前角色返回实际请求的模型 ID（取自档案；档案不可用时才回退旧字段）"""
        prof = MODEL_REGISTRY.get(getattr(self, 'current', 'flash'))
        if prof is not None and prof.model_id:
            return prof.model_id
        if self.current == 'pro':
            return getattr(self, 'model_pro', 'deepseek-v4-pro')
        return getattr(self, 'model_flash', 'deepseek-flash')

    # ---------- v1-B：失败卡片**唯一出口**（护栏：源码里只此处能渲染 to_card ✓）----------
    UPSTREAM_LAYERS = ('上游超时', '上游故障', '上游限流')   # L3-1：这些层才附「上游公告」✓
    # user_facing 标签 → 归因类别（层名字面与 13 类表逐字对齐 ✓）
    FAIL_CARD_TAG_KINDS = (
        ('_smart_open', '工具失败'),
        ('_vision_content:files_api', '工具失败'),
        ('_load_chat_memory', '本地异常'),
        ('_save_chat_memory', '本地异常'),
        ('_load_ai_config', '本地异常'),
        ('_record_api_usage', '本地异常'),
        ('_save_position', '本地异常'),
    )

    def _classify_fail_tag(self, where):
        """标签 → 归因类别（未命中按“本地异常”兜底 ✓）"""
        w = str(where or '')
        for pre, kind in self.FAIL_CARD_TAG_KINDS:
            if w.startswith(pre):
                return kind
        return '本地异常'

    def _card_gen(self):
        """当前任务代次（用于“同一轮只出一张卡”✓）"""
        return getattr(self, '_cur_gen', None)

    def _task_is_stale(self):
        """本轮是否已被 /stop 顶替（= 弃权 ✓）"""
        return getattr(self, '_ai_generation', 0) != getattr(self, '_cur_gen', -1)

    # ---------- L4-2：最近错误入口（**复用 L4-1 数据层** ✓ 不新造第二套 ✗）----------
    RECENT_ERRORS_LIMIT = 20

    def recent_errors_text(self, limit=None):
        """最近错误文本（★ **空态有文案** ✓ 不出现空白 ✗；只读审计 ✓ 不写不删）"""
        lim = int(limit or self.RECENT_ERRORS_LIMIT)
        rows = []
        try:
            import governance as _gov
            import pet_diagnosis as _diag
            rows = _diag.recent_errors(_gov.recent_failure_records(days=2, limit=400), limit=lim)
        except Exception as _exc:
            _silent_log('recent_errors_text', _exc)
        if not rows:
            return ('最近没有失败记录 ✓\n\n'
                    '这里会显示最近的失败类型、所在层（与 13 类归因一致）与一句话摘要；\n'
                    '出现失败时再来看即可。')
        out = ['最近失败 %d 条（新 → 旧）：' % len(rows), '']
        for i, r in enumerate(rows, 1):
            out.append('%2d. %s ｜ %s ｜ %s' % (i, str(r.get('time', '')).replace('T', ' '),
                                               r.get('layer', ''), r.get('summary', '')))
            out.append('      （类型 %s ｜ 对象 %s ｜ 动作 %s）'
                       % (r.get('kind', ''), r.get('actor', ''), r.get('action', '')))
        out += ['', '提示：点「📋 复制摘要」把这页内容复制出来反馈 ✓']
        return '\n'.join(out)

    def show_recent_errors(self):
        """L4-2 入口：最近错误窗口（含**一键复制摘要** ✓）"""
        text = self.recent_errors_text()
        try:
            from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QTextEdit, QPushButton)
            from PySide6.QtGui import QGuiApplication
            dlg = QDialog(self)
            dlg.setWindowTitle('最近错误')
            dlg.resize(760, 480)
            lay = QVBoxLayout(dlg)
            te = QTextEdit()
            te.setReadOnly(True)
            te.setPlainText(text)
            lay.addWidget(te)
            row = QHBoxLayout()
            btn = QPushButton('📋 复制摘要')

            def _copy():
                try:
                    QGuiApplication.clipboard().setText(text)
                    btn.setText('已复制 ✓')
                except Exception as _exc:
                    _silent_log('show_recent_errors:copy', _exc)
            btn.clicked.connect(_copy)
            row.addWidget(btn)
            close = QPushButton('关闭')
            close.clicked.connect(dlg.accept)
            row.addWidget(close)
            lay.addLayout(row)
            dlg.exec()
        except Exception as _exc:
            _silent_log('show_recent_errors', _exc)
            try:
                self._notify(text[:200])          # 兜底：窗口开不了也要有反馈 ✓
            except Exception as _e2:
                _silent_log('show_recent_errors:fallback', _e2)

    def _upstream_notice(self):
        """L3-1：取上游公告（仅上游类失败用；带 5 分钟缓存 ✓）。

        任何失败都返回 '' ✓（护栏②：绝不影响出卡与主流程 ✗）
        """
        try:
            now = time.time()
            c = getattr(self, '_upstream_notice_cache', None)
            if c and now - float(c.get('t', 0)) < 300:
                return str(c.get('text', ''))
            import pet_net
            r = pet_net.probe_status(self._upstream_status_url())
            text = str(r.get('text', '')) if r.get('state') == 'notice' else ''
            self._upstream_notice_cache = {'t': now, 'text': text}
            return text
        except Exception as _exc:
            _silent_log('_upstream_notice', _exc)
            return ''

    def _upstream_status_url(self):
        """上游状态/公告地址（config 可配 ✓ 未配置则空 → probe_status 返回 unknown ✓ 不显示行）"""
        try:
            cfg = getattr(self, 'config', None)
            if isinstance(cfg, dict):
                v = str(cfg.get('upstream_status_url') or '').strip()
                if v:
                    return v
        except Exception:
            pass
        try:
            import json as _json
            with open(CONFIG_PATH, encoding='utf-8') as f:
                return str((_json.load(f) or {}).get('upstream_status_url') or '').strip()
        except Exception:
            return ''

    def _notify_failure_card(self, diag, *, gen=None, source=''):
        """⭐ 失败卡片**唯一出口**。

        去重口径（外部评审 v1-B 定案 ③）：**同一任务代次只出一张卡**；同代次内**闸门卡优先** ✓。
        返回：``'emitted'``（真出了卡）/ ``'deduped'``（同代次已出过）/ ``'error'``（出口自身出错）
        """
        try:
            import pet_diagnosis as _diag
            if diag is None:
                return 'error'
            g = self._card_gen() if gen is None else gen
            kind = getattr(diag, 'layer', '') or ''
            if g is not None and getattr(self, '_fail_card_gen', None) == g:
                prev = getattr(self, '_fail_card_kind', '')
                if not (kind == '本地闸门' and prev != '本地闸门'):
                    return 'deduped'          # 同代次：只出一张卡 ✓（闸门例外 ✓）
            self._fail_card_gen, self._fail_card_kind = g, kind
            # ⭐ D11-2（2026-10-11 修）：**第二道门 = 当天同因只一张** ✓
            #   与上面的同代次门**并存** ✓（两道粒度不同：同代次 / 同一天）⛔ 非替代 ✗
            #   ⭐ 上提到本出口 ⇒ 结构上不会再漏第三处 ✓
            #      （原判只在 _notify_cost_blocked 内部 ⇒ _post_stream(:3331) 那条路**绕过**了它 ✗
            #       ⇒ 实测 logs/gate_card_state.json 从未生成 ✓ ⇒ 用户看到反复弹 ✗）
            #   ⛔ 只对 GATE_CARD_KINDS 生效 ✗ —— 别的卡照旧即时出 ✓
            if kind in GATE_CARD_KINDS:
                _gk = _gate_card_key_for(diag, kind)
                _today = time.strftime('%Y-%m-%d')
                _gc = getattr(self, '_gate_card_day', None)
                _disk = _gate_card_day_load()
                _dk = ([str(x) for x in (_disk.get('keys') or [])]
                       if str(_disk.get('day') or '') == _today else [])
                if ((_gc and _gc.get('key') == _gk and _gc.get('day') == _today)
                        or (_gk in _dk)):
                    return 'deduped'
                self._gate_card_day = {'key': _gk, 'day': _today}
                _gate_card_day_mark(_gk, _today)   # ⭐ 先落盘 ✓ 防多实例抢 ✗
            # L3-1：仅上游类失败附「上游公告」行 ✓（取不到就不出这行 ✓ 护栏③）
            # 护栏②：公告获取**自身不脆** —— 任何问题均降级为无公告，绝不影响出卡 ✗
            try:
                notice = self._upstream_notice() if kind in self.UPSTREAM_LAYERS else ''
            except Exception as _exc:
                _silent_log('_notify_failure_card:notice', _exc)
                notice = ''
            self.ai_reply_signal.emit(_diag.to_card(diag, notice=notice))
            return 'emitted'
        except Exception as _exc:
            _silent_log('_notify_failure_card', _exc)
            return 'error'

    # ── ⭐ 闸门卡：同因原地替换（方案 B，Owner 2026-10-23 定）──────────
    #   ⭐ 现状（改前）：每被拦一次就 append 一条卡到 display_msgs 并落盘
    #     → 60 条历史里 43 条是同一张卡 ⇒ 真对话被顶掉（Owner 10-23 报的就是这个）
    #   ⭐ 现在：同一 key 只占一条（重复被拦 → 改写那一条，不新增）
    #   ⛔ 只对「本地闸门 / 额度」生效 ✗ —— 上游故障/工具失败等卡行为不变 ✓
    _GATE_CARD_MARKS = ('出在哪：本地闸门', '出在哪：额度')

    def _gate_card_key_of(self, text):
        """判断一条回复是不是闸门卡；是就返回归类 key（否则 ''）

        ⭐ 从**文本自身**推 key，不依赖实例属性 ✓
          —— `ai_reply_signal` 是跨线程信号，寄存在 self 上的临时标记会有竞态 ✗
        ⭐ 归类口径与 `_cost_gate_key` 一致（daily_cost / balance）⇒ 与日内去重同一套语义 ✓
        """
        s = str(text or '')
        if not s.strip():
            return ''
        if not any(m in s for m in self._GATE_CARD_MARKS):
            return ''
        return self._cost_gate_key(s)

    def _find_last_gate_bubble(self, key):
        """在消息流里往回找最后一个标了该 key 的气泡（找不到 → None ✓ 不报错 ✗）"""
        lay = getattr(self, 'chat_history_layout', None)
        if lay is None:
            return None
        for i in range(lay.count() - 1, -1, -1):
            w = lay.itemAt(i).widget()
            if w is not None and getattr(w, '_gate_key', '') == key:
                return w
        return None

    def _show_gate_card(self, key, text):
        """闸门卡出口：同 key 就写回上一条，否则追加。返回 'replaced' / 'appended'

        ⛔ 不动 `ai_reply_signal` 接口与既有单点出口契约 ✓（既有测试不受影响）
        """
        import datetime as _dt
        ts = _dt.datetime.now().strftime('%m-%d %H:%M')
        msgs = getattr(self, 'display_msgs', None)
        if msgs is None:
            return 'skipped'
        last = msgs[-1] if msgs else None
        same = bool(last) and isinstance(last, dict) and last.get('gate_key') == key

        if same:
            # ① 同因：改写那一条（数据 + 界面），不新增 ✓
            last['text'] = str(text)
            last['ts'] = ts
            b = self._find_last_gate_bubble(key)
            if b is not None:
                self._replace_bubble_text(b, '%s  %s' % (ts, str(text)))
            try:
                self._save_chat_memory()
            except Exception as _exc:
                _silent_log('_show_gate_card:save', _exc)
            try:
                self._chat_scroll_bottom()
            except Exception as _exc:
                _silent_log('_show_gate_card:scroll', _exc)
            return 'replaced'

        # ② 首次（或换了原因）：正常追加，并打 gate_key 标记 ✓
        msgs.append({'who': '桌宠', 'text': str(text), 'ts': ts, 'gate_key': key})
        if len(msgs) > 300:
            del msgs[:-300]
        bubble = content = None
        try:
            bubble, content = self._new_bubble('桌宠', ts, is_user=False, text=str(text))
            bubble._gate_key = key
            bubble._content_layout = content
            safe = (str(text).replace('&', '&amp;').replace('<', '&lt;')
                    .replace('>', '&gt;').replace('\n', '<br>'))
            content.addWidget(self._bubble_text_label(safe, is_user=False))
        except Exception as _exc:
            _silent_log('_show_gate_card:render', _exc)
        try:
            self._save_chat_memory()
        except Exception as _exc:
            _silent_log('_show_gate_card:save2', _exc)
        try:
            self._chat_scroll_bottom()
        except Exception as _exc:
            _silent_log('_show_gate_card:scroll2', _exc)
        return 'appended'

    def _replace_bubble_text(self, bubble, text):
        """把已存在的卡气泡改写成新文本（清内容重建一个标签）"""
        content = getattr(bubble, '_content_layout', None)
        if content is None:
            return
        try:
            while content.count():
                item = content.takeAt(0)
                w = item.widget()
                if w is not None:
                    w.deleteLater()
            safe = (str(text).replace('&', '&amp;').replace('<', '&lt;')
                    .replace('>', '&gt;').replace('\n', '<br>'))
            content.addWidget(self._bubble_text_label(safe, is_user=False))
        except Exception as _exc:
            _silent_log('_replace_bubble_text', _exc)

    def _on_user_facing_failure(self, where, exc):
        """hook 入口（`_silent_log(user_facing=True)` → 这里）：归因 → 审计 → 单点出卡 ✓

        ⚠ 2026-11-16 治碎片化（此前这条路**只出卡不进审计**）：
          后果是用户看到一张卡，去「🧯 最近错误」里却找不到它 ——
          因为「最近错误」读的是审计 jsonl，而本函数当时一条都没写。
          ⇒ 现在**先落审计、再出卡**。

          顺序不能反：出卡可能被两道去重门丢掉（deduped），
          但「这件事发生过」是事实记录，不该被去重影响。
        """
        try:
            import pet_diagnosis as _diag
            if self._classify_fail_tag(where) == '工具失败':
                d = _diag.tool_diag(str(where), exc)
            else:
                d = _diag.local_diag(exc, context=str(where))
            # ① 先落审计（actor 用 ui.failure 与 ai.calls 区分，便于筛选）
            try:
                _audit_failure(exc, actor='ui.failure', action='用户可见失败',
                               context=str(where), count=True)
            except Exception as _ae:
                _silent_log('_on_user_facing_failure:audit', _ae)
            # ② 再出卡（可能被去重，不影响 ① 已记的事实）
            return self._notify_failure_card(d, source=str(where))
        except Exception as _exc:
            _silent_log('_on_user_facing_failure', _exc)
            return 'error'

    COST_BLOCKED_NOTIFY_COOLDOWN = 3600   # 同原因的拦截**状态条**提示，对话栏 60 分钟内只写一次

    def _cost_gate_key(self, why):
        """闸门原因**归类**（按类算 key ✓ 不按原文 ✗）

        缺陷 2（2026-09-25）：原按 reason 原文算 key ✗ → 金额/措辞一变就成"新原因" ✓
        → 同一天不同来源各出一张卡 ✗。改为归类后同日同类只出一次 ✓
        """
        w = str(why or '')
        if '余额' in w:
            return 'balance'          # 账户余额不足（含其它项目消费）✗
        if '上限' in w:
            return 'daily_cost'       # 当日花费达上限 ✓
        return 'other'

    def _notify_cost_blocked(self, why):
        """成本闸门拦截提示（v6.79 → **2026-09-25 缺陷 2 加固**）。

        四件：
        ① 审计不限频（调用方每次都记 deny ✓ 不动 ✗）
        ② **状态条**：同因 60 分钟一次 —— ⭐ 原实现把 ``self._notify(...)`` 写在**冷却判断之前** ✗
           → 每次被拦都写一条 ✗（缺陷 2 主因 ✓）→ 现改为**先判冷却再写** ✓
        ③ **卡片**：改为**当天同因只出一张** ✓（原 60 分钟 + 按原文算 key → 反复出 ✗）
        ④ **触顶即挂起主动关心，次日自动恢复** ✓（触发源 = 主动关心定时唤醒 ✓ Owner 口径 ✓）
        """
        why = str(why)
        key = self._cost_gate_key(why)
        now = time.time()
        today = time.strftime('%Y-%m-%d')
        # ② 状态条：同因 60 分钟一次（**先判冷却再写** ✓）
        last = getattr(self, '_cost_blocked_notify', None)
        if not (last and last.get('key') == key
                and now - float(last.get('t', 0)) < self.COST_BLOCKED_NOTIFY_COOLDOWN):
            self._cost_blocked_notify = {'key': key, 't': now}
            try:
                self._notify('（成本闸门：%s）' % why, ms=self.COST_NOTIFY_MS)
            except Exception as _exc:
                _silent_log('_notify_cost_blocked:status', _exc)
        # ③ 卡片：**当天同因只一张** ✓
        # ⭐ D11-2（2026-10-11 修）：这道门已**上提到唯一出口** `_notify_failure_card` ✓
        #   —— 原判在本函数内部 ⇒ `_post_stream`(:3331) 那条出口**绕过**了它 ✗ ⇒ 用户看到反复弹 ✗；
        #   现由出口统一判（按 kind 归类 ✓）⇒ 两条路一致 ✓。本处只负责**触发** ✓
        #   ⭐ 保留 D1（2026-09-26）的**落盘态**语义 ✓：出口内同样是「内存态 ＋ 落盘态合并判」✓
        try:
            import pet_diagnosis as _diag
            self._notify_failure_card(_diag.gate_diag(why), gen=None, source='cost_gate')
        except Exception as _exc:
            _silent_log('_notify_cost_blocked:card', _exc)
            self.ai_reply_signal.emit('（已暂停本次调用：%s）' % why)   # 出口失败 → 兜底**一次** ✓
        # ④ 触顶即挂起主动关心（次日自动恢复 ✓）
        self._suspend_active_care(reason=why)

    def _suspend_active_care(self, reason=''):
        """缺陷 2：触顶 → **先掐掉触发源**（主动关心）✓；只挂起，不永久关闭 ✓"""
        try:
            if getattr(self, 'active_chat_enabled', False):
                self.active_chat_enabled = False
            self._care_suspended_date = time.strftime('%Y-%m-%d')
            self._care_suspended_reason = str(reason or '')
            log.info('主动关心已挂起（成本触顶，仅本次运行内，不写 config）：%s', reason)
        except Exception as _exc:
            _silent_log('_suspend_active_care', _exc)

    def _resume_active_care_if_new_day(self):
        """缺陷 2：**次日自动恢复**——只恢复"被我们挂起的"主动关心 ✓（用户自己关的不动 ✗）

        返回 True 表示本次真的恢复了 ✓
        """
        try:
            d = getattr(self, '_care_suspended_date', '')
            if not d:
                return False
            if d == time.strftime('%Y-%m-%d'):
                return False
            self._care_suspended_date = ''
            self._care_suspended_reason = ''
            self.active_chat_enabled = True
            try:
                self._notify('（新的一天：因触顶暂停的主动关心已自动恢复）')
            except Exception as _exc:
                _silent_log('_resume_active_care_if_new_day:notify', _exc)
            log.info('主动关心已自动恢复（跨天 ✓）')
            return True
        except Exception as _exc:
            _silent_log('_resume_active_care_if_new_day', _exc)
            return False

    def _run_task(self, text, images=None):
        """v6.43b：立即执行任务（分配代次 + 置 busy + 起线程）

        v6.62：images 随任务一起带入（图片直送模型）
        v6.78：先过**日成本上限**（治理增强③）——超限直接拒绝并说明，不静默失败
        """
        import threading as _th
        # v6.78 · 日成本上限：扣在“花钱的动作”前面，且不动 busy/代次状态
        try:
            import governance as _gov_c
            _ok_c, _why_c, _used_c = _gov_c.check_cost()
            if not _ok_c:
                # v6.79：审计不限频（每次都记 deny）；对话栏提示改走 _notify_cost_blocked 做同原因冷却
                _gov_c.log_event('deny', 'ai.calls', '模型调用', _why_c, allowed=False)
                self._notify_cost_blocked(_why_c)
                return
        except Exception as _exc:
            _silent_log('_run_task:cost', _exc)   # 成本门出问题不影响正常对话
        self._ai_generation = getattr(self, '_ai_generation', 0) + 1
        # 批 C：消费**一次性用途标记**（主动关心路径会先置 `_pending_purpose='care'` ✓）
        # ⭐ 缺省 'chat' → **不影响既有行为** ✗；一次性消费避免跨任务串味 ✗
        self._cur_task_purpose = getattr(self, '_pending_purpose', '') or 'chat'
        self._pending_purpose = ''
        self._cur_task_text = text
        self._ai_busy = True
        try:
            self._refresh_task_sidebar()
        except Exception as _exc:
            _silent_log('_run_task:784', _exc)   # v6.54
        # v6.53：保留线程句柄，供 /stop 判断旧线程是否已退出（防抢跑）
        self._ai_thread = _th.Thread(target=self._ai_worker, args=(text, images), daemon=True)
        self._ai_thread.start()

    def _enqueue_task(self, text, images=None):
        """v6.43b：任务入队（FCFS）"""
        import time as _time
        self._task_queue.append({'text': text, 'images': images, 'ts': _time.time()})
        try:
            self._refresh_task_sidebar()
        except Exception as _exc:
            _silent_log('_enqueue_task:796', _exc)   # v6.54

    def _next_task(self):
        """v6.43b：空闲时执行队列下一个任务（先来先到）"""
        try:
            if self._task_queue and not getattr(self, '_ai_busy', False):
                t = self._task_queue.pop(0)
                self._run_task(t['text'], t.get('images'))
            else:
                if not self._task_queue:
                    self._cur_task_text = None
                try:
                    self._refresh_task_sidebar()
                except Exception as _exc:
                    _silent_log('_next_task:810', _exc)   # v6.54
        except Exception as _exc:
            _silent_log('_next_task:812', _exc)   # v6.54

    def _refresh_task_sidebar(self):
        """v6.43b / v6.65：刷新右侧信息栏的「任务」页（首行 = 执行中，其后排队可拖拽）"""
        try:
            self.side_panel.refresh_tasks(self._cur_task_text, self._task_queue,
                                           guides=self._guide_inbox or None,
                                           guide_ok=bool(getattr(self, '_ai_busy', False)))
        except Exception:
            pass

    # ---------- 运行中追加消息：「引导」（2026-11-01）----------
    def _submit_guide(self, text, images=None):
        """把一句话作为「引导」提交给正在跑的任务（不打断模型）

        口径（照 AutoClaw）：
          · 只有 `_ai_busy`（= 有 running 的 run）时才允许 —— 没有正在跑的任务，
            "并入"无处可并，AutoClaw 那边也是 `guideDeliverable = 有 running`。
          · 不取消当前请求：引导进收件箱，worker 线程在**下一个回合边界**
            （上一轮工具执行完、下一轮请求发出前）取走并塞进 messages。
          · 带附件的引导暂不支持注入（messages 里塞图要另建内容块）⇒
            诚实降级成排队，并明确告知，不假装已引导。
        """
        text = str(text or '').strip()
        is_en = getattr(self, 'language', 'zh') == 'en'
        if not text and not images:
            return False
        if not getattr(self, '_ai_busy', False):
            # 没有在跑的任务 → 走普通发送（等价于 AutoClaw 空闲时就是普通消息）
            return False
        if images:
            self._enqueue_task(text, images)
            self._notify(('A guided message cannot carry attachments yet; '
                          'queued it instead.') if is_en else
                         '带附件的引导暂不支持，已改为排队（不会丢）')
            return True
        with self._guide_lock:
            self._guide_inbox.append({'text': text, 'ts': __import__('time').time()})
            _n = len(self._guide_inbox)
        # 对话里独立显示（不混进用户气泡）：AutoClaw 那边引导也是独立块
        try:
            self._append_chat('我', ('🧭 Guide · ' if is_en else '🧭 引导 · ') + text)
        except Exception as _exc:
            _silent_log('_submit_guide:chat', _exc)
        self.say_plain(('🧭 Got it — folding that in.' if is_en else
                        '🧭 收到，我按这个方向调整～'), immediate=True)
        self._notify(('🧭 Guided (pending %d)' if is_en else '🧭 已引导（待注入 %d 条）') % _n)
        try:
            self._audit_guide('submit', text, _n)
        except Exception as _exc:
            _silent_log('_submit_guide:audit', _exc)
        self._refresh_task_sidebar()
        return True

    def _drain_guides(self):
        """取走全部待注入的引导（worker 线程调用）。返回文本列表。"""
        with self._guide_lock:
            if not self._guide_inbox:
                return []
            items = [str(g.get('text') or '').strip()
                     for g in self._guide_inbox]
            self._guide_inbox = []
        items = [t for t in items if t]
        if items:
            try:
                self._run_on_ui(self._refresh_task_sidebar)
            except Exception as _exc:
                _silent_log('_drain_guides:refresh', _exc)
        return items

    def _guide_message_content(self, text):
        """引导注入进 messages 时的正文（明确告诉模型这是中途改方向，别重头再来）"""
        if getattr(self, 'language', 'zh') == 'en':
            return ('(The owner is steering you while you work — adjust the current '
                    'direction accordingly, do not restart the whole task):\n%s' % text)
        return ('（主人在你干活过程中插话引导，请据此调整当前方向，不要把整个任务重来一遍）：\n%s'
                % text)

    def _audit_guide(self, phase, text, pending=0, reason=''):
        """把一次引导写进审计（2026-11-01）

        单独抽出来是为了**可测**（同 _audit_recycle 的理由）：直接 import governance
        写日志的话，测试既拦不到也断言不了「到底有没有写」。
        Owner 后来会问「我当时到底插了什么话」—— 引导必须可追溯。
        """
        try:
            import governance as _gov
            detail = '%s｜待注入 %d%s' % (str(text or '')[:240], int(pending),
                                       ('｜' + reason) if reason else '')
            _gov.log_event('guide', 'ui.chat', '引导', detail, allowed=True)
        except Exception as _exc:
            _silent_log('_audit_guide', _exc)

    def _settle_leftover_guides(self, reason='run_ended'):
        """本轮结束时若还有没注入的引导 → 转成排队任务，**不丢消息**

        为什么要这一步：引导只在「回合边界」被取走；如果模型这轮直接给了最终回复
        （没有工具调用就 break），收件箱里的话就永远没人取
        ⇒ 用户以为说了，实际没生效。宁可降级成排队并说明。
        """
        leftovers = self._drain_guides()
        if not leftovers:
            return 0
        for t in leftovers:
            self._enqueue_task(t, None)
        try:
            self._notify('🧭 有 %d 条引导没赶上本轮（任务已结束），已转为排队' % len(leftovers))
            self._audit_guide('leftover', '%d 条' % len(leftovers), len(leftovers), reason=reason)
        except Exception as _exc:
            _silent_log('_settle_leftover_guides', _exc)
        return len(leftovers)

    def _set_follow_up_mode(self, mode):
        """设置「运行中追加消息」的模式（GUI 入口调用）"""
        m = self._normalize_follow_up_mode(mode)
        self.follow_up_mode = m
        self._save_cfg_value('follow_up_mode', m)
        label = self._FOLLOW_UP_LABELS.get(m, m)
        self._notify('已设为：' + label)
        self.say_plain('好，运行中追加消息改成「%s」' % label, immediate=True)
        return m

    # ---------- 2026-11-13：联网搜索与 OCR 后端（设置界面调用）----------
    #: 可调的搜索参数与取值范围（越界一律夹紧，不抛错 —— 界面控件已限幅，
    #: 但配置文件可能被手改，这里兜一层）
    _SEARCH_OPT_RANGE = {
        'search_count': (1, 50),
        'search_min_rerank': (0.0, 3.0),
        'search_gap_ms': (0, 2000),
    }

    def _set_search_opt(self, key, value):
        """保存一个搜索参数（设置 →「记忆与数据」→「联网与识别」）。

        为什么要有这层：这些值直接决定搜索行为与花销，
        不能只放在源文件里让人手改（Owner 2026-08-02 的偏好）。
        """
        k = str(key or "")
        if k not in ("search_count", "search_min_rerank", "search_gap_ms",
                     "search_need_content", "read_url_max_chars"):
            return None
        if k == "search_need_content":
            val = bool(value)
        elif k == "read_url_max_chars":
            try:
                val = int(value)
            except (TypeError, ValueError):
                return None
            val = max(500, min(60000, val))
        elif k == "search_min_rerank":
            try:
                val = round(float(value), 1)
            except (TypeError, ValueError):
                return None
            lo, hi = self._SEARCH_OPT_RANGE[k]
            val = max(lo, min(hi, val))
        else:
            try:
                val = int(value)
            except (TypeError, ValueError):
                return None
            lo, hi = self._SEARCH_OPT_RANGE[k]
            val = max(lo, min(hi, val))
        try:
            setattr(self, k, val)
            self._save_cfg_value(k, val)
        except Exception as exc:
            _silent_log('_set_search_opt.save', exc)
            return None
        return val

    def _ocr_pick(self, path):
        """按当前 ocr_backend 设置识别一张图（统一入口，2026-11-13）

        原来各处直接调 `self._ocr_pick(path)`，现在多一个后端维度。
        集中到这里：调用点不用各自判断后端，也避免漏改某一处。
        """
        try:
            import platform_layer as _pl
        except Exception as exc:
            _silent_log('_ocr_pick.import', exc)
            return ''
        backend = str(getattr(self, 'ocr_backend', None)
                       or getattr(self, 'ocr_backend', 'local'))
        key = ''
        if backend == 'deepseek':
            key = (self._api_key_for_field('deepseek_api_key') or '').strip()
        # 走平台抽象层（v6.73 就把 OCR 收口在这里了，别绕过）
        fn = getattr(_pl, 'ocr_image', None)
        if fn is None:
            _silent_log('_ocr_pick.missing', Exception('platform_layer 没有 ocr_image'))
            return ''
        try:
            import inspect as _insp
            _params = _insp.signature(fn).parameters
            _rich = all(k in _params for k in ('backend', 'api_key', 'base_dir'))
        except (TypeError, ValueError):
            _rich = False
        if _rich:
            return fn(path, OCR_PS1, backend=backend, api_key=key,
                      base_dir=BASE_DIR)
        # 老签名（两参）：说明平台层没升级 —— 留痕，别静默退回
        _silent_log('_ocr_pick.old_signature',
                    Exception('platform_layer.ocr_image 仍是两参签名，本次只用本机识别'))
        return fn(path, OCR_PS1)

    def _set_ocr_backend(self, backend):
        """OCR 后端：local（Windows 自带）/ deepseek（官方识别）

        本机免费、不出机器；DeepSeek 更准但图片会上传、按页计费。
        默认 local —— 换走云端要用户自己选，不能替用户决定。
        """
        val = str(backend or "").strip().lower()
        if val not in ("local", "deepseek"):
            val = "local"
        self.ocr_backend = val
        self.ocr_backend = val
        try:
            self._save_cfg_value('ocr_backend', val)
        except Exception as exc:
            _silent_log('_set_ocr_backend.save', exc)
        self._notify('截图识别：%s' % ('DeepSeek（会上传图片）'
                                      if val == 'deepseek' else '本机 Windows 识别'))
        return val

    def _set_rerank_memory(self, enabled):
        """设置「检索重排」开关（GUI 入口调用）。

        2026-11-12 加。默认关的理由写在 __init__ 里：
        19 条库 × 78 条查询上开与关逐项相同，而代价是每次检索多一次模型调用、
        其中 49% 返回空、71% 的调用只有 1 条候选（1 条时挑与不挑必然相同）。

        ⛔ 不要因为「反正没差别」就删掉这段代码 —— 库到 300 条以上才有实测收益。
        """
        self.rerank_memory = bool(enabled)
        self._save_cfg_value('rerank_memory', self.rerank_memory)
        if self.rerank_memory:
            self._notify('检索重排已开启（每次检索多一次模型调用）')
        else:
            self._notify('检索重排已关闭')
        return self.rerank_memory

    def _guide_queued_task(self, item):
        """把排队中的某条任务改成「引导」并入当前任务（队列右键菜单调用）"""
        try:
            data = item.data(Qt.UserRole) if hasattr(item, 'data') else None
        except Exception as exc:
            # 不吞：取不到数据就明确失败，日志里留痕（配置类异常不该静默）
            _silent_log('_guide_queued_task:data', exc)
            data = None
        if not isinstance(data, dict) or data not in self._task_queue:
            return False
        text = str(data.get('text') or '').strip()
        imgs = data.get('images')
        if imgs:
            self._notify('带附件的排队项不能改成引导（注入不了图片），请等它排队执行')
            return False
        if not getattr(self, '_ai_busy', False):
            self._notify('当前没有在跑的任务，无从并入；它本来就会正常执行')
            return False
        self._task_queue.remove(data)
        self._refresh_task_sidebar()
        return self._submit_guide(text)

    # ---------- v6.65：信息栏页签的持久化与数据 ----------
    @staticmethod
    def _solid(color, fallback=''):
        """把主题色转成不透明色（v6.66 fix）

        主题里的弹层面板色是**半透明的（alpha 0.5）**—— 当右侧信息栏用这种底色时，
        后面的聊天文字会透出来，看起来“标题串了内容”。侧栏要看得清，就得用实底。

        注意：不写任何颜色字面量（主题 token 只减不增的护栏会抦）；换算失败就原样返回。
        """
        try:
            s = str(color or '').strip()
            if s.startswith('#') and len(s) in (7, 9):
                return s[:7]
            if s.lower().startswith('rgba'):
                nums = [x.strip() for x in s[s.index('(') + 1:s.rindex(')')].split(',')]
                r, g, b = (int(float(nums[i])) for i in range(3))
                return '#' + ''.join('%02x' % v for v in (r, g, b))
            return s
        except Exception:
            return fallback or str(color or '')

    def _read_side_cfg(self):
        """读信息栏配置（页签列表 + 折叠状态），不依赖任何加载顺序"""
        try:
            with open(CONFIG_PATH, encoding='utf-8') as f:
                cfg = json.load(f) or {}
            return {'tabs': cfg.get('side_panel_tabs'),
                    'collapsed': bool(cfg.get('side_panel_collapsed', False))}
        except Exception:
            return {'tabs': None, 'collapsed': False}

    def _save_side_panel(self, tabs, collapsed):
        """保存页签（打字时会频繁触发 → 800ms 防抖后再写盘）"""
        self._side_pending = {'tabs': [dict(t) for t in (tabs or [])],
                              'collapsed': bool(collapsed)}
        try:
            if getattr(self, '_side_save_timer', None) is None:
                self._side_save_timer = QTimer(self)
                self._side_save_timer.setSingleShot(True)
                self._side_save_timer.setInterval(800)
                self._side_save_timer.timeout.connect(self._flush_side_panel)
            self._side_save_timer.start()
        except Exception as _exc:
            _silent_log('_save_side_panel', _exc)

    def _flush_side_panel(self):
        try:
            data = dict(getattr(self, '_side_pending', {}) or {})
            if 'tabs' in data:
                self._save_cfg_value('side_panel_tabs', data['tabs'])
            if 'collapsed' in data:
                self._save_cfg_value('side_panel_collapsed', data['collapsed'])
        except Exception as _exc:
            _silent_log('_flush_side_panel', _exc)

    @staticmethod
    def _fmt_num(n):
        try:
            n = float(n or 0)
        except Exception:
            return '0'
        if n >= 1e8:
            return '%.1f亿' % (n / 1e8)
        if n >= 1e4:
            return '%.1f万' % (n / 1e4)
        return '%d' % int(n)

    def _side_panel_data(self):
        """给信息栏的动态数据（状态 / 花费 / 待办 / 系统页共用）"""
        d = {}
        try:
            st = self.api_stats
            with st.lock:
                today = dict(st.today)
                total = dict(st.total)
                last = dict(st.last or {})
            d['today_count'] = today.get('count', 0)
            d['today_tokens'] = self._fmt_num(today.get('total', 0))
            d['today_cost'] = '%.4f' % float(today.get('cost', 0) or 0)
            d['total_count'] = total.get('count', 0)
            d['total_cost'] = '%.4f' % float(total.get('cost', 0) or 0)
            d['unknown'] = int(today.get('unknown', 0) or 0)
            d['balance'] = st.balance_text(False) or '未查询'
            if last:
                d['last'] = '%s ¥%.4f' % (str(last.get('model', '?'))[:16], float(last.get('cost', 0) or 0))
            d['hint'] = ('有 %d 次调用没配价格，已不计入 —— 可在设置 → 模型 → 🎯 模型管理 里填'
                         % d['unknown']) if d['unknown'] else ''
            try:
                import server_clock as _sc
                bj = _sc.beijing_now()
                d['peak'] = ('%s（北京 %s）' % ('高峰' if st.is_peak_now(bj) else '空闲',
                                              bj.strftime('%m-%d %H:%M')))
            except Exception:
                d['peak'] = '—'
        except Exception:
            pass
        try:
            d['model'] = self._current_model()
        except Exception:
            pass
        d['voice'] = (getattr(self, 'voice_name', '') or '(默认)') + \
                     ('' if getattr(self, 'voice_enabled', False) else '（未开朗读）')
        try:
            snap = self.affection.snapshot() or {}
            lv = snap.get('level') or snap.get('affection')
            d['affection'] = str(lv) if lv is not None else '—'
        except Exception:
            d['affection'] = '—'
        try:
            # v6.79：饱食度写进「状态」页 —— 原先只能在喂食气泡里闪一句
            # （使用者反馈「饱食度没有明显显示，不确定什么时候降到 30 以下」）
            _sat = float(self.affection.satiety(self.current))
            d['satiety'] = '%.0f%%' % max(0.0, min(100.0, _sat))
            d['satiety_low'] = _sat < 30        # 与 affection_engine.SATIETY_LOW 同口径
        except Exception:
            d['satiety'] = '—'
            d['satiety_low'] = False
        try:
            d['todos'] = [dict(t) for t in (self.todos or [])]
        except Exception:
            d['todos'] = []
        try:
            d['cpu'] = str(os.cpu_count() or '—')
            mem = ''
            try:
                import ctypes

                class _MS(ctypes.Structure):
                    _fields_ = [('dwLength', ctypes.c_ulong), ('dwMemoryLoad', ctypes.c_ulong),
                                ('ullTotalPhys', ctypes.c_ulonglong),
                                ('ullAvailPhys', ctypes.c_ulonglong),
                                ('ullTotalPageFile', ctypes.c_ulonglong),
                                ('ullAvailPageFile', ctypes.c_ulonglong),
                                ('ullTotalVirtual', ctypes.c_ulonglong),
                                ('ullAvailVirtual', ctypes.c_ulonglong),
                                ('ullAvailExtendedVirtual', ctypes.c_ulonglong)]
                ms = _MS()
                ms.dwLength = ctypes.sizeof(_MS)
                ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(ms))
                used = (ms.ullTotalPhys - ms.ullAvailPhys) / 1073741824.0
                mem = '%.1f / %.1f GB（%d%%）' % (used, ms.ullTotalPhys / 1073741824.0,
                                                int(ms.dwMemoryLoad))
            except Exception:
                mem = '—'
            d['mem'] = mem or '—'
            up = max(0, int(time.time() - getattr(self, '_side_start_ts', time.time())))
            d['uptime'] = '%d 小时 %d 分' % (up // 3600, (up % 3600) // 60)
            d['version'] = 'Python %s' % __import__('platform').python_version()
        except Exception:
            pass
        return d

    def _toggle_task_sidebar(self):
        """v6.43b / v6.65：收缩/展开右侧信息栏（状态记进配置）"""
        try:
            self.side_panel.set_collapsed(not self.side_panel.collapsed)
            if hasattr(self, '_sync_window_to_panel'):
                self._sync_window_to_panel()
        except Exception:
            pass

    def _cancel_queued_task(self, item):
        """v6.43b：双击排队任务取消（执行中任务用 /stop）"""
        try:
            t = item.data(Qt.UserRole)
            if t in self._task_queue:
                self._task_queue.remove(t)
                self._refresh_task_sidebar()
        except Exception:
            pass

    def _on_task_reorder(self, parent, start, end, destination, row):
        """v6.43b：拖拽后按新顺序重建队列（跳过执行中行）"""
        try:
            new_q = []
            for r in range(self.task_list.count()):
                t = self.task_list.item(r).data(Qt.UserRole)
                if isinstance(t, dict) and t in self._task_queue:
                    new_q.append(t)
            if new_q:
                self._task_queue = new_q
        except Exception:
            pass

    def _stop_ai(self):
        """v6.43：强制停止当前 AI 任务（突发卡死/工具失控时用）。
        代次 +1 使旧线程失效 → 清理状态 → 闭合悬空任务防复活

        2026-10-31：本方法也是「主人不想听了」的信号来源，但**不是一律扣分** ——
        见下面 _penalize_interrupt 的判据。
        """
        try:
            self._penalize_interrupt()
            self._ai_generation = getattr(self, '_ai_generation', 0) + 1
            self._ai_busy = False
            try:
                self._remove_status_line()
            except Exception as _exc:
                _silent_log('_stop_ai:872', _exc)   # v6.54
            self._close_pending_user_msg()
            self._save_chat_memory()
            # v6.43b：紧急停止只停当前任务，队列继续（先来先到）
            # v6.53：不抢跑 —— 旧线程可能还在读流/吐字，等它退出后由 _ai_worker 收尾接续队列；
            #        否则新旧两股输出会交错（就是用户看到的“放飞 / 打转”）
            th = getattr(self, '_ai_thread', None)
            if th is not None and th.is_alive():
                self._pending_resume = True
            else:
                self._next_task()
        except Exception as _exc:
            _silent_log('_stop_ai:884', _exc)   # v6.54

    def _penalize_interrupt(self):
        """主人点了「停止」→ 可能扣好感度（2026-10-31）

        判据（不是一律扣）：
            本轮**已经输出过正文** → 主人看过了才掐掉 → 算「不想听」→ -1
            还没出字 → 多半是卡住/工具在乱跑 → 停止是正当自救 → **不扣**

        ⛔ 这是 behavior 类别，只有 full 档放行（gentle 档只收情绪判断）。
        """
        try:
            if not getattr(self, '_round_has_content', False):
                return
            self.affection.apply_penalty(self.current, '主人看过后中断了这段回复',
                                         -1, category='behavior')
        except Exception as _exc:
            _silent_log('_penalize_interrupt', _exc)

    def _close_pending_user_msg(self):
        """v6.43：若历史最后一条是悬空 user（AI 未回复=任务中断），补一条中断说明。
        防止下次对话 AI 把旧任务当待办继续执行"""
        try:
            msgs = self.chat_history_msgs
            if msgs and msgs[-1].get('role') == 'user':
                msgs.append({'role': 'assistant', 'content': '（上轮任务已中断取消，如需继续请重新说明）'})
        except Exception as _exc:
            _silent_log('_close_pending_user_msg:894', _exc)   # v6.54

    def ask_ai(self, text, images=None):
        """调用 DeepSeek API 对话（线程执行，不卡 UI）

        images：v6.62 新增，本地图片路径列表 → 直接送模型看图（不再先 OCR 成文字）
        """
        self._load_ai_config()  # 热加载：每次聊天前刷新 config.json（改配置无需重启）
        # v3.6 fix：用户消息入历史的**唯一入口**（原先 ask_ai 内部与 _send_choice 各 append 一次，
        #   且 L4627 还额外 `+ [当前消息]` ⇒ ctx 里同一条消息出现 2~3 次，AI 以为用户连说两遍）。
        #   放在 ai_enabled/busy 判定之前：未配置、引导并入、排队三条早退路径也要保住用户说的话。
        self._close_pending_user_msg()
        self.chat_history_msgs.append({'role': 'user', 'content': text})
        self._save_chat_memory()
        # 旧消息超 20 条 → 先滚动摘要（不阻塞主流程）
        self._summarize_old()
        if not self.ai_enabled:
            self._append_chat('桌宠', '还没配置 AI 呢！在 config.json 里加 deepseek_api_key 就能和我聊天了')
            return
        if getattr(self, '_ai_busy', False):
            # 2026-11-01（照 AutoClaw「运行中追加消息」）：
            #   模式 = guide → 立即并入当前任务（不打断模型）；否则排队等这一轮结束。
            #   Ctrl+Enter 可**临时**改用另一种（消费一次即清，不改设置）。
            _alt = bool(getattr(self, '_followup_alt', False))
            self._followup_alt = False
            _mode = getattr(self, 'follow_up_mode', self.FOLLOW_UP_DEFAULT)
            if _alt:
                _mode = 'queue' if _mode == 'guide' else 'guide'
            if _mode == 'guide':
                if self._submit_guide(text, images):
                    return
                # 引导提交失败（例如带附件降级）→ 下面按排队继续，不丢消息
            # v6.43b：忙碌 → 加入 FCFS 任务队列（先来先到；侧栏可拖拽调优先级、双击取消排队）
            self._enqueue_task(text, images)
            self._notify(
                              f'📋 已加入任务队列（第 {len(self._task_queue)} 位，当前完成后自动执行；/stop 紧急停止当前）')
            return
        # v6.43b：流式重置 + 启动任务（_run_task 内分配代次/置 busy/起线程）
        # v6.40 fix：新对话重置流式状态（工具调用轮次由续用逻辑接管，避免正文渲染进孤儿气泡）
        self._chat_type_bubble = None
        self._thinking_label = None
        self._thinking_toggle = None
        self._trace_tree = None
        self._trace_round = 0
        self._trace_round_t0 = 0.0
        self._mem_usage_turn = None      # 防止上一轮的注入记录串到这一轮
        self._stream_label = None
        self._stream_active = False
        self._stream_text = ''
        self._stream_pending = ''
        self._thinking_pending = ''
        self._stream_rendered = False
        self._stream_render_len = 0
        self._run_task(text, images)

    def _vision_ready(self):
        """v6.62：图片能不能直送模型 —— 当前档案支持看图 + 开关打开 + 有 key"""
        try:
            return bool(getattr(self, 'vision_enabled', False)) and bool(self._current_api_key())
        except Exception:
            return False

    def _vision_content(self, text, images):
        """v6.62：把图片编进 user 消息。返回 (content, 成功张数, 错误列表)

        成功张数为 0 时调用方应回退本地 OCR（不让用户白等一场）。
        开了「图片走文件接口复用」时优先用 Files API（同一张图只上传一次）。
        """
        paths = [p for p in (images or []) if p and os.path.isfile(str(p))]
        if not paths:
            return text, 0, []
        if getattr(self, 'vision_files_api', False):
            try:
                content, used, errs = build_content_via_files(
                    text, paths, self._current_api_key(), self._current_endpoint(),
                    getattr(self, '_files_cache', None))
                if used:
                    return content, used, errs
            except Exception as _exc:
                _silent_log('_vision_content:files_api', _exc, user_facing=True)   # v1-B：用户发图要看→看图失败
        return build_vision_content(text, paths)

    # ---------- 智能本地应用检索（v6.36） ----------
    COMMON_ALIASES = {
        '微信': 'wechat', 'weixin': 'wechat', 'vx': 'wechat',
        'qq': 'qq', '扣扣': 'qq', '企鹅': 'qq',
        '浏览器': 'edge', '谷歌': 'chrome', '谷歌浏览器': 'chrome', 'chrome': 'chrome',
        '火狐': 'firefox', 'b站': 'bilibili', '哔哩哔哩': 'bilibili',
        'word': 'word', 'excel': 'excel', 'ppt': 'powerpoint', 'wps': 'wps',
        'ps': 'photoshop', 'photoshop': 'photoshop', 'blender': 'blender',
        'steam': 'steam', '网易云': 'cloudmusic', '音乐': 'cloudmusic', '酷狗': 'kugou',
        'vscode': 'code', '代码编辑器': 'code', 'pycharm': 'pycharm',
        'python': 'python', '计算器': 'calculator', 'calc': 'calculator',
        '记事本': 'notepad', '终端': 'terminal', '命令行': 'terminal',
        '任务管理器': 'taskmgr', '控制面板': 'control', '设置': 'settings',
        '资源管理器': 'explorer', '文件管理器': 'explorer', '我的电脑': 'explorer',
        '画图': 'paint', '远程桌面': 'mstsc', '截图': 'snipping',
        'matlab': 'matlab', 'unity': 'unity', 'godot': 'godot',
        'geosim': 'geosim', '桌宠': 'desktop_pet', '夸克': 'quark', '百度网盘': 'baidunetdisk',
        '联想浏览器': 'lenovo', '腾讯会议': 'wemeet', '钉钉': 'dingtalk', '企业微信': 'wecom',
    }

    def _build_app_index(self):
        """扫描本地应用索引：开始菜单快捷方式 + 注册表已安装应用"""
        import subprocess as _sp
        apps = []  # [{name, path, exe}]
        # 1. 开始菜单 .lnk（一个 PowerShell 进程批量解析）
        ps_code = (
            '$ws = New-Object -ComObject WScript.Shell; '
            '$paths = @("$env:ProgramData\\Microsoft\\Windows\\Start Menu\\Programs", '
            '"$env:APPDATA\\Microsoft\\Windows\\Start Menu\\Programs"); '
            'foreach ($p in $paths) { if (Test-Path $p) { Get-ChildItem $p -Recurse -Filter *.lnk -ErrorAction SilentlyContinue | '
            'ForEach-Object { $sc = $ws.CreateShortcut($_.FullName); '
            'Write-Output ($_.BaseName + "`t" + $sc.TargetPath) } } }'
        )
        try:
            # 2026-10-31（评审-152 §六）：改走 safe_spawn —— 本程序无控制台，
            # 裸 subprocess 会给子进程新建控制台窗口（用户看到闪一下黑框）。
            # 白名单已核：powershell 在 ALLOWED_PROGRAMS 里。
            r = pl.safe_spawn(['powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass',
                               '-Command', ps_code],
                              capture_output=True, timeout=40)
            for line in r.stdout.decode('utf-8', errors='ignore').splitlines():
                if '\t' not in line and chr(9) not in line:
                    continue
                parts = line.split(chr(9))
                if len(parts) >= 2 and parts[1].strip():
                    apps.append({'name': parts[0].strip(), 'path': parts[1].strip(),
                                 'exe': os.path.basename(parts[1].strip()).lower()})
        except Exception as _exc:
            _silent_log('_build_app_index:965', _exc)   # v6.54
        # 2. 注册表已安装应用
        try:
            import winreg
            seen = set()
            for hive, subkey in [
                (winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall'),
                (winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall'),
                (winreg.HKEY_CURRENT_USER, r'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall'),
            ]:
                try:
                    key = winreg.OpenKey(hive, subkey)
                    for i in range(winreg.QueryInfoKey(key)[0]):
                        try:
                            sk = winreg.EnumKey(key, i)
                            skh = winreg.OpenKey(key, sk)
                            # 2026-10-28：拆开两个取值 —— 原来挤在一个 try 里，
                            #   缺 DisplayIcon 会连 DisplayName 一起放弃。
                            #   实测 596 项里 478 项无图标、其中 **378 项有名无图标**
                            #   （ArcGIS Pro 3.7 Patch / blender / Paradox Launcher …），
                            #   369 个因此从没进过索引。
                            try:
                                name, _ = winreg.QueryValueEx(skh, 'DisplayName')
                            except OSError as _exc:
                                # 无名字的卸载项本来就要跳过；用 debug 落痕，
                                # 文件 handler 是 INFO 级 ⇒ 不写盘（原来写 478 条 INFO 噪声）
                                log.debug('注册表项 %s 无 DisplayName，跳过（%s）', sk, _exc)
                                continue
                            try:
                                icon, _ = winreg.QueryValueEx(skh, 'DisplayIcon')
                            except OSError as _exc:
                                # 缺图标是**常态不是异常**（实测 478/596），置空继续
                                log.debug('注册表项 %s 无 DisplayIcon，按无图标处理（%s）',
                                          sk, _exc)
                                icon = ''
                            exe = ''
                            if icon:
                                exe = os.path.basename(icon.split(',')[0]).lower()
                            if name and (name, exe) not in seen:
                                seen.add((name, exe))
                                apps.append({'name': str(name).strip(), 'path': icon.split(',')[0] if icon else '',
                                             'exe': exe})
                        except Exception as _exc:
                            _silent_log('_build_app_index:994', _exc)   # v6.54
                            continue
                except Exception as _exc:
                    _silent_log('_build_app_index:996', _exc)   # v6.54
                    continue
        except Exception as _exc:
            _silent_log('_build_app_index:998', _exc)   # v6.54
        return apps

    def _load_app_index(self):
        """加载/构建应用索引（缓存 24h）"""
        idx_path = os.path.join(BASE_DIR, 'app_index.json')
        try:
            if os.path.exists(idx_path):
                with open(idx_path, encoding='utf-8') as f:
                    data = json.load(f)
                if time.time() - data.get('built_at', 0) < 86400:
                    return data.get('apps', [])
        except Exception as _exc:
            _silent_log('_load_app_index:1011', _exc)   # v6.54
        apps = self._build_app_index()
        try:
            self._atomic_write_json(idx_path, {'built_at': time.time(), 'apps': apps}, pretty=False)
        except Exception as _exc:
            _silent_log('_load_app_index:1016', _exc)   # v6.54
        return apps

    def _smart_find_app(self, query):
        """智能匹配本地应用：别名→精确→子串→拼音首字母→模糊，返回 (path, name) 或 None"""
        import difflib
        q = query.strip().lower().replace('.exe', '').replace('打开', '').replace('启动', '').replace('运行', '').strip()
        if not q:
            return None
        apps = self._load_app_index()
        if not apps:
            return None

        # 系统自带应用直映射（无快捷方式，直接给 system32 路径）
        sysapps = {
            'notepad': (r'C:\Windows\System32\notepad.exe', '记事本'),
            'calc': (r'C:\Windows\System32\calc.exe', '计算器'),
            'calculator': (r'C:\Windows\System32\calc.exe', '计算器'),
            'paint': (r'C:\Windows\System32\mspaint.exe', '画图'),
            'taskmgr': (r'C:\Windows\System32\Taskmgr.exe', '任务管理器'),
            'control': (r'C:\Windows\System32\control.exe', '控制面板'),
            'mstsc': (r'C:\Windows\System32\mstsc.exe', '远程桌面'),
            'explorer': (r'C:\Windows\explorer.exe', '资源管理器'),
        }
        for at in self.COMMON_ALIASES.values():
            pass
        if q in self.COMMON_ALIASES and self.COMMON_ALIASES[q] in sysapps:
            p2, n2 = sysapps[self.COMMON_ALIASES[q]]
            if os.path.exists(p2):
                return (p2, n2)
        if q in sysapps:
            p2, n2 = sysapps[q]
            if os.path.exists(p2):
                return (p2, n2)

        # 别名展开（如 微信→wechat, 浏览器→edge）
        alias_targets = []
        if q in self.COMMON_ALIASES:
            alias_targets.append(self.COMMON_ALIASES[q])
        # 拼音首字母（wx→微信, qq→QQ, wps）
        pinyin_letters = ''.join([c for c in q if c.isascii() and c.isalpha()]).lower()

        def score(app):
            name = (app.get('name') or '').lower()
            exe = app.get('exe') or ''
            p = (app.get('path') or '').lower()
            # 别名目标精确命中 exe（最强证据）
            for at in alias_targets:
                if at == exe or at + '.exe' == exe:
                    return 100
            # 名称/路径精确
            if q == name or q == exe or q == name.replace(' ', ''):
                return 100
            # 别名出现在 exe/路径
            for at in alias_targets:
                if at in exe or at in p:
                    return 95
            # 别名出现在名称
            for at in alias_targets:
                if at in name:
                    return 85
            if q in exe:
                return 80
            if q in name or name in q:
                return 65
            if pinyin_letters and len(pinyin_letters) >= 2:
                if pinyin_letters == ''.join([c for c in name if c.isascii()]).lower()[:len(pinyin_letters)]:
                    return 75
            return 0

        scored = [(score(a), a) for a in apps]
        scored.sort(key=lambda x: -x[0])
        best_score, best = scored[0] if scored else (0, None)
        if best_score >= 75:
            return (best.get('path') or best.get('name'), best.get('name'))
        # 模糊匹配兜底（difflib）
        names = [a.get('name', '') for a in apps]
        close = difflib.get_close_matches(q, [n.lower() for n in names], n=1, cutoff=0.5)
        if close:
            for a in apps:
                if (a.get('name') or '').lower() == close[0]:
                    return (a.get('path') or a.get('name'), a.get('name'))
        return None

    def _load_aliases(self):
        """从 config.json 加载自定义应用快捷指令别名表"""
        try:
            with open(CONFIG_PATH, 'r', encoding='utf-8') as f:
                cfg = json.load(f)
            aliases = cfg.get('app_aliases', {})
            return {str(k).strip().lower(): str(v).strip() for k, v in aliases.items() if str(v).strip()}
        except Exception:
            return {}

    def _smart_open(self, app):
        """智能打开：别名表 → 映射表 → 系统命令 → 开始菜单 → 网址 → 文件路径"""
        import subprocess
        app = app.strip()
        if not app:
            return '没有指定要打开的内容'

        # 0.5 智能本地应用检索（v6.36）：先找电脑上装没装，再谈浏览器
        found = self._smart_find_app(app)
        if found:
            target, display = found
            try:
                target = (target or '').strip()
                if target and target.lower().endswith(('.exe', '.lnk', '.bat', '.cmd')):
                    pl.open_path(target)
                elif target and os.path.isdir(target):
                    pl.open_path(target)
                elif target and os.path.exists(target):
                    # 非可执行文件（如 .ico/.url）：同目录找 exe 兜底
                    import glob as _glob
                    exe_found = None
                    for pat in ('*.exe', '*.lnk'):
                        cands = _glob.glob(os.path.join(os.path.dirname(target), pat))
                        if cands:
                            exe_found = cands[0]
                            break
                    if exe_found:
                        pl.open_path(exe_found)
                    else:
                        pl.open_path(display)
                else:
                    # 只有名字没有路径（如 UWP）：尝试 start
                    pl.open_path(display)
                return f'已打开 {display}'
            except Exception as e:
                return f'打开 {display} 失败：{e}'

        # 0. 用户自定义别名表（config.json 的 app_aliases，优先级最高）
        alias_key = app.lower().strip()
        if alias_key in self.app_aliases:
            target = self.app_aliases[alias_key]
            try:
                if os.path.isdir(target):
                    pl.open_path(target)
                elif os.path.exists(target):
                    pl.open_path(target)
                else:
                    pl.open_path(target)
                return f'已打开 {app}（{target}）'
            except Exception as e:
                return f'打开 {app} 失败：{e}'

        # 1. 已知应用映射表
        appmap = {
            '记事本': 'notepad.exe', '计算器': 'calc.exe', '画图': 'mspaint.exe',
            'cmd': 'cmd.exe', '命令提示符': 'cmd.exe', 'powershell': 'powershell.exe',
            '任务管理器': 'taskmgr.exe', '控制面板': 'control.exe',
            '资源管理器': 'explorer.exe', '文件管理器': 'explorer.exe',
            'word': 'winword.exe', 'excel': 'excel.exe', 'ppt': 'powerpnt.exe',
            'outlook': 'outlook.exe', 'edge': 'msedge.exe',
            '浏览器': None,  # 特殊处理
        }
        key = app.lower()
        if key in appmap:
            target = appmap[key]
            if target is None:  # 浏览器 → 打开主页
                pl.open_url('http://www.baidu.com')
                return f'已打开浏览器'
            try:
                subprocess.Popen([target])
                return f'已打开 {app}'
            except Exception as _exc:
                _silent_log('_smart_open:1182', _exc, user_facing=True)   # v1-B：用户说“打开 XX”失败必须告知

        # 2. 常见中文名映射（非精确匹配）
        fuzzy = {
            'pycharm': 'pycharm', 'vscode': 'code', 'vs code': 'code',
            '微信': 'wechat', 'qq': 'qq', '哔哩哔哩': 'bilibili',
            'b站': 'bilibili', 'bilibili': 'bilibili', 'steam': 'steam',
            '网易云': 'cloudmusic', '音乐': 'cloudmusic', 'potplayer': 'potplayer',
        }
        if key in fuzzy:
            target = fuzzy[key]
            # 网站类应用：直接浏览器打开，不尝试 start（避免错误弹窗）
            site_map = {'bilibili': 'https://www.bilibili.com', 'wechat': 'https://weixin.qq.com'}
            if target in site_map:
                pl.open_url(site_map[target])
                return f'已用浏览器打开 {app}'
            # 桌面应用：尝试 start（查找 PATH / 关联）
            result = 1 if pl.open_path(target) else 0
            if result == 0:
                return f'已尝试打开 {app}'
            # 失败则用浏览器兜底
            pl.open_search(app)
            return f'已尝试打开 {app}，若失败已用浏览器搜索'

        # 3. 检查是否含网址关键词 → 浏览器打开
        url_keywords = ['http', 'www.', '.com', '.cn', '.net', '.org', 'bilibili', '知乎', '百度']
        if any(k in app.lower() for k in url_keywords) or app in ('bilibili', '哔哩哔哩', 'b站'):
            url = app
            if not app.startswith('http'):
                url = f'https://www.{app}.com' if '.' not in app else f'https://{app}'
            pl.open_url(url)
            return f'已用浏览器打开 {app}'

        # 4. 尝试 where 查找命令
        try:
            where_result = pl.safe_spawn(['where', app], capture_output=True, text=True, timeout=5)
            if where_result.returncode == 0:
                path = where_result.stdout.strip().split('\n')[0]
                subprocess.Popen([path])
                return f'已打开 {app}'
        except Exception as _exc:
            _silent_log('_smart_open:1223', _exc, user_facing=True)   # v1-B

        # 5. 尝试文件路径（存在则用默认程序打开）
        if os.path.exists(app):
            pl.open_path(app)
            return f'已打开 {app}'

        # 6. 尝试开始菜单搜索（shell:AppsFolder 或直接 start 尝试）
        try:
            result = pl.open_path(app)
            if result == 0:
                return f'已尝试打开 {app}'
        except Exception as _exc:
            _silent_log('_smart_open:1236', _exc, user_facing=True)   # v1-B

        return f'找不到 {app}，请确认名称'

    # ============ 长期记忆系统（v6.11） ============
    def _load_memory(self):
        """加载 memory.json（事实 + 摘要；数据层拆至 memory_store）"""
        self.memory_facts, self.memory_summaries = load_memory(MEMORY_PATH)

    def _enforce_memory_cap(self):
        """facts 超上限时按「有效权重」淘汰（2026-11-04）

        为什么挂在保存路径而不是写入点：写入有多个入口（memorize 工具 / 自动抽取 /
        导入备份），逐处加必漏。`_save_memory` 是唯一收口。

        淘汰只把 status 改成 'evicted'，**不物理删除**（原件保留，可恢复）；
        台账写 memory_evicted_facts.jsonl，让「哪条何时为何没的」可追溯。
        """
        if not self.memory_facts:
            return 0
        n, kept = _mfe.evict_facts(
            self.memory_facts,
            cap=_mfe.FACTS_MAX,
            ledger_path=os.path.join(BASE_DIR, _mfe.LEDGER_NAME))
        if n:
            # ⚠ 2026-11-04 修：这里原先用 `_silent_log('_enforce_memory_cap', '...')`。
            #   但 `_silent_log(where, exc)` 的第二个参数是**异常对象**，它内部取
            #   `type(exc).__name__` ⇒ 日志写成 `.. | str: 淘汰 200 条..`，类型列成了 str。
            #   而且「淘汰了几条」是**正常操作信息**，不是静默异常，不该走异常出口。
            #   这是看真实 pet.log 时发现的（日志里明晃晃一个 `str:`）。
            # 不需要额外 try：`_save_memory` 外层已 `except ... _silent_log(...)`，
            # 这里抛出去会被接住并落痕 —— 内层再包一层只是多一个 except-pass。
            get_logger('memory').info(
                '淘汰 %d 条，active 剩 %d（上限 %d）', n, kept, _mfe.FACTS_MAX)
        return n

    def _bump_fact_hits(self, hits):
        """对**真正注入**的记忆累加权重（weight / access_count / last_access）

        这是「权重参与淘汰」的输入端：不累加的话，淘汰时所有人权重相同，
        就退化成「按时间淘汰」—— 那样「经常被提起的事该留下来」根本不成立。
        """
        by_id = {}
        for f in self.memory_facts:
            fid = f.get('id')
            if fid is not None:
                by_id[fid] = f
        n = 0
        for h in hits or []:
            f = by_id.get(h.get('id'))
            if f is not None and _mfe.bump_fact(f):
                n += 1
        return n

    #: 加权写盘节流：攒够几次注入命中就落一次盘
    _BUMP_FLUSH_N = 5
    #: 或距上次落盘超过多少秒（两者先到先触发）
    _BUMP_FLUSH_SEC = 300.0

    def _maybe_flush_bumps(self, force=False):
        """把内存里的加权落盘（节流）。

        为什么需要节流：`_bump_fact_hits` 在**每轮注入命中**时都改内存，
        若紧跟一次 `_save_memory()`，就把「记忆真变化才写盘」变成「每轮都写盘」。
        实测写盘 0.86ms（44 条）/ 2.90ms（400 条）——单次不贵，但长驻进程里是持续 I/O，
        且权重晚几分钟落盘不影响任何功能。

        崩溃时丢的是「最近几次加权」，不是记忆内容；weight 只是淘汰排序的参考量，
        少加几次不影响正确性。比每轮写盘的风险小。

        返回是否真的落了盘。
        """
        if not self._bump_pending:
            return False
        now = time.time()
        if not force:
            if self._bump_pending < self._BUMP_FLUSH_N:
                if (now - self._bump_last_save) < self._BUMP_FLUSH_SEC:
                    return False
        self._save_memory()
        self._bump_pending = 0
        self._bump_last_save = now
        return True

    def _save_memory(self):
        """保存 memory.json（数据层拆至 memory_store）"""
        try:
            self._enforce_memory_cap()
        except Exception as _exc:
            _silent_log('_save_memory.enforce_cap', _exc)   # 淘汰失败不许影响保存
        save_memory(MEMORY_PATH, self.memory_facts, self.memory_summaries)

    # ---------- v6.41 记忆引擎：检索重排 + 自动抽取（memory_engine） ----------
    @staticmethod
    def _parse_rerank_ids(raw):
        """解析重排结果（v6.62）：优先 JSON（官方 json_object），失败再抠数字。

        返回整数列表（可能为空，由调用方决定兼底）。
        """
        import re as _re
        text = str(raw or '')

        def _seq_from(obj):
            if isinstance(obj, dict):
                seq = obj.get('ids')
                if seq is None:
                    seq = obj.get('id')
            else:
                seq = obj
            if isinstance(seq, (int, float, str)):
                seq = [seq]
            if not isinstance(seq, (list, tuple)):
                return []
            out = []
            for n in seq:
                try:
                    out.append(int(str(n).strip()))
                except (TypeError, ValueError):
                    continue
            return out

        try:
            got = _seq_from(json.loads(text))
            if got:
                return got
        except Exception:
            pass
        try:
            m = _re.search(r'\{.*\}', text, _re.S)
            if m:
                got = _seq_from(json.loads(m.group(0)))
                if got:
                    return got
        except Exception:
            pass
        return [int(n) for n in _re.findall(r'\d+', text)]

    def _rerank_memories(self, query, candidates):
        """LLM 重排：候选记忆 → 选最相关 top-3（复用 deepseek_client）

        ⚠ 2026-11-12 三处更正（外部复核指出，我实测确认）：

        ① **不是「8 选 3」**。原 docstring 这么写，实测候选 1~3 条
           （19 条库 × 78 查询：min=1 中位=1 max=3，其中 71% 只有 1 条）。
           因为 BM25 粗筛的 top-8 已被 search_memory 的闸门砍过一轮。

        ② **候选 ≤1 条时直接返回，不调 LLM**（见方法体开头）。

        ③ **模型弃权时必须返回空列表**。原来写 `picked or candidates[:3]`，
           等于「模型说都不相关也硬塞前三条」⇒ 弃权信号传不到上层，
           上层「空列表 = 不注入」的语义因此永远不触发。

        ④ **请求参数已修**（2026-11-14，三轮实测 29 用例 × 5 档 max_tokens）。

           原先的定性是「`max_tokens=60` 太小，要抬到 800」。**实测证明方向错了**：

               默认思考 · mt=60   ⇒ 27/29 截断，正文 0 字，只拿到 1 条
               默认思考 · mt=800  ⇒ 仍有 1/29 截断（false/f03 推理就要 >800）
               关思考   · mt=60   ⇒ 0 截断，正文 10~15 字

           根因不是上限，是**这个请求没关思考**：思考相关字段全项目由
           `_thinking_fields()` 统一装配，本方法没调它 ⇒ 走 API 默认
           （思考开启 + effort=high）⇒ 推理与正文共享 max_tokens，推理一个人
           就要 100~400 个，60 直接被它吃光。
           抬上限治不好 —— 某些输入的推理长度没有上界。故改为关思考
           （见 `RERANK_THINKING_FIELDS`：这一档任务只是挑编号，不需要推理链）。

           顺带固定温度，但**因果要说准**（2026-11-14 二次更正）：
           「同一候选集两次跑出 13 与 16 条」的直接原因是**思考链采样**，
           不是「没传 temperature」—— 当时开着思考，而官方文档明确
           思考模式下 temperature 不生效（设置不报错，但也不起作用）。

           2×2 实测（关/开思考 × 传/不传温度，5 用例 × 6 次）：
               开思考 传与不传 → 都均 1.2 种结果（温度确实被忽略）
               关思考 传 temp=0 → 均 1.0 种（完全稳定）
               关思考 不传      → 均 1.6 种（50~100%，明显更乱）
           ⇒ 温度是「关思考之后才生效」的必要保险。
           ⛔ 别把 thinking 改回 enabled 而指望温度兜底：一开思考它就静默失效，
              结果重新不确定，而参数类测试仍是绿的。

           ⚠ 修完仍有约 55% 返回空，但那是**真弃权**（正文是 `{"ids": []}`），
             不是截断 —— 模型判断这几条都不相关。设计如此，不是故障。

           ⚠ 质量对照样本不足：候选里确实含正确答案的用例只有 2 条，
             关思考与开思考都是 6/6 全对、零分歧。只能说「未发现退化」，
             **不能**说「关思考不掉质量」。
        """
        # 2026-11-12：候选 ≤1 条时无可重排对象 —— 挑与不挑结果必然相同。
        #   实测 35 次调用里 25 次（71%）是这种情况；78 条查询对比
        #   「跳过」与「不跳过」，注入结果逐条相同（0 条差异）⇒ 零行为变更。
        if not candidates:
            return []
        if len(candidates) <= 1:
            return [candidates[0]['id']]

        try:
            lines = '\n'.join(f'{i + 1}. {c.get("text", "")}' for i, c in enumerate(candidates))
            prompt = (f'用户问：{query}\n候选记忆：\n{lines}\n'
                      f'请选出与问题最相关的 1-3 条（宁缺毋滥，不相关的不选），'
                      f'只输出 JSON（不要其它文字）：{{"ids": [编号, ...]}}，按相关度从高到低。')
            data = json.dumps({'model': self._current_model(),
                               'messages': [{'role': 'user', 'content': prompt}],
                               'max_tokens': RERANK_MAX_TOKENS,
                               'temperature': RERANK_TEMPERATURE,
                               # v6.62：官方结构化输出（提示词里已含“JSON”字样）
                               'response_format': {'type': 'json_object'},
                               # 2026-11-14：必须关思考，否则推理 token 吃满上限、
                               #   正文 0 字（实测 27/29 截断）。理由见常量注释。
                               **RERANK_THINKING_FIELDS}).encode()
            resp = chat_completions(self._current_api_key(), data)
            self._record_api_usage(resp)
            nums = self._parse_rerank_ids(resp['choices'][0]['message'].get('content') or '')
            picked = [candidates[i - 1]['id'] for i in nums if 1 <= i <= len(candidates)]
            # 模型说「都不相关」⇒ 返回空列表（弃权）。
            #   ⛔ 不许写 `picked or candidates[:3]`：那等于替模型做决定，
            #   而且会让上层「空列表 = 不注入」的语义永远收不到信号。
            return picked[:3]
        except Exception as _exc:
            # 异常同弃权：宁可这轮不注入，也不注入未被判断过的记忆。必须留痕。
            _silent_log('_rerank_memories:rerank', _exc)
            return []

    def _maybe_extract_memory(self):
        """低频触发自动抽取：距上次 ≥30 分钟且对话 ≥4 轮"""
        try:
            now = time.time()
            last = getattr(self, '_last_extract_ts', 0)
            if now - last < 1800:
                return
            if len(self.chat_history_msgs) < 4:
                return
            self._last_extract_ts = now
            import threading as _th
            _th.Thread(target=self._extract_worker, daemon=True).start()
        except Exception as _exc:
            _silent_log('_maybe_extract_memory:1282', _exc)   # v6.54

    def _extract_chat(self, messages, max_tokens):
        """抽取用的 LLM 调用（worker 线程，非流式）"""
        try:
            data = json.dumps({'model': self._current_model(),
                               'messages': messages, 'max_tokens': max_tokens,
                               # v6.62：官方结构化输出 —— 抽取提示词里已含“JSON”字样，
                               # 让模型直接吐合法 JSON，不再靠正则抠（抠失败就静默丢记忆）
                               'response_format': {'type': 'json_object'},
                               # 2026-11-08：固定低温。不传会走 API 默认值 ⇒ 同一段对话
                               #   每次抽出不同条目，抽取策略的任何改动都无法验证。
                               #   理由与被测数据见 EXTRACT_TEMPERATURE 常量注释。
                               'temperature': EXTRACT_TEMPERATURE}).encode()
            resp = chat_completions(self._current_api_key(), data)
            self._record_api_usage(resp)
            return resp['choices'][0]['message'].get('content') or ''
        except Exception:
            return ''

    def _write_policy_event(self, dec):
        """把判定为 event 的记忆写进时间线（而不是常驻 facts 池）。

        与 `_extract_worker` 里处理 events 的分支同口径：role 按当前形象、
        emotion 留空（抽取阶段不猜情绪）、affection 记当时值。
        """
        try:
            payload = mwp.event_payload(dec)
            self.memories.add(self.current, payload['type'],
                              payload['title'], payload['detail'],
                              emotion='', affection_at=self._affection_now())
        except Exception as _exc:
            _silent_log('_write_policy_event', _exc)

    def _extract_worker(self):
        """抽取线程：最近对话 → LLM 提炼事实/事件 → 写回 memory.json / memories.json"""
        try:
            recent = list(self.chat_history_msgs[-8:])
            dialogue = '\n'.join(
                f'{"用户" if m.get("role") == "user" else "桌宠"}: {str(m.get("content", ""))[:150]}'
                for m in recent if m.get('content'))
            existing = '；'.join(str(f.get('content', ''))[:60] for f in self.memory_facts[-10:]
                                 if f.get('status', 'active') == 'active')
            result = extract_memories(self._extract_chat, dialogue, existing)
            changed = False
            # v3.7（2026-11-06）：写入边界。facts 是**常驻可检索池** ——
            #   一条一次性的事（今天/第N次/满分）写进去，此后每个相关提问都会把它抬出来。
            #   判据与实测见 memory_write_policy 模块头。
            for f in result.get('facts', []):
                # 容忍模型偶尔把 facts 写成纯字符串（实测风险：整批抽取会因 AttributeError
                # 被外层 except 吃掉，等于这一轮什么都没记住）
                if isinstance(f, str):
                    f = {'content': f, 'importance': 3}
                if not isinstance(f, dict):
                    continue
                content = str(f.get('content', '')).strip()
                if not content:
                    continue
                dec = mwp.classify(content, self.memory_facts)
                mledger.append('write', {
                    'stage': 'extract.facts', 'target': dec['target'],
                    'reason': dec['reason'], 'hits': dec['hits'][:6],
                    'text': dec['text'][:160],
                    'trimmed': [t[:80] for t in (dec.get('trimmed') or [])],
                    'role': self.current,
                })
                if dec.get('trimmed'):
                    content = dec['text']          # 剥掉"助手主张"子句后的文本
                if dec['existing'] is not None:
                    # 同一件事已被记过 → 只累加证据，不新增（库里已有 3 组此类重复）
                    ex = dec['existing']
                    mwp.bump_evidence(ex)
                    self.memory_facts, _msg = remember_fact(
                        self.memory_facts, 'update', content,
                        int(ex.get('importance', 3)), fid=ex.get('id'), role='both')
                    changed = True
                    continue
                if dec['target'] == mwp.TARGET_FACT:
                    self.memory_facts, _msg = remember_fact(
                        self.memory_facts, 'add', content, f.get('importance', 3), role='both')
                    changed = True
                elif dec['target'] == mwp.TARGET_EVENT:
                    self._write_policy_event(dec)
                # drop：不写任何记忆（台账里已有记录，可回溯"为什么没记"）
            for u in result.get('update_facts', []):
                if isinstance(u, str):
                    continue                      # 没有 id 的 update 无意义
                if not isinstance(u, dict):
                    continue
                fid = str(u.get('id', ''))
                content = str(u.get('content', '')).strip()
                if fid and content:
                    # 更新也过一遍边界：只剥"助手主张"子句，不改目标层
                    #   （已有 id 说明用户/模型认定这是同一件事，否决更新会丢信息）
                    _dec = mwp.classify(content, None)
                    if _dec.get('trimmed'):
                        content = _dec['text']
                        mledger.append('write', {
                            'stage': 'extract.update', 'target': 'fact_keep',
                            'reason': _dec['reason'], 'text': content[:160],
                            'trimmed': [t[:80] for t in _dec['trimmed']],
                            'role': self.current,
                        })
                    self.memory_facts, _msg = remember_fact(
                        self.memory_facts, 'update', content, fid=fid, role='both')
                    changed = True
            if changed:
                self._save_memory()
            for e in result.get('events', []):
                if isinstance(e, str):
                    e = {'title': e, 'detail': ''}
                if not isinstance(e, dict):
                    continue
                title = str(e.get('title', '')).strip()
                if title:
                    try:
                        _emo = e.get('emotion')
                        _emo = _emo.strip()[:20] if isinstance(_emo, str) else ''
                        self.memories.add(self.current, 'event', title,
                                          str(e.get('detail', ''))[:200],
                                          emotion=_emo,
                                          affection_at=self._affection_now())
                    except Exception as _exc:
                        _silent_log('_extract_worker:1328', _exc)   # v6.54
        except Exception as _exc:
            _silent_log('_extract_worker:1330', _exc)   # v6.54

    def _remember_fact(self, action, content='', importance=3, fid='', role='both'):
        """memorize 工具处理（数据逻辑拆至 memory_store.remember_fact，此处持有状态+落盘）"""
        self.memory_facts, msg = remember_fact(
            self.memory_facts, action, content, importance, fid, role)
        self._save_memory()
        return msg

    def _open_memory_starmap(self):
        """打开记忆星图窗口（只读可视化；不改任何记忆文件）"""
        try:
            from PySide6.QtWidgets import QDialog, QVBoxLayout, QHBoxLayout, QPushButton
            import memory_starmap as sms
            stars, dead, raw = sms.load_stars()
            dlg = QDialog(self)
            dlg.setWindowTitle('记忆星图')
            dlg.resize(1280, 820)
            lay = QVBoxLayout(dlg)
            lay.setContentsMargins(0, 0, 0, 0)
            view = sms.MemoryStarMap(dlg, stars=stars, dead=dead, raw_events=raw)
            lay.addWidget(view, 1)
            bar = QHBoxLayout()
            bar.setContentsMargins(12, 6, 12, 10)
            tip = QPushButton('拖动平移 · 滚轮缩放 · 点星钉住详情 · R 复位')
            tip.setFlat(True)
            btn = QPushButton('复位视图')
            btn.clicked.connect(view.reset_view)
            bar.addWidget(tip, 1)
            bar.addWidget(btn)
            lay.addLayout(bar)
            dlg.exec()
        except Exception as _exc:
            _silent_log('_open_memory_starmap', _exc)
            try:
                self._notify('记忆星图打开失败：%s' % _exc, ms=4000)
            except Exception as _exc2:
                _silent_log('_open_memory_starmap:notify', _exc2)

    def _memory_block(self):
        """生成注入 system prompt 的记忆块

        v3.2：先出 L0 人格卡（独立预算，身份事实永不被挤出），
              再用普通记忆块（已排除 L0 用掉的那些，避免同一条占两份预算）。
        """
        try:
            l0, used_objs = build_l0_block(self.memory_facts, self.current)
        except Exception as _exc:
            _silent_log('_memory_block:l0', _exc)
            l0, used_objs = '', []
        # 按**对象身份**剔除，不按 id 字段：memory.json 有 3 组重复 id，
        #   按 id 剔会连带删掉同 id 的另一条事实（审核实测真丢 2~3 条）。
        used_ref = {id(f) for f in used_objs}
        rest_facts = [f for f in self.memory_facts if id(f) not in used_ref] \
            if used_ref else self.memory_facts
        rest = build_memory_block(rest_facts, self.memory_summaries, self.current)
        if l0 and rest:
            return ('【身份与核心记忆（每次都注入，不随预算淘汰）】\n%s\n\n'
                    '【其余长期记忆】\n%s' % (l0, rest))
        if l0:
            return '【身份与核心记忆（每次都注入，不随预算淘汰）】\n%s' % l0
        return rest

    def _summarize_old(self):
        """旧消息滚动摘要：chat_history_msgs 超 20 条时，最旧 10 条压成摘要"""
        if len(self.chat_history_msgs) <= 20 or not self.ai_enabled:
            return
        try:
            old = self.chat_history_msgs[:10]
            texts = []
            for m in old:
                c = (m.get('content') or '').strip()
                if c and not c.startswith('（'):
                    texts.append(f'{"用户" if m.get("role") == "user" else "桌宠"}: {c[:100]}')
            if not texts:
                self.chat_history_msgs = self.chat_history_msgs[10:]
                return
            # 复用抽取用的 LLM 调用：模型与接口地址均取自模型档案。
            # 原实现裸写 URL 并引用了本作用域不存在的 cur_model，抛出的 NameError
            # 被下方 except 吞掉 → 摘要从不生成、最旧 10 条从不裁剪。
            summary = (self._extract_chat(
                [{'role': 'user',
                  'content': f'把下面的对话压缩成 1-2 句中文摘要（≤120字），只留关键信息：\n' + '\n'.join(texts[-8:])}],
                200) or '').strip()
            if summary:
                self.memory_summaries.append({'content': summary, 'time': __import__('datetime').datetime.now().isoformat(timespec='seconds')})
                if len(self.memory_summaries) > 6:
                    self.memory_summaries = self.memory_summaries[-6:]
                self._save_memory()
            self.chat_history_msgs = self.chat_history_msgs[10:]
        except Exception as exc:
            # ⭐ 风险 1 后续：这里含**模型调用 ＋ 记忆落盘** ✗ —— 失败至少要在**日志**留痕 ✓
            #    （不做弹窗：自动摘要失败频度可能高 ✓ 且用户无可操作性 ✓）
            _silent_log('_summarize_old', exc)

    def _request_confirm(self, message):
        """跨线程请求用户确认（主线程弹窗），返回 True/False"""
        import threading
        evt = threading.Event()
        result = {'ok': False}
        def ask():
            try:
                from PySide6.QtWidgets import QMessageBox
                is_en = getattr(self, 'language', 'zh') == 'en'
                box = QMessageBox(self)
                box.setWindowTitle(self._t('dlg_confirm'))
                box.setIcon(QMessageBox.Warning)
                box.setText(message)
                box.setStandardButtons(QMessageBox.Yes | QMessageBox.No)
                box.setDefaultButton(QMessageBox.No)
                box.button(QMessageBox.Yes).setText(self._t('allow'))
                box.button(QMessageBox.No).setText(self._t('deny'))
                result['ok'] = (box.exec() == QMessageBox.Yes)
            except Exception:
                result['ok'] = False
            evt.set()
        self.confirm_signal.emit(ask)
        # ⭐ A9（D2-2）：⭐ **不得长挂** ✗ —— 界面被遮挡/无可窗口/主线程忙时，
        #    旧实现要卡满 120 秒 ✗（用户视角＝程序死了 ✗）。
        #    现：budget 可配（默认 30s ✓）；⭐ 超时**明说**并按「不确认」处理 ✗ 不静默挂住 ✓。
        budget = 30.0
        try:
            budget = float((getattr(self, 'config', {}) or {}).get('confirm_timeout_s') or 30)
        except Exception as _e:
            _silent_log('_request_confirm.budget', _e)
        got = evt.wait(timeout=budget)
        if not got:
            # ⭐ 超时**必须留痕**（日志 ✓）＋ **对用户可见**（状态条 ✓）✗ 不静默 ✓
            # ⭐ 直接落痕 ✗ 不再套 try（我上一版这里是 `except: pass` ✗
            #    —— 在"给失败留痕"的代码里写静默 pass ✓ 被对方护栏当场抓出 ✓）
            _silent_log('_request_confirm.timeout', RuntimeError(
                '确认框 %.0fs 未回应 → 按「不确认」处理' % budget))
            try:
                self._notify(self._t('confirm_timeout_note') % {'s': int(budget)}, ms=8000)
            except Exception as _e:
                _silent_log('_request_confirm.notify', _e)
            return False
        return result['ok']

    # ============ 记忆管理 UI（v6.12） ============
    def _show_memory(self):
        """查看长期记忆（显示到聊天面板）"""
        active = [f for f in self.memory_facts if f.get('status') == 'active']
        if not active:
            self._notify('🧠 还没有长期记忆。对话中告诉我你的偏好/重要信息，我会自动记住')
            return
        active.sort(key=lambda x: -x.get('importance', 3))
        lines = [f'🧠 长期记忆（{len(active)} 条）：']
        for f in active:
            lines.append(f'  ★{f.get("importance", 3)} {f.get("content", "")}')
        self._append_chat('桌宠', '\n'.join(lines))

    def _delete_memory_dialog(self):
        """弹窗选择要删除的记忆"""
        active = [f for f in self.memory_facts if f.get('status') == 'active']
        if not active:
            self._notify('🧠 还没有长期记忆可删除')
            return
        items = [f.get('content', '')[:40] for f in active]
        from PySide6.QtWidgets import QInputDialog
        text, ok = QInputDialog.getItem(self, '删除记忆', '选择要遗忘的记忆：', items, 0, False)
        if ok and text:
            for f in active:
                if f.get('content', '')[:40] == text:
                    self._remember_fact('delete', fid=f.get('id', ''))
                    self._notify(f'🗑 已遗忘：{f.get("content", "")}')
                    return

    def _clear_memory_confirm(self):
        """确认后清空全部记忆"""
        active = [f for f in self.memory_facts if f.get('status') == 'active']
        if not active:
            self._notify('🧠 没有需要清空的记忆' if getattr(self, 'language', 'zh') != 'en' else '🧠 No memory to clear')
            return
        from PySide6.QtWidgets import QMessageBox
        is_en = getattr(self, 'language', 'zh') == 'en'
        box = QMessageBox(self)
        box.setWindowTitle(self._t('dlg_clear_mem'))
        box.setIcon(QMessageBox.Warning)
        box.setText(f'确定清空全部 {len(active)} 条长期记忆吗？\n清空后桌宠将不再记得这些信息' if not is_en else f'Clear all {len(active)} memories?\nThe pet will forget this information')
        box.setStandardButtons(QMessageBox.Yes | QMessageBox.No)
        box.setDefaultButton(QMessageBox.No)
        box.button(QMessageBox.Yes).setText('清空' if not is_en else 'Clear')
        box.button(QMessageBox.No).setText('取消' if not is_en else 'Cancel')
        if box.exec() == QMessageBox.Yes:
            for f in active:
                self._remember_fact('delete', fid=f.get('id', ''))
            self._save_memory()
            self._notify('🧹 长期记忆已全部清空' if not is_en else '🧹 All memories cleared')

    # ============ 全局快捷键（v6.12，Ctrl+Alt+P 呼出） ============
    def _tray_allowed(self):
        """该不该真的建托盘图标（2026-11-01，按 评审-164 §五.3 的建议）

        ⛔ 为什么需要（WX 给的实测，我复核同意）：
           · 测试里 `PetWidget()` 构造点 85 处、分布 60 个文件
           · 每个实例都建一个 QSystemTrayIcon
           · 全量实跑出现 `QSystemTrayIcon::setVisible: No Icon set` 警告
             ⇒ 确实有实例走到托盘路径
           · 这次 0 failed 是「**没炸**」，不是「**没代价**」

        判据与 `_lost_timer_allowed` 同形（一行、不写第二份）：
          · `PET_TRAY=0` → 不建
          · 平台是 offscreen（pytest 用）→ 不建
          · 其余（真实桌面前台）→ 建

        ⚠ 真实桌面下托盘是「窗口失联后唯一入口」，绝不能在正式环境关掉。
        """
        try:
            _env = os.environ.get('PET_TRAY', '').strip()
            if _env == '1':
                return True         # 强制开（测试要验托盘时用这个，不手设 p.tray）
            if _env == '0':
                return False        # 强制关
            _app = QApplication.instance()
            if _app is not None and str(_app.platformName()).lower() == 'offscreen':
                return False
        except Exception as _exc:
            _silent_log('_tray_allowed', _exc)
        return True

    def _lost_timer_allowed(self):
        """周期自检该不该真的跑起来（2026-11-01）

        ⛔ 为什么需要这个开关（实测，不是拍脑袋）：
           建 25 个 PetWidget（≈全量测试的实例量），把其中一个挪到屏幕外，
           等 6.5 秒后它被自动挪回 (180,120)。
           ⇒ 全量跑 30 分钟时，前面测试的实例定时器会陆续触发，
             把后面测试正在断言的窗口位置改掉。
           我这轮两次「单跑绿、全量红」都是这个原因。

        判据（2026-11-01 补全：原 docstring 只写了 '0'，实际代码也支持 '1'
              —— 评审-165 §二 指出的文档漂移，同 311 那个「docstring 写 Ctrl+Alt+S、
              实际 0x44」是一类）：
          · 环境变量 `PET_LOST_TIMER=1` → **强制开**（复核「定时器会挪窗口」时用）
          · 环境变量 `PET_LOST_TIMER=0` → 强制关（调试/测试用）
          · 未设 → 看平台：offscreen（pytest 用）关，真实桌面前台开

        注意：`_check_lost()` 本身照常可手动调用，只是**周期触发**不在离屏环境跑。
        """
        try:
            _env = os.environ.get('PET_LOST_TIMER', '').strip()
            if _env == '1':
                return True         # 强制开（复核「定时器会挪窗口」时用）
            if _env == '0':
                return False        # 强制关
            _app = QApplication.instance()
            if _app is not None and str(_app.platformName()).lower() == 'offscreen':
                return False
        except Exception as _exc:
            _silent_log('_lost_timer_allowed', _exc)
        return True

    def _check_lost(self):
        """周期自检：窗口跑到屏幕外就拉回（2026-11-01）

        为什么还要这一步：拖拽钳制管住「用户拖」，但拔掉副屏、改分辨率、
        某些远程桌面切换也会让窗口落在屏幕外 —— 这些不是拖出来的，得靠自检兜。
        """
        try:
            if not self.isVisible():
                return False          # 用户主动最小化到托盘：别把他叫回来
            if getattr(self, 'dragging', False):
                return False          # 正在拖：别跟用户抢
            return self._rescue_if_lost('periodic')
        except Exception as _exc:
            _silent_log('_check_lost', _exc)
            return False

    def _on_rescue_hotkey(self):
        """全局热键 Ctrl+Alt+H：把桌宠拉回屏幕（救命用）"""
        return self.rescue_pet()

    def _on_global_hotkey(self):
        """全局热键回调：唤出桌宠 + 打开聊天面板"""
        self.show()
        self.raise_()
        self.activateWindow()
        if not self.chat_panel.isVisible():
            self.toggle_chat_panel()
        self.chat_input.setFocus()

    # ============ TODO 待办清单（v6.17） ============
    def _load_todos(self):
        """加载 todos.json"""
        try:
            import json as _j
            if os.path.exists(TODO_PATH):
                self.todos = _j.load(open(TODO_PATH, encoding='utf-8'))
            else:
                self.todos = []
        except Exception:
            self.todos = []

    def _save_todos(self, from_panel=False):
        """存盘。from_panel=True 表示这次存盘是面板自己发起的（不再回刷面板）。

        2026-10-21 补（P2，Owner 2026-10-21「你开始修吧」批准）：
            原先只有面板自己的按钮会 refresh，AI 走 `_manage_todo` 改完只存盘、
            不刷新 ⇒ 面板开着时用户看到的是旧列表（数据对、显示过期）。
            刷新放在本方法这一个出口：add / done / remove 三条路最后都走它，
            一处覆盖全部，以后新增分支也不用再补。
        """
        try:
            self._atomic_write_json(TODO_PATH, self.todos)
        except Exception as exc:
            # ⭐ 风险 1 后续：待办是**用户数据** ✗ —— 写盘失败**不得静默** ✗
            #    （静默吞掉 = 用户以为存上了、其实丢了 ✗）
            _silent_log('_save_todos', exc)
            try:
                self._notify('⚠ 待办保存失败：%s' % type(exc).__name__)
            except Exception as _e2:
                _silent_log('_save_todos.notify', _e2)
        if not from_panel:
            self._sync_todo_panel()

    def _sync_todo_panel(self):
        """把常驻待办面板拉到最新（外部改了 todos 之后调用）。

        ⛔ 防重入必须有：面板 refresh() 给老数据补 id 时会回调 _save_todos，
        回头又进本方法 ⇒ 没有闸门就会来回触发（实测能停，但多存一次盘、
        多发一次信号，靠"数据恰好已补过 id"停下，属于偶然而非设计）。
        """
        if getattr(self, '_todo_syncing', False):
            return
        panel = getattr(self, '_todo_panel', None)
        shell = getattr(self, '_main_area', None)
        if panel is None and shell is None:
            return
        self._todo_syncing = True
        try:
            if panel is not None:
                panel.refresh()
            # 2026-10-25 B 方案：待办面板现在活在主区里，同样要跟着 todos 走
            if shell is not None and self._main_area_alive(shell):
                shell.refresh_panel('todo')
        except RuntimeError as exc:
            # 面板已随对话框销毁（Qt 对象没了），不是数据问题，留痕即可
            _silent_log('_sync_todo_panel', exc)
        finally:
            self._todo_syncing = False

    @staticmethod
    def _main_area_alive(shell):
        """主区控件还在不在（Qt 对象可能已随窗口销毁）"""
        try:
            from shiboken6 import isValid
            return bool(isValid(shell))
        except Exception as _exc:
            # 落痕：静默护栏不许 except 里只 return 一个默认值（tests/test_silent_guard.py）
            _silent_log('_main_area_alive', _exc)
            return False

    def _todo_block(self):
        """生成注入 prompt 的待办清单块（拆至 prompt_builder.build_todo_block）"""
        return build_todo_block(self.todos)

    def _manage_todo(self, action, text='', tid=''):
        """待办操作：add/list/done/remove"""
        import datetime
        now = datetime.datetime.now().strftime('%m-%d %H:%M')
        action = (action or 'list').lower()
        if action == 'add':
            if not text.strip():
                return '内容为空'
            self.todos.append({'id': self._new_todo_id(),
                               'text': text.strip(), 'done': False, 'created': now})
            self._save_todos()
            return f'已加入待办：{text.strip()}（当前 {len(self.todos)} 项）'
        if action == 'list':
            if not self.todos:
                return '当前没有待办事项'
            return '\n'.join(f'{"✅" if t.get("done") else "⬜"} {t.get("text", "")}' for t in self.todos)
        if action == 'done':
            t = self._find_todo(self.todos, tid, text)
            if t is None:
                return '未找到对应待办'
            t['done'] = True
            self._save_todos()
            return f'已完成：{t.get("text", "")}'
        if action == 'remove':
            t = self._find_todo(self.todos, tid, text)
            if t is None:
                return '未找到对应待办'
            self.todos.remove(t)
            self._save_todos()
            return f'已删除待办：{t.get("text", "")}'
        return '未知操作（add/list/done/remove）'

    @staticmethod
    def _new_todo_id():
        """生成待办 id。

        2026-10-21 补：原来只用毫秒戳，同一毫秒连加两条会撞号 ⇒ 按 id 定位
        会命中先出现的那条（静默改错条目）。加自增序号后同毫秒也不撞。
        """
        import datetime
        import itertools
        if not hasattr(PetWidget, '_todo_id_counter'):
            PetWidget._todo_id_counter = itertools.count(1)
        return 't%d_%d' % (int(datetime.datetime.now().timestamp() * 1000),
                           next(PetWidget._todo_id_counter))

    @staticmethod
    def _find_todo(todos, tid, text=''):
        """按 id 或文字定位一条待办，找不到返回 None。

        定位顺序写死为 ① id 精确 ② 文字完整相等 ③ 文字子串（取第一条）。
        ⛔ 顺序不能倒：子串放最前会「传『写』就命中第一条含『写』的」，
        用户以为改的是 A、实际改的是 B，而且不报错。
        """
        if tid:
            for t in todos:
                if t.get('id') == tid:
                    return t
        text = (text or '').strip()
        if not text:
            return None
        for t in todos:
            if t.get('text', '') == text:
                return t
        for t in todos:
            if text in t.get('text', ''):
                return t
        return None

    # ============ 3.0 主区：便签长文（B 方案，2026-10-25）============

    def _make_note_panel(self, host):
        """造主区「便签长文」面板。

        为什么需要它：侧栏便签页签只有 186px 宽，写长文等于在夹缝里打字。
        为什么放在这里定义、而不是塞进 _register_builtin_panels：
           那个函数只做注册（判据 3 有测试锁着，里面不许出现面板装配代码）。
        """
        from note_panel import NotePanel
        T = self._t
        return NotePanel(
            host._main_area_note_list,
            host._main_area_note_save,
            host._main_area_note_add,
            title_cb=host._main_area_note_title,      # 2026-10-29：标题可自己取
            del_cb=host._main_area_note_del,          # 2026-10-29：便签可删
            labels={
                'title': T('main_note'), 'hint': T('main_note_hint'),
                'new': T('main_note_new'), 'empty': T('main_note_empty'),
                'chars': T('main_note_chars'),
                'title_hint': T('main_note_title_hint'), 'del': T('main_note_del'),
                'del_title': T('main_note_del_title'),
                'del_confirm': T('main_note_del_confirm'),
                'unnamed': T('main_note_unnamed'),
            })

    def _make_stats_panel(self, host):
        """造主区「用量分析」面板。

        为什么是包一层：stats_ui.UsageStatsDialog 已有 18 个方法、三张图表、
        缓存/峰谷/时段/模型分析；重写等于造第二个副本（本项目反复记过的毛病）。
        stats_panel.StatsPanel 只负责「变成可嵌控件 + 套滚动 + 藏关闭钮」。
        """
        from stats_panel import StatsPanel
        return StatsPanel(host)

    def _main_area_note_list(self):
        """主区便签用的清单 —— 与侧栏是**同一份**数据（侧栏页签里的 note 页签）。

        ⛔ 不另存一份：侧栏便签与主区便签必须是同一条，否则又是"两个副本各自为政"。
        """
        try:
            return self.side_panel.note_tabs()
        except Exception as _exc:
            _silent_log('_main_area_note_list', _exc)
            return []

    def _main_area_note_save(self, note_id, text):
        """主区改完便签 → 写回侧栏那份页签（并落盘）"""
        try:
            return self.side_panel.set_note_text(note_id, text)
        except Exception as _exc:
            _silent_log('_main_area_note_save', _exc)
            return False

    def _main_area_note_add(self):
        """主区新建便签 → 建在侧栏页签里（返回新 id）"""
        try:
            tab = self.side_panel.add_tab('note')
            return (tab or {}).get('id')
        except Exception as _exc:
            _silent_log('_main_area_note_add', _exc)
            return None

    def _main_area_note_title(self, note_id, title):
        """主区改便签标题 → 写回侧栏那一份（2026-10-29 Owner：「标题他怎么不能自己取」）

        传空字符串 = 清掉标题，回到「用正文第一行当名字」——侧栏与主区都靠这个兜底。
        """
        try:
            return self.side_panel.set_note_title(note_id, title)
        except Exception as _exc:
            _silent_log('_main_area_note_title', _exc)
            return False

    def _main_area_note_del(self, note_id):
        """主区删便签 → 删侧栏那一份（2026-10-29 Owner：「新增便签之后不能自由删除」）

        ⛔ 删的是便签，不是页签本体之外的东西；side_panel.remove_note 只认 kind=='note'。
        """
        try:
            return self.side_panel.remove_note(note_id)
        except Exception as _exc:
            _silent_log('_main_area_note_del', _exc)
            return False

    # ============ 3.0 主区（批 2）============
    def _register_builtin_panels(self):
        """把已实现的面板注册到 panel_registry（幂等：重复调用不报错）。

        ⛔ 判据 3：这里只做**注册**。加新面板时在本函数后面加一句 register_panel
           即可，_open_main_area 与 PanelShell 都不用动。
        """
        try:
            import panel_registry as _pr
        except Exception as _exc:
            _silent_log('_register_builtin_panels:import', _exc)
            return 0
        n = 0
        try:
            from todo_panel import TodoPanel as _TP
            T = self._t
            labels = {
                'status': T('todo_status'), 'content': T('mem_content'),
                'time': T('todo_time'), 'placeholder': T('todo_placeholder'),
                'add': T('todo_add'), 'done': T('todo_done'),
                'del': T('todo_del'), 'clear': T('todo_clear_done'),
            }

            def _make_todo(host, _labels=labels, _TP=_TP):
                return _TP(host.todos, lambda: host._save_todos(from_panel=True),
                           labels=_labels)

            _pr.register_panel('todo', T('todo_menu'), _make_todo,
                               order=10, hint='待办清单（点条目可切换完成）', replace=True)
            n += 1
        except Exception as _exc:
            # ⚠ 两个面板**各自独立** try（评审-098 §五，2026-10-22）：
            #   原先共用一个 try 且标签写死 ':todo' —— 状态面板失败会被记成待办面板失败，
            #   排查时被引到错模块。拆开后谁失败谁留痕，互不牵连。
            _silent_log('_register_builtin_panels:todo', _exc)
        try:
            # 2026-10-25 B 方案：主区只装「侧栏装不下的」。
            # 状态面板不再注册进主区 —— 它就是侧栏「◎ 状态」页的复制品
            # （status_panel.py 自己写着「与侧栏口径必须一致」），装进 720×480 也没有
            # 任何新信息，这正是 Owner 说的「内容有些鸡肋」。状态页在侧栏照旧可用。
            T2 = self._t
            _pr.register_panel('note', T2('main_note'), self._make_note_panel,
                               order=20, hint=T2('main_note_hint'), replace=True)
            n += 1
        except Exception as _exc:
            _silent_log('_register_builtin_panels:note', _exc)
        try:
            # 2026-10-29（Owner：「感觉现在内容有点少」→ 选「用量分析」）：
            # 判据仍是「侧栏 186px 装不下」—— 三张图表 + 按天表格，侧栏根本放不下。
            # 包装层见 stats_panel.py（把现有 UsageStatsDialog 嵌进来，不重写一份）。
            T3 = self._t
            _pr.register_panel('stats', T3('main_stats'), self._make_stats_panel,
                               order=30, hint=T3('main_stats_hint'), replace=True)
            n += 1
        except Exception as _exc:
            _silent_log('_register_builtin_panels:stats', _exc)
        try:
            # 2026-10-31（Owner：「主区的东西太少了」→ 选「星图 + 概览卡」）：
            # 星图天生要大画布，侧栏 186px 绝对放不下 —— 与「只装侧栏放不下的东西」判据一致。
            # ⛔ 独立弹窗入口（_open_memory_starmap）不删：两个入口共用同一控件。
            import memory_starmap as _sms
            import starmap_panel as _smp
            T4 = self._t

            def _make_starmap(host, _p=_smp):
                # v3.6（2026-11-06）：星图原先完全不看 role ⇒ 换形象/模型后主区记忆不变。
                #   现在由面板自己读 host.current，并在顶部给出「当前 / 全部」切换器。
                return _p.StarmapPanel(host)

            _pr.register_panel('starmap', T4('main_starmap'), _make_starmap,
                               order=40, hint=T4('main_starmap_hint'), replace=True)
            n += 1
        except Exception as _exc:
            _silent_log('_register_builtin_panels:starmap', _exc)
        return n

    def _main_area_overview(self):
        """主区左栏概览卡：4 项状态摘要（全部就地读，不新建任何数据）

        每项独立 try —— 一个数据源坏了只少一行，不能让整张卡消失。
        取不到的值**不编**：直接不出现在返回列表里（宁可少一行，不给假数字）。
        """
        rows = []
        # 关系
        try:
            _s = self.affection.snapshot(self.current)
            rows.append(('关系', '%s · 好感 %s' % (_s.get('stage'), _s.get('affection'))))
        except Exception as _exc:
            _silent_log('_main_area_overview:affection', _exc)
        # 记忆（事件侧只数真回忆，判据与注入侧同一套）
        try:
            items = self.memories.all(self.current) if self.memories else []
            real = [m for m in items
                    if not is_recomputable_notice(m.get('title', ''), m.get('detail', ''))]
            rows.append(('记忆', '%d 条回忆' % len(real)))
        except Exception as _exc:
            _silent_log('_main_area_overview:memory', _exc)
        # 今天花费
        try:
            _td = self.api_stats.today
            rows.append(('今天', '¥%.4f · %d 次'
                         % (float(_td.get('cost') or 0), int(_td.get('count') or 0))))
        except Exception as _exc:
            _silent_log('_main_area_overview:stats', _exc)
        # 待办
        try:
            _t = self.todos or []
            rows.append(('待办', '%d 条未完成' % sum(1 for x in _t if not x.get('done'))))
        except Exception as _exc:
            _silent_log('_main_area_overview:todos', _exc)
        return rows

    def _open_main_area(self):
        """打开主区容器（可选入口，不点永远不会出现）。

        判据 2 的落点：默认启动仍是现有桌宠；本窗口只有主动点进来才有。
        关掉只是 hide，不销毁数据、不影响桌宠。
        """
        from shiboken6 import isValid
        dlg = getattr(self, '_main_area', None)
        if dlg is not None and isValid(dlg):
            dlg.show()
            dlg.raise_()
            dlg.activateWindow()
            # 关着这段时间数据可能变了（AI 改过 todos、侧栏改过便签）→ 重开先刷一遍
            try:
                dlg.refresh_all()
            except Exception as _exc:
                _silent_log('_open_main_area:refresh', _exc)
            return dlg
        self._register_builtin_panels()
        try:
            from panel_shell import PanelShell
            _sz, _mx = self._read_main_area_geom()
            w = PanelShell(self, parent=None, labels={
                'title': self._t('main_area'),
                'hint': self._t('main_area_hint'),
                'empty': self._t('main_area_empty'),
            }, size_cb=self._main_area_size_cb,
                initial_size=_sz, initial_maximized=_mx,
                overview_cb=self._main_area_overview)
        except Exception as _exc:
            _silent_log('_open_main_area:build', _exc, user_facing=True)
            return None
        self._main_area = w
        w.show()
        return w

    def _read_main_area_geom(self):
        """读上次的主区尺寸（2026-10-29 Owner 选「做成可调大小」）。

        返回 (size 或 None, maximized)。⛔ 读不出来就返回 (None, False)，
        让 PanelShell 用自己的 DEFAULT_SIZE —— 手改坏的 config 不该让主区打不开。
        """
        try:
            with open(CONFIG_PATH, encoding='utf-8') as _f:
                _cfg = json.load(_f) or {}
        except Exception as _exc:
            _silent_log('_read_main_area_geom', _exc)
            return None, False
        _sz = _cfg.get('main_area_size')
        _mx = bool(_cfg.get('main_area_maximized'))
        if isinstance(_sz, (list, tuple)) and len(_sz) == 2:
            return (list(_sz), _mx)
        return None, False

    def _main_area_size_cb(self, w, h, maximized):
        """主区尺寸变了 → 落盘（PanelShell 已做 800ms 防抖，这里直接写）。"""
        try:
            self._save_cfg_value('main_area_size', [int(w), int(h)])
            # 最大化标志单独存：只存尺寸的话，最大化后重开会变成一个
            # 「占满屏但还是普通窗口」的东西（边框在屏外）
            self._save_cfg_value('main_area_maximized', bool(maximized))
        except Exception as _exc:
            _silent_log('_main_area_size_cb', _exc)

    def _make_main_area_button(self, parent):
        """造「主区」入口按钮（并入输入行，2026-10-25 B 方案）

        Owner 原话：「主区位置可以调整一下，不然单独占一行太浪费了」。
        原先它独占 chat_layout 的一整行（22px，约聊天面板 9% 的高度），行里只有一个靠右
        按钮；现在做成 30×30 图标钮，与 🎤/📎 同一行 —— 不新增任何高度。

        ⛔ 仍不塞进 SidePanel 内部布局：那要改它的表头行，牵动页签排布。
        """
        from PySide6.QtWidgets import QPushButton
        b = QPushButton('🗂', parent)
        b.setFixedSize(30, 30)
        b.setCursor(Qt.PointingHandCursor)
        b.setToolTip('%s\n%s' % (self._t('main_area'), self._t('main_area_hint')))
        self._set_themed_qss(b, lambda: (
            'QPushButton{background:%s;color:%s;border:none;border-radius:6px;font-size:13px;}'
            'QPushButton:hover{background:%s;}'
            % (self._tk('ui_popup_btn_bg'), self._tk('ui_text_soft'), self._tk('ui_popup_btn_hover'))))
        b.clicked.connect(self._open_main_area)
        self._main_area_btn = b
        return b

    def _open_todo_manager(self):
        """待办管理入口 —— 2026-10-25 B 方案：不再是独立弹窗，改指主区的「待办」页

        原先它是 540×420 独立窗（非模态），和主区并存 ⇒ 同一份 todos 两个入口、
        两个面板实例：一处的勾选另一处不跟，刷新也各刷各的。现在统一收进主区。

        · 设置菜单「📋 待办管理」仍走这里（旧入口不毁）
        · _todo_panel / _todo_dlg 不再由宿主创建；_sync_todo_panel 仍兼容旧属性，
          并额外刷主区那个 todo 页
        """
        w = self._open_main_area()
        if w is None:
            return None
        try:
            w.show_panel('todo')
        except Exception as _exc:
            _silent_log('_open_todo_manager:show', _exc)
        return w

    # ============ AI 状态预判（v6.19） ============
    @staticmethod
    def _guess_status(text):
        """按用户消息关键词预判 AI 状态（拆至 prompt_builder.guess_status）"""
        return guess_status(text)

    def _web_search(self, query):
        """联网搜索：走 DeepSeek 官方 Search API

        2026-10-19 从 Tavily 换成 DeepSeek 官方（Owner 批准，方案 A）：
          · 复用已有的 DeepSeek Key —— 用户不用再单独注册 Tavily
          · 与模型无关：搜索是本地发 HTTP，不是让模型调用内置工具
        2026-11-13 复核后更正两处：
          · 原注释「内置 web_search 只在 deepseek-v4-pro 生效」**不再成立** ——
            官方指南明确写用 deepseek-flash，内置工具在 Flash 上也生效。
            但结论仍是「本地发 HTTP」：可控（能设条数/筛分数）、成本透明、
            且服务端内置工具会接管 max_tokens 等参数。
          · 原注释「官方 QPS 仅 5」与官方文档（Search 100 / Fetch 25）不符。
            实测 40 并发全部 200（约 57 QPS）⇒ 200ms 强制间隔严了约 20 倍。
            现按配置 search_gap_ms（默认 50ms）节流，仍留余量。

        可调参数（设置 → 联网 里改）：search_count / search_need_content /
        search_min_rerank / search_gap_ms。
        """
        import time as _time

        key = (self._api_key_for_field('deepseek_api_key') or '').strip()
        if not key:
            return ('（联网搜索需要 DeepSeek API Key：请在 设置 里填写。'
                    '搜索复用这把 Key，不需要另外注册其他搜索服务）')

        # 节流：按配置的间隔（默认 50ms），不再写死 200ms
        try:
            gap = max(0, min(2000, int(getattr(self, 'search_gap_ms', 50)))) / 1000.0
        except Exception as exc:
            _silent_log('_web_search.gap', exc)
            gap = 0.05
        now = _time.monotonic()
        last = getattr(self, '_last_search_ts', 0.0)
        if gap > 0 and 0 <= now - last < gap:
            _time.sleep(gap - (now - last))
        self._last_search_ts = _time.monotonic()

        try:
            import deepseek_tools as _dt
        except Exception as _exc:
            _silent_log('_web_search.import', _exc)
            return '（搜索失败：缺少 deepseek_tools 模块）'

        try:
            count = int(getattr(self, 'search_count', 5) or 5)
        except Exception as exc:
            _silent_log('_web_search.count', exc)
            count = 5
        need_content = bool(getattr(self, 'search_need_content', False))
        try:
            min_rr = float(getattr(self, 'search_min_rerank', 1.5))
        except Exception as exc:
            _silent_log('_web_search.min_rerank', exc)
            min_rr = 1.5

        try:
            results, err = _dt.search(query, count=count, need_content=need_content,
                                     min_rerank=(min_rr if min_rr > 0 else None),
                                     key=key, timeout=20)
        except Exception as _exc:
            _silent_log('_web_search.call', _exc)
            return '（搜索失败：%s）' % str(_exc)[:120]
        if err:
            return '（搜索失败：%s）' % err
        # results 已由 _dt.search 返回（含 min_rerank 过滤）
        if not results:
            return '（搜索无结果）'

        out = []
        show_n = max(1, min(20, count))      # 只给模型看前 count 条（多的留在结果里）
        for r in results[:show_n]:
            title = (r.get('title') or '').strip()
            url = (r.get('url') or '').strip()
            # summary（约 600-800 字）比 snippet（约 100 字）信息量大；截断控制 token
            body = (r.get('summary') or r.get('snippet') or '').strip()
            body = ' '.join(body.split())      # 压掉原网页里的换行，避免输出格式错乱
            meta = ' · '.join(x for x in ((r.get('site_name') or '').strip(),
                                          (r.get('date') or '')[:10],
                                          ('权威 %s' % r.get('authority')
                                           if r.get('authority') not in (None, -1) else ''),
                                          ('%.2f' % float(r.get('rerank_score') or 0)
                                           if r.get('rerank_score') is not None else '')) if x)
            head = '- %s' % title + ('（%s）' % meta if meta else '')
            out.append('%s\n  %s\n  %s' % (head, url, body[:300]))
        return '\n'.join(out)

    # ---------- AI 自我管理（阶段1+2：改配置/读自己代码） ----------
    CONFIG_WHITELIST = ('personality', 'reply_style', 'max_tokens', 'city', 'language',
                        'active_chat', 'dock_probe', 'balance_low_threshold', 'display_mode',
                        'live2d_model', 'sedentary_minutes', 'api_prices')

    def _search_code(self, keyword, max_results=20):
        """薄委托（实现见 pet_selfcode.search_code，v6.51 搬出）"""
        return search_code(keyword, max_results, base_dir=BASE_DIR)


    def _write_config_tool(self, key, value):
        """AI 修改白名单配置（敏感字段禁止，改完热加载）"""
        key = (key or '').strip()
        value = (value or '').strip()
        if key not in self.CONFIG_WHITELIST:
            return f'（字段 {key} 不在可修改白名单：{"/".join(self.CONFIG_WHITELIST)}）'
        # 值类型校验
        if key in ('max_tokens', 'sedentary_minutes'):
            try:
                value = str(clamp_tokens(value) if key == 'max_tokens' else max(5, min(int(value), 240)))
            except ValueError:
                return '（需要数字）'
        if key == 'reply_style' and value not in ('short', 'normal', 'detailed'):
            return '（reply_style 需为 short/normal/detailed）'
        if key == 'language' and value not in ('zh', 'en'):
            return '（language 需为 zh/en）'
        if key == 'display_mode' and value not in ('static', 'live2d'):
            return '（display_mode 需为 static/live2d）'
        if key == 'active_chat':
            value = 'true' if value.lower() in ('true', '1', '开', 'on', 'yes') else 'false'
        if key == 'dock_probe':
            value = 'true' if value.lower() in ('true', '1', '开', 'on', 'yes') else 'false'
        if key == 'balance_low_threshold':
            try:
                value = str(max(0.0, min(float(value), 100000.0)))
            except ValueError:
                return '（需要数字，单位元）'
        if key == 'api_prices':
            # JSON 对象：{"模型名": {"input": x, "cache": y, "output": z}}（每百万 token 单价）
            try:
                parsed = json.loads(value)
            except Exception:
                return '（api_prices 需要合法 JSON，如 {"deepseek-flash":{"input":1,"output":2}}）'
            if not isinstance(parsed, dict):
                return '（api_prices 需要 JSON 对象）'
            for k, v in parsed.items():
                if not isinstance(v, dict):
                    return f'（模型 {k} 的价格需要对象，如 {{"input":1,"output":2}}）'
            value = json.dumps(parsed, ensure_ascii=False)
        if self._save_cfg_value(key, value):
            # 热加载
            try:
                if key == 'personality':
                    self.personality = value
                elif key == 'reply_style':
                    self.reply_style = value
                elif key == 'max_tokens':
                    self.max_tokens = int(value)
                elif key == 'city':
                    self.pet_city = value
                elif key == 'language':
                    self._run_on_ui(lambda v=value: self._set_language(v))  # v6.58 GUI 回主线程
                elif key == 'active_chat':
                    self.active_chat_enabled = value == 'true'
                elif key == 'dock_probe':
                    self.dock_probe = value == 'true'
                elif key == 'balance_low_threshold':
                    self.balance_low_threshold = float(value)
                elif key == 'display_mode':
                    self._run_on_ui(lambda v=value: self._set_display_mode(v))  # v6.58 GUI 回主线程
                elif key == 'api_prices':
                    # 热加载价格（空对象 = 恢复出厂价）；经 api_stats 统一处理，
                    # 有模型档案时写进档案，避免与内置表各存一份
                    self.api_stats.reload_prices()
                elif key == 'live2d_model':
                    self._set_live2d_model(value)
                elif key == 'sedentary_minutes':
                    self.sedentary_minutes = int(value)
            except Exception as _exc:
                # ⭐ 风险 1 第一批（夜检报告）：热加载失败**不能静默** ✗ ——
                #   否则界面回“✅ 已修改”，而运行态其实没更新 ✗（静默不一致）
                _silent_log('_save_cfg_value:hot_reload', _exc)
            return f'✅ 已修改 {key}={value}'
        return '（写入失败）'

    def _write_file_tool(self, filename, content):
        """薄委托（实现见 pet_selfcode.write_file_tool）"""
        return write_file_tool(filename, content, base_dir=BASE_DIR)

    def _edit_own_code(self, old_text, new_text, start_line=None, end_line=None,
                      file='desktop_pet.py'):
        """薄委托（实现见 pet_selfcode.edit_own_code）"""
        return edit_own_code(old_text, new_text, start_line, end_line, file,
                             base_dir=BASE_DIR)

    # v6.51：工具分发改成注册表——原先 29 个 if/elif 分支串在一个 169 行的方法里，
    # 加一个工具要读懂整条链子。现在：注册表一行 + 一个 _tool_xxx 小方法。
    _TOOL_HANDLERS = {
        'calculate': '_tool_calculate',
        'control_volume': '_tool_control_volume',
        'edit_own_code': '_tool_edit_own_code',
        'get_system_info': '_tool_get_system_info',
        'get_time': '_tool_get_time',
        'install_plugin': '_tool_install_plugin',
        'kill_process': '_tool_kill_process',
        'list_plugins': '_tool_list_plugins',
        'list_processes': '_tool_list_processes',
        'lock_screen': '_tool_lock_screen',
        'manage_todo': '_tool_manage_todo',
        'memorize': '_tool_memorize',
        'offer_choices': '_tool_offer_choices',
        'affection_penalty': '_tool_affection_penalty',
        'office_doc': '_tool_office_doc',   # v6.66 办公文档（WPS/Office COM）
        'set_voice_summary': '_tool_set_voice_summary',   # v6.76 朗读摘要（只影响朗读）
        'say_bubble': '_tool_say_bubble',   # v3.6 AI 可调用气泡（三道闸见该方法）
        'skill_pack': '_tool_skill_pack',   # v6.67 技能包管理（安装/权限/启停/卸载）
        'open_app': '_tool_open_app',
        'query_weather': '_tool_query_weather',
        'read_clipboard': '_tool_read_clipboard',
        'read_file': '_tool_read_file',
        'run_powershell': '_tool_run_powershell',
        'schedule_followup': '_tool_schedule_followup',
        'search_code': '_tool_search_code',
        'search_files': '_tool_search_files',
        'set_reminder': '_tool_set_reminder',
        'set_theme': '_tool_set_theme',
        'skill_run': '_tool_skill_run',
        'uninstall_plugin': '_tool_uninstall_plugin',
        'web_search': '_tool_web_search',
        'read_url': '_tool_read_url',
        'write_clipboard': '_tool_write_clipboard',
        'write_config': '_tool_write_config',
        'write_file': '_tool_write_file',
    }

    def _tool_say_bubble(self, args):
        """AI 可调用气泡（v3.6，Owner 2026-10-24 需求 5）

        为什么要有它：此前 32 个工具里**没有一个是说话类**，气泡只能从预设台词库
        随机取 ⇒ 与本轮回复毫无关系，所以「呆板」。有了它，正文详细、气泡一句话。

        三道闸（缺一道就会变成刷屏源；任何一道拦下都**不报错**，只回一句说明，
        避免 AI 因为工具失败而反复重试）：
        1. 长度闸：超过 ai_bubble_max_chars（默认 40）→ **截断**，不拒绝
           （截断仍能说话；拒绝会让 AI 白调一次）
        2. 频次闸：**同一轮对话最多 1 次**（按 _cur_gen 判断）
           —— 否则一次回复弹五个气泡，比原来更吵
        3. 开关闸：config `ai_bubble`（默认 True）；关掉就回退到现在的随机台词行为

        不写聊天列表、不进模型上下文（say_plain 本身只动气泡）。
        非主线程调用由 say_plain 自己转发主线程（本方法在 _post_stream 的后台线程里跑）。
        """
        try:
            text = self._strip_emotion_tags(str(args.get('text') or ''))[0].strip()
        except Exception as _exc:
            _silent_log('_tool_say_bubble:strip', _exc)
            text = str(args.get('text') or '').strip()
        if not text:
            return '（气泡文本为空，没有说）'

        # ---- 闸 3：开关 ----
        if not getattr(self, 'ai_bubble', True):
            return '（AI 气泡已在设置里关闭，请用正文表达）'

        # ---- 闸 2：频次（同一轮只一次）----
        _gen = getattr(self, '_cur_gen', None)
        if getattr(self, '_bubble_said_gen', None) is not None and \
                getattr(self, '_bubble_said_gen', None) == _gen:
            return '（本轮气泡已用过一次，这次忽略；正文照常显示）'

        # ---- 闸 1：长度（截断，不拒绝）----
        _max = int(getattr(self, 'ai_bubble_max_chars', 40) or 40)
        if len(text) > _max:
            log.info('AI 气泡超长（%d > %d），已截断：%s', len(text), _max, text[:_max])
            text = text[:_max]

        # ---- 可选：停留秒数 ----
        ms = None
        try:
            sec = int(args.get('seconds') or 0)
            if sec > 0:
                ms = max(1000, min(30000, sec * 1000))
        except (TypeError, ValueError) as _exc:
            _silent_log('_tool_say_bubble:seconds', _exc)

        # ---- 出气泡 ----
        try:
            self.say_plain(text, immediate=True)
            if ms and getattr(self, 'bubble_hide_timer', None) is not None:
                try:
                    self.bubble_hide_timer.start(ms)
                except Exception as _exc:
                    _silent_log('_tool_say_bubble:hold', _exc)
            self._bubble_said_gen = _gen
            log.info('AI 气泡：%s', text)
            return '（已在气泡里说了：%s）' % text
        except Exception as _exc:
            # ⚠ 不标 user_facing：气泡没显示但**正文照常**，
            #   用户既看不懂也不需行动（不是「什么都没发生」）。
            #   标了只会多刷一张失败卡 —— 正是要避免的刷屏。
            _silent_log('_tool_say_bubble', _exc)
            return '（气泡没能显示，正文照常）'

    def _execute_tool(self, name, args):
        """执行 AI 请求的工具，返回结果文本（v6.69：统一记审计 + 额度限制）"""
        import governance as gov
        t0 = time.time()
        actor = None
        if name.startswith('mcp_'):
            actor = 'mcp:' + name.split('_', 2)[1]
        elif name in self.plugin_mgr.tool_names():
            actor = 'skill:' + self.plugin_mgr.tool_owner(name)
        if actor:
            ok_q, why_q, _used = gov.check_quota(actor)
            if not ok_q:
                gov.log_event('deny', actor, name, why_q, allowed=False)
                return '（已限额）%s' % why_q
        try:
            if name.startswith('mcp_'):
                # v6.68：写类 MCP 工具**先问过使用者再执行**（默认开，可在设置→MCP 关）
                need, why = self.mcp.needs_confirm(name)
                if need:
                    try:
                        arg_txt = json.dumps(args, ensure_ascii=False)[:220]
                    except Exception:
                        arg_txt = str(args)[:220]
                    if not self._request_confirm(
                            '要调用外部 MCP 工具（%s）：\n%s\n参数：%s\n\n允许这一次吗？'
                            % (why, name, arg_txt)):
                        gov.log_event('deny', actor, name, '使用者拒绝（%s）' % why, allowed=False,
                                      ms=(time.time() - t0) * 1000)
                        return '（使用者拒绝了这次 MCP 工具调用：%s）' % name
                # v6.20 MCP 工具转发：mcp_<server>_<tool>
                out = self.mcp.call_tool(name, args)
                gov.log_event('call', actor, name, out[:200], allowed=True,
                              ms=(time.time() - t0) * 1000)
                return out
            if name in self.plugin_mgr.tool_names():
                # v6.21 插件工具转发
                out = self.plugin_mgr.handle_tool(name, args)
                gov.log_event('call', actor, name, out[:200], allowed=True,
                              ms=(time.time() - t0) * 1000)
                return out
            handler = self._TOOL_HANDLERS.get(name)
            if handler is None:
                return f'未知工具 {name}'
            return getattr(self, handler)(args)
        except Exception as e:
            return f'工具执行失败：{e}'

    def _tool_install_plugin(self, args):
        # v6.21 AI 自主安装插件（校验+写入+热加载）
        _, msg = self.plugin_mgr.install(
            args.get('name', ''),
            args.get('meta') or {},
            args.get('entry_content'),
            args.get('rules_content'))
        return msg

    def _tool_skill_pack(self, args):
        """技能包管理（v6.67）：list/info/install/grant/enable/disable/uninstall"""
        import skill_pack
        args = args or {}
        action = str(args.get('action') or 'list').strip()
        name = str(args.get('name') or '').strip()
        if action == 'list':
            packs = self.plugin_mgr.packs()
            if not packs:
                return '还没装技能包。'
            lines = ['已装技能包 %d 个：' % len(packs)]
            for p in packs:
                state = '启用' if p['enabled'] else ('待确认权限' if p['pending'] else '已禁用')
                lines.append('· %s（%s v%s，来源 %s，%s）权限：%s'
                             % (p['title'], p['name'], p['version'], p['source'], state,
                                '、'.join(p['declared']) or '无'))
            for n, why in (self.plugin_mgr.rejected or {}).items():
                lines.append('· ⚠ %s 被安全策略拦下未载入：%s' % (n, why))
            return '\n'.join(lines)
        if action == 'info':
            if not name:
                return '请告诉我要看哪个技能包（name）。'
            return skill_pack.permissions_card(self.plugin_mgr.dir, name) or '没找到技能包 %s' % name
        if action == 'install':
            ok, msg = self.plugin_mgr.install_pack(args.get('path'))
            return msg
        if action == 'grant':
            perms = [x.strip() for x in str(args.get('permissions') or '').replace('，', ',').split(',') if x.strip()]
            ok, msg = self.plugin_mgr.grant(name, perms)
            return msg
        if action in ('enable', 'disable'):
            ok, msg = self.plugin_mgr.set_enabled(name, action == 'enable')
            return msg
        if action == 'uninstall':
            ok, msg = self.plugin_mgr.uninstall(name)
            return msg
        return '未知 action：%s' % action

    def _tool_uninstall_plugin(self, args):
        _, msg = self.plugin_mgr.uninstall(args.get('name', ''))
        return msg

    def _tool_list_plugins(self, args):
        return self.plugin_mgr.status_text()

    def _tool_set_theme(self, args):
        # v6.23 主题切换（default / theme 插件名）；v6.25.1 GUI 应用回主线程（防跨线程崩溃）
        tname = str(args.get('name') or 'default').strip()
        available = ['default'] + [str(x) for x in self.plugin_mgr.theme_names()]
        if tname not in available:
            return f'（可用主题：{"、".join(available)}）'
        # 数据部分（线程安全）立即更新（与右键菜单入口共用同一方法）
        self._set_theme_data(tname)
        # GUI 部分回主线程执行（v6.58：改用跨线程信号——工作线程里 QTimer.singleShot 不会触发）
        self._run_on_ui(self._apply_theme)
        self._save_cfg_value('theme', tname)
        return f'✅ 已切换主题：{tname}（样式已生效）'

    # ---------- v6.66：办公文档工具（表格 / 报表 / PDF） ----------
    OFFICE_OUT_DIR = os.path.join(BASE_DIR, '输出')

    def _office_resolve(self, path, ext_default='.xlsx'):
        """把 AI 给的路径收敛到 `输出/` 下（防穿越，与 write_file 同一策略）

        AI 只能给出文件名，实际落在程序目录的 输出/ 里 —— 不让它往系统目录乱写。
        """
        safe = os.path.basename(str(path or '').strip().replace('\\', '/')) or ('报告' + ext_default)
        root, ext = os.path.splitext(safe)
        if ext.lower() not in ('.xlsx', '.xls', '.et', '.pdf', '.docx', '.doc', '.csv',
                               '.pptx', '.ppt', '.dps'):
            safe = (root or '报告') + ext_default
        try:
            os.makedirs(self.OFFICE_OUT_DIR, exist_ok=True)
        except Exception:
            pass
        return os.path.join(self.OFFICE_OUT_DIR, safe)

    def _tool_office_doc(self, args):
        """AI 调用：本机 WPS/Office 生成或读取表格与报表"""
        import office_skill as off
        action = str(args.get('action') or 'info').strip().lower()
        if action not in ('info', 'write_sheet', 'read_sheet', 'make_report', 'export_pdf',
                          'write_doc', 'write_slides'):
            return ('未知 action：%s（可用：info / write_sheet / read_sheet / make_report / '
                    'export_pdf / write_doc / write_slides）' % action)
        path = str(args.get('path') or '').strip()
        if action == 'info':
            data, err = off.office_info(refresh=True)
            if err and not data:
                return '本机没有可用的办公接口（WPS / Office 都没装或不可用）：%s' % err
            lines = ['本机可用的办公接口：']
            for kind, item in (data or {}).items():
                lines.append('  · %s → %s（版本 %s）'
                             % (off.APP_LABEL.get(kind, kind), item['prog_id'], item['version']))
            lines.append('可用 office_doc 的 write_sheet / make_report / read_sheet / export_pdf 干活。')
            return '\n'.join(lines)
        if not path:
            return '需要 path 参数（文件名即可，如 用量统计.xlsx / 报告.docx / 演示.pptx）'
        # v6.67：按动作给对应的默认扩展名 —— 否则 PPT 会被“修正”成 .xlsx
        _ext = {'write_doc': '.docx', 'write_slides': '.pptx', 'export_pdf': '.pdf'}.get(action, '.xlsx')
        path = self._office_resolve(path, _ext)
        if action == 'write_sheet':
            return off.sheet_write(path, args.get('rows'),
                                   sheet=str(args.get('sheet') or 'Sheet1'),
                                   start=str(args.get('start') or 'A1'))[0]
        if action == 'read_sheet':
            rows, err = off.sheet_read(path, args.get('sheet'), args.get('cell_range'))
            if err:
                return err
            if not rows:
                return '表格是空的（或指定范围没有内容）'
            shown = rows[:30]
            body = '\n'.join(' | '.join(str(c) for c in r) for r in shown)
            tail = '\n（共 %d 行，只显示前 30 行）' % len(rows) if len(rows) > 30 else ''
            return '表格内容（%s）：\n%s%s' % (os.path.basename(path), body, tail)
        if action == 'make_report':
            return off.make_report(path, str(args.get('title') or ''),
                                   args.get('headers'), args.get('rows'),
                                   footer=str(args.get('footer') or ''))[0]
        if action == 'export_pdf':
            out = str(args.get('out') or '').strip()
            out = self._office_resolve(out, '.pdf') if out else os.path.splitext(path)[0] + '.pdf'
            return off.export_pdf(path, out)[0]
        if action == 'write_doc':          # v6.67 Word 写入（python-docx）
            paras = args.get('paragraphs')
            if isinstance(paras, str):
                try:
                    paras = json.loads(paras)
                except Exception:
                    paras = [paras]
            return off.make_doc(path, str(args.get('title') or ''),
                                paras, args.get('headers'), args.get('rows'),
                                subtitle=str(args.get('subtitle') or ''))[0]
        if action == 'write_slides':       # v6.67 PPT 写入（python-pptx）
            slides = args.get('slides')
            if isinstance(slides, str):
                try:
                    slides = json.loads(slides)
                except Exception:
                    slides = [{'title': str(args.get('title') or ''), 'bullets': [slides]}]
            msg, ok = off.make_slides(path, str(args.get('title') or ''), slides,
                                      subtitle=str(args.get('subtitle') or ''))
            return msg
        return '（内部错误：未处理的 action %s）' % action

    def _tool_skill_run(self, args):
        # v6.23 复合技能：返回步骤清单，AI 逐步执行
        sname = str(args.get('name') or '').strip()
        steps = self.plugin_mgr.skill_steps(sname)
        if steps is None:
            avail = [str(x) for x in self.plugin_mgr.skill_names()]
            return f'（未找到技能 {sname}；可用技能：{"、".join(avail) or "无"}）'
        return steps

    def _tool_open_app(self, args):
        app = args.get('name', '')
        return self._smart_open(app)

    def _tool_get_time(self, args):
        import datetime
        return datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')

    def _tool_web_search(self, args):
        return self._web_search(args.get('query', ''))

    def _tool_read_url(self, args):
        """读一个网页 → Markdown 正文（2026-11-13，DeepSeek Fetch API）

        为什么加：此前项目里**没有任何「读网页正文」的能力** —— 搜索只给
        snippet/summary，模型拿不到页面内容。官方 Fetch 接口正好补这个空白。

        费用：5 元/千次成功请求（失败/取不到正文不计费）。
        返回上限：截断到 max_chars（默认 6000 字），避免一次吃爆上下文。
        """
        url = str(args.get('url') or '').strip()
        if not url:
            return '（读链接失败：没有给 url）'
        key = (self._api_key_for_field('deepseek_api_key') or '').strip()
        if not key:
            return '（读链接需要 DeepSeek API Key：请在 设置 里填写）'
        try:
            import deepseek_tools as _dt
        except Exception as _exc:
            _silent_log('_tool_read_url.import', _exc)
            return '（读链接失败：缺少 deepseek_tools 模块）'
        try:
            max_chars = int(args.get('max_chars') or getattr(self, 'read_url_max_chars', 6000))
        except Exception as exc:
            _silent_log('_tool_read_url.max_chars', exc)
            max_chars = 6000
        max_chars = max(500, min(60000, max_chars))
        try:
            title, content, err = _dt.fetch(url, key=key, timeout=45)
        except Exception as _exc:
            _silent_log('_tool_read_url.call', _exc)
            return '（读链接失败：%s）' % str(_exc)[:120]
        if err:
            return '（读链接失败：%s）' % err
        if not (content or '').strip():
            return '（读链接失败：这一页没有可提取的正文）'
        body = content.strip()
        cut = len(body) > max_chars
        returned = body[:max_chars] + ('\n\n…（正文共 %d 字，已截断到 %d 字）'
                                   % (len(body), max_chars) if cut else '')
        head = title.strip() if title else url
        return '【%s】\n%s\n\n%s' % (head, url, returned)


    def _tool_search_code(self, args):
        return search_code(args.get('keyword', ''), base_dir=BASE_DIR)

    def _tool_read_file(self, args):
        return read_own_file(args.get('path', ''), BASE_DIR, args.get('start_line'), args.get('end_line'))

    def _tool_edit_own_code(self, args):
        return edit_own_code(args.get('old_text', ''), args.get('new_text', ''),
                                   args.get('start_line'), args.get('end_line'),
                                   args.get('file', 'desktop_pet.py'), base_dir=BASE_DIR)

    def _tool_write_file(self, args):
        return write_file_tool(args.get('filename', ''), args.get('content', ''), base_dir=BASE_DIR)

    def _tool_write_config(self, args):
        return self._write_config_tool(args.get('key', ''), args.get('value', ''))

    def _tool_calculate(self, args):
        return calculate_expr(args.get('expr', ''))

    def _tool_set_reminder(self, args):
        sec = max(1, min(int(args.get('seconds', 60)), 86400))
        text = args.get('text', '提醒')
        self._add_reminder(sec, text)
        return f'已设置 {sec} 秒后提醒：{text}'

    def _tool_lock_screen(self, args):
        pl.lock_screen()
        return '已锁定屏幕'

    def _tool_affection_penalty(self, args):
        """模型判断「主人真生气」→ 扣好感度（2026-10-31）

        ⛔ 这是 emotion 类别，只有 gentle / full 档放行；off 档一律被引擎拦下。
        ⛔ 单次最多 -2（引擎闸），这里再自限到 1~2，防止模型想扣 9。
        """
        try:
            reason = str((args or {}).get('reason') or '').strip()[:80]
            sev = int((args or {}).get('severity') or 1)
        except Exception as _exc:
            # 参数畸形（severity 传了字符串之类）当作没写原因处理，但要留痕
            _silent_log('_tool_affection_penalty:args', _exc)
            reason, sev = '', 1
        sev = max(1, min(2, sev))
        if not reason:
            return '（没写原因，不扣。扣分必须留下理由）'
        try:
            r = self.affection.apply_penalty(self.current, reason, -sev, category='emotion')
        except Exception as _exc:
            _silent_log('_tool_affection_penalty', _exc)
            return '（扣分失败，已忽略）'
        if r.get('blocked'):
            _why = {'mode': '当前档位不扣分', 'floor': '已经到地板了',
                    'daily_limit': '今天扣够了', 'bad_amount': '参数不对',
                    'bad_category': '类别不对'}.get(r.get('reason'), r.get('reason'))
            return '（没有扣：%s）' % _why
        return '好感度 -%d（%d → %d）' % (r['applied'], r['affection_before'],
                                        r['affection_after'])

    def _tool_offer_choices(self, args):
        # v6.30 情感选项：支持字符串或 {text, affect} 对象，返回特殊标记
        raw = args.get('choices') or []
        choices = []
        for c in raw:
            if isinstance(c, dict):
                t = str(c.get('text') or '').strip()[:20]
                if t:
                    choices.append({'text': t, 'affect': c.get('affect') or c.get('affection')})
            else:
                t = str(c).strip()[:20]
                if t:
                    choices.append({'text': t, 'affect': None})
        if len(choices) < 2:
            return '需要至少 2 个选项'
        self._pending_choices = choices[:3]
        return '__CHOICES__'

    def _tool_query_weather(self, args):
        # 真正联网查天气（wttr.in，网络层拆至 tools_executor.query_weather）
        return query_weather(args.get('city', '') or self.pet_city)

    def _tool_run_powershell(self, args):
        cmd = args.get('command', '')
        blocked = _check_dangerous(cmd)
        if blocked:
            # 危险操作改为询问用户：允许才执行
            if self._request_confirm(f'检测到危险操作，是否允许执行？\n\n{cmd}'):
                return _run_ps(cmd, skip_check=True)
            return '用户拒绝了危险操作，未执行'
        return _run_ps(cmd)

    def _tool_memorize(self, args):
        return self._remember_fact(args.get('action', 'add'), args.get('content', ''), args.get('importance', 3), args.get('id', ''), args.get('role', 'both'))

    def _tool_manage_todo(self, args):
        return self._manage_todo(args.get('action', 'list'), args.get('text', ''), args.get('id', ''))

    def _tool_schedule_followup(self, args):
        sec = max(600, min(int(args.get('seconds', 3600)), 21600))
        reason = (args.get('reason', '关心一下') or '').strip()
        self._add_reminder(sec, reason, rtype='followup')
        return f'已安排 {sec} 秒后回访：{reason}'

    def _tool_read_clipboard(self, args):
        txt = pl.clipboard_get()
        if txt is None:
            return '剪贴板没有文本内容'
        return f'剪贴板内容（{len(txt)} 字符）：\n{txt[:1000]}' + ('…（过长已截断）' if len(txt) > 1000 else '')

    def _tool_write_clipboard(self, args):
        txt = args.get('text', '')
        if not txt:
            return '没有可写入的内容'
        return '已写入剪贴板，用户可直接粘贴' if pl.clipboard_set(txt) else '剪贴板写入失败'

    def _tool_get_system_info(self, args):
        return _run_ps('$os = Get-CimInstance Win32_OperatingSystem; $cpu = Get-CimInstance Win32_Processor; $cs = Get-CimInstance Win32_ComputerSystem; "系统: $($os.Caption) $($os.Version)"; "CPU: $($cpu.Name)"; "内存: $([math]::Round(($os.TotalVisibleMemorySize/1MB),1)) GB 总量, $([math]::Round(($os.FreePhysicalMemory/1MB),1)) GB 可用"; "开机: $($os.LastBootUpTime)"; "用户: $($cs.UserName)"')

    def _tool_list_processes(self, args):
        n = int(args.get('n', 10))
        return _run_ps(f'Get-Process | Sort-Object WS -Descending | Select-Object -First {n} Name, Id, @{{N="内存MB";E={{[math]::Round($_.WS/1MB)}}}} | Format-Table -AutoSize | Out-String -Width 100')

    def _tool_kill_process(self, args):
        proc = args.get('name', '').replace('.exe', '')
        protected = {'system', 'svchost', 'explorer', 'winlogon', 'csrss', 'services', 'dwm', 'pythonw', 'python', 'autoclaw'}
        if proc.lower() in protected:
            return f'{proc} 是系统/关键进程，已保护，不能结束'
        if not _is_safe_process_name(proc):
            return f'进程名 {proc} 含非法字符，已拒绝（防命令注入）'
        # skip_check：进程名已过白名单校验（仅字母数字._- 空格），
        # 且 Stop-Process 是本工具的既定行为，不是 AI 自由拼串
        return _run_ps('Get-Process -Name ' + _ps_quote(proc) +
                       ' -ErrorAction SilentlyContinue | Stop-Process; '
                       f'if ($?) {{ "已结束进程 {proc}" }} else {{ "未找到进程 {proc}" }}',
                       skip_check=True)

    def _tool_control_volume(self, args):
        action = (args.get('action') or '').lower()
        if action == 'set':
            pct = int(args.get('percent', 50))
            pct = max(0, min(100, pct))
            return _volume_ps(f'[Volume]::SetPercent({pct}); "已精确设置音量 {pct}%"')
        if action in ('mute', 'unmute'):
            flag = 'true' if action == 'mute' else 'false'
            return _volume_ps(f'[Volume]::SetMuted({flag}); "已{"静音" if action == "mute" else "取消静音"}"')
        if action in ('up', 'down'):
            steps = max(1, min(int(args.get('steps', 5)), 100))
            op = '+' if action == 'up' else '-'
            return _volume_ps(f'$cur = [Volume]::GetPercent(); $new = [math]::Max(0, [math]::Min(100, $cur {op} {steps})); [Volume]::SetPercent($new); "音量 $cur% → $new%"')
        return '音量操作只能是 set/up/down/mute/unmute'

    def _tool_search_files(self, args):
        fname = (args.get('name') or '').strip()
        fpath = (args.get('path') or os.path.expanduser('~')).strip()
        if not fname:
            return '请提供文件名关键词'
        cmd = ('Get-ChildItem -LiteralPath ' + _ps_quote(fpath) +
               ' -Recurse -Filter ' + _ps_quote('*' + fname + '*') +
               ' -File -ErrorAction SilentlyContinue '
               '| Select-Object -First 10 FullName | Out-String -Width 200')
        result = _run_ps(cmd, timeout=12)
        if '（' in result and 'Error' in result:
            return result
        return result if result and '（无输出' not in result else f'没找到包含 "{fname}" 的文件'

    # ================= 窄接口（v6.51：为"搬模块"重构解耦测试而加） =================
    # 回归测试原先直接读写宿主的私有属性（_stream_text / _thinking_label / api_stats /
    # current …），这会让任何一次内部改名都变成"测试大面积变红"，重构寸步难行。
    # 这里把测试与外部模块真正需要的状态收敛成五个入口：读用 snapshot()/ui_probe()，
    # 写用 set_state()（白名单键，写错键名直接报错，避免悄悄写坏内部状态）。

    def snapshot(self):
        """只读状态快照（对外契约）"""
        return {
            'char': self.current,
            'model': self._current_model(),
            'endpoint': self._current_endpoint(),
            'language': getattr(self, 'language', 'zh'),
            'max_tokens': getattr(self, 'max_tokens', None),
            'temperature': getattr(self, 'temperature', None),
            'theme': dict(getattr(self, 'theme', {}) or {}),
            'current_theme': getattr(self, 'current_theme', 'default'),
            'edge_mode': getattr(self, '_edge_mode', 'peek'),
            'display_mode': getattr(self, 'display_mode', 'static'),
            'personality': getattr(self, 'personality', ''),
            'reply_style': getattr(self, 'reply_style', 'normal'),
            'active_care': bool(getattr(self, 'active_chat_enabled', False)),
            'dock_probe': bool(getattr(self, 'dock_probe', False)),
            'balance_low_threshold': getattr(self, 'balance_low_threshold', None),
            'balance': getattr(self.api_stats, 'balance', None),
            'ai_enabled': bool(getattr(self, 'ai_enabled', False)),
            'chat_msgs': list(getattr(self, 'chat_history_msgs', []) or []),
            'memory_summaries': list(getattr(self, 'memory_summaries', []) or []),
            'api_stats': getattr(self, 'api_stats', None),
        }

    _SET_STATE_KEYS = anim.SET_STATE_KEYS  # 白名单已搬至 pet_anim（批 4）

    def set_state(self, **kw):
        """受控写入口：只接受白名单键（写错立刻报错，不静默写坏状态）
        （实现已搬至 pet_anim.set_state / SET_STATE_KEYS）"""
        return anim.set_state(self, **kw)
    def ui_probe(self):
        """UI 探针（只读）：流式/思考/状态行/选项按钮的可见状态"""
        def _txt(w):
            try:
                return w.text() if w is not None else None
            except Exception:
                return None
        bubble = getattr(self, '_chat_type_bubble', None)
        btns = []
        if bubble is not None:
            try:
                btns = [b.text() for b in bubble.findChildren(QPushButton)]
            except Exception:
                btns = []
        lbl = getattr(self, '_thinking_label', None)
        return {
            'stream_text': getattr(self, '_stream_text', ''),
            'thinking_text': _txt(lbl),
            'thinking_hidden': bool(lbl.isHidden()) if lbl is not None else True,
            'status_widget': getattr(self, '_status_widget', None) is not None,
            'bubble_text': _txt(bubble),
            'choice_buttons': btns,
        }

    def ui_clear_handles(self):
        """测试用：清空流式/思考区控件句柄（模拟新一轮对话开始前的状态）"""
        self._chat_type_bubble = None
        self._thinking_label = None
        self._stream_label = None
        self._trace_tree = None
        self._trace_round = 0

    def ui_thinking_toggle(self):
        """测试用：思考区折叠按钮句柄（点它验证折叠/展开）"""
        return getattr(self, '_thinking_toggle', None)

    def _ai_worker(self, text, images=None):
        """后台线程：调用 DeepSeek API（支持 function calling 循环）

        v6.62：images 为本地图片路径 → 直接随消息送给模型（视觉）；
        编码失败时自动回退本地 OCR，不让用户白等。
        """
        import urllib.request
        import json as jsonlib

        def _post(data, status_zh, status_en):
            """API 请求（网络层已拆至 deepseek_client，此处薄封装：注入 key/语言/状态信号/用量记录）"""
            is_en = getattr(self, 'language', 'zh') == 'en'
            resp = chat_completions(
                self._current_api_key(), data,
                status_cb=lambda s: self.ai_status_signal.emit(s),
                status_zh=status_zh, status_en=status_en, is_en=is_en,
                endpoint=self._request_endpoint(),
            )
            self._record_api_usage(resp)
            return resp

        def _post_stream(data, status_zh, status_en):
            """SSE 流式（网络层已拆至 deepseek_client，薄封装）"""
            is_en = getattr(self, 'language', 'zh') == 'en'
            yield from stream_chat_completions(
                self._current_api_key(), data,
                status_cb=lambda s: self.ai_status_signal.emit(s),
                status_zh=status_zh, status_en=status_en, is_en=is_en,
                endpoint=self._request_endpoint(),
                # v6.53：把“该不该停”交给 UI 侧 —— 代次一变立即断流
                should_cancel=lambda: getattr(self, '_ai_generation', 0) != getattr(self, '_cur_gen', -1),
            )

        try:
            # v6.43：记录本次任务代次（用于强制停止判断）
            self._cur_gen = getattr(self, '_ai_generation', 0)
            # 2026-10-31：本轮是否已经吐出过正文（供「点停止是否算不想听」判断）
            self._round_has_content = False
            # v3.6：新一轮 → 允许 AI 再说一次气泡（频次闸按轮次算）
            self._bubble_said_gen = None
            aborted = False          # v6.53：流内被取消标志（避免后续再发请求）
            # v3.6：用户消息与悬空闭合已在 ask_ai 入口完成（含未配置/引导/排队三条早退路径），
            #   此处**不得**再 append 一次 —— 否则 ctx 末尾会出现两条一模一样的 user 消息。
            # 意图预判：秒出状态提示（猜测，工具确认后覆盖）
            gs = self._guess_status(text)
            self.ai_status_signal.emit(gs[1] if getattr(self, 'language', 'zh') == 'en' else gs[0])
            # 上下文：最近 30 条（当前消息已在末尾 —— ask_ai 入口已入历史）
            # v3.6 fix：原先写成 `[-30:] + [{'role':'user','content':text}]` ⇒ ctx 末尾两条一模一样，
            #   AI 会理解成「你连说两遍」。点选项路径（_send_choice）更糟，会重复 3 次。
            #   兜底：直接调 _ai_worker / _run_task 的场景（内部调用、测试）历史末尾不是本条时补上，
            #   但只在**末尾确实不是它**时才补 —— 否则又变回重复。
            ctx = self.chat_history_msgs[-30:]
            _last = ctx[-1] if ctx else {}
            if not (_last.get('role') == 'user' and _last.get('content') == text):
                ctx = ctx + [{'role': 'user', 'content': text}]
            # v6.62：官方称带 tools 时应回传历史思考内容（只补上一轮，已截断）
            if getattr(self, 'pass_reasoning_history', True):
                ctx = self._with_reasoning_history(ctx)
            # v6.62：图片直送模型（成功则当前这条 user 消息带图；失败回退 OCR）
            if images:
                _vcontent, _vused, _verrs = self._vision_content(text, images)
                if _vused:
                    ctx[-1] = {'role': 'user', 'content': _vcontent}
                else:
                    _fallback = []
                    for _p in images:
                        try:
                            _fallback.append('【%s OCR】\n%s'
                                             % (os.path.basename(str(_p)), self._ocr_pick(_p)))
                        except Exception:
                            _fallback.append('【%s】（OCR 失败）' % os.path.basename(str(_p)))
                    if _fallback:
                        ctx[-1] = {'role': 'user', 'content': (text or '') + '\n\n' + '\n\n'.join(_fallback)}
                    else:
                        self._notify('图片直读失败，且本地识别也没读到内容')
                    if _verrs:
                        _silent_log('_vision_fallback', _verrs)
            # 根据配置生成回复风格提示
            style_hint = {
                'short': '回复尽量简短（一两句话以内）。',
                'detailed': '分析类问题可以详细回答，允许用列表/表格，不必受简短限制。',
                'normal': '回答简短可爱，但分析类问题可以稍详细。',
            }.get(getattr(self, 'reply_style', 'normal'), '回答简短可爱。')
            # 长期记忆注入（v6.41：core + 按问题检索相关记忆）
            mem = self._memory_block()
            try:
                # BM25 粗筛 + 相关性闸门 + LLM 重排 top-3（memory_engine）
                # v6.53：没过闸门 → 返回空表 → 本轮不注入检索记忆（治记忆过拟合）
                rel = search_memory_for_injection(self.memory_facts, text, top_k=3,
         rerank=(self._rerank_memories if getattr(self, 'rerank_memory', False) else None))
                # v3.7（2026-11-06）：「注入但未引用」埋点 —— 回复落地后回填
                #   （见 _display_ai_reply）。埋点失败绝不许影响对话。
                try:
                    self._mem_usage_turn = musage.record_injection(
                        rel, text, role=getattr(self, 'current', ''))
                except Exception as _exc:
                    self._mem_usage_turn = None
                    _silent_log('_ai_worker:mem_usage', _exc)
                if rel:
                    rel_block = '\n'.join(f'★{c.get("importance", 3)} {c["text"]}' for c in rel)
                    mem = (rel_block + '\n\n' + mem) if mem else rel_block
                    # 2026-11-04：命中即加权（权重参与淘汰；只算真正注入的这几条）
                    # 写盘走节流，不每轮落盘（见 _maybe_flush_bumps）
                    if self._bump_fact_hits(rel):
                        self._bump_pending += 1
                        self._maybe_flush_bumps()
            except Exception as _exc:
                _silent_log('_post_stream:2091', _exc)   # v6.54
            # v6.53：记忆只作背景、不做话题（治“问什么都往已记住的事上靠”的过拟合）
            mem_use_rule = ('\n【记忆的使用方式（重要）】上面这些记忆只是背景参考：'
                            '仅当用户当前问题与之直接相关时才引用；不要主动把话题引向记忆，'
                            '不要为了显得“记得”而提及记忆，也不要因为记忆里有某件事'
                            '就默认用户这次想聊它。')
            mem_hint = f'\n\n【你的长期记忆】\n{mem}{mem_use_rule}' if mem else ''
            mem_rule = '\n当你发现用户的重要偏好/个人事实/任务目标时，调用 memorize 工具记住它；用户明确说"忘了/不要记住"时用 memorize 删除对应记忆。' if mem else '\n记忆规则：当你发现用户的重要偏好/个人事实/任务目标时，调用 memorize 工具记住它。'
            # 插件规则注入（v6.21：rules 类插件内容拼进 system prompt）
            plugin_rules = self.plugin_mgr.rules_text()
            plugin_rules_hint = f'\n\n【插件规则】\n{plugin_rules}' if plugin_rules else ''
            # 待办清单注入
            todo_block = self._todo_block()
            todo_hint = f'\n\n【待办清单】\n{todo_block}' if todo_block else ''
            cur_model = self._current_model()
            # 语言指示：AI 回复语言跟随配置
            lang_hint = self._t('lang_hint')
            # v6.30 好感度：人设阶段 + 最近回忆注入（动态随好感度进化）
            affection_hint = ''
            try:
                # ⚠ 2026-10-31：改用「阶段 × 性格」矩阵 —— 原来只取阶段文本，
                #   导致温柔/傲娇/吐槽/元气/高冷拿到的注入文本完全一样（性格只拼了个词）。
                _stage_t = self.affection.matrix_prompt(
                    self.current, getattr(self, 'personality', ''))
                _mem_t = self.memories.prompt_hint(self.current, text)
                if _stage_t or _mem_t:
                    affection_hint = '\n\n【关系与回忆（随好感度与性格动态进化）】' + f'\n{_stage_t}' + (_mem_t or '')
            except Exception:
                affection_hint = ''
            # 2026-10-31 L3 索引层（设计见通道 297 §2.1）：
            #   「能查的不进记忆」—— 花费/余额/待办这类会变的数字，告诉它去哪现查，
            #   而不是从记忆里翻旧值。没命中就是空串，不占 prompt 预算。
            l3_hint = ''
            try:
                import memory_index as _mi
                l3_hint = _mi.build_l3_block(self, text)
            except Exception as _exc:
                _silent_log('_ai_worker.l3_index', _exc)
            if l3_hint:
                affection_hint = (affection_hint or '') + '\n\n' + l3_hint
            # 角色身份锚定：名字优先级 系统设定 > 记忆中的角色命名
            char_name = CHARACTERS[self.current]['name']
            role_anchor = f'你是{char_name}（角色：{self.current}，模型：{cur_model}）。回答"你是谁"时先明确你是{char_name}（{self.current}）；如果长期记忆中有用户给你起的名字（如小蓝/大蓝），按角色对应使用（只认与你当前角色匹配的名字），不要混用其他角色的名字。'
            messages = [
                {'role': 'system', 'content': build_system_prompt(
                    CHARACTERS[self.current]['name'], self.current, cur_model, self.personality,
                    style_hint, lang_hint, mem_hint, todo_hint, mem_rule, plugin_rules_hint, affection_hint)},
            ] + ctx
            # 2026-10-26（评审-125）：把「上一轮语音实际念了多少字」回灌给模型。
            #   只回灌一次（_take_spoken_report 会清空），且只在明显少念时才有内容。
            #   放在 system 之后、对话之前，避免污染用户/助手的对话轮次。
            try:
                _spoken_note = self._take_spoken_report()
                if _spoken_note:
                    messages.insert(1, {'role': 'system', 'content': _spoken_note})
            except Exception as _exc:
                _silent_log('_ai_worker.spoken_report', _exc)

            # 最多 5 轮工具调用；空回复自动重试（防截断/空content）
            final_reply = None
            empty_retries = 0
            for _round_i in range(5):
                # v6.43：被新任务取代或 /stop → 静默退出（不 emit 内容）
                if getattr(self, '_ai_generation', 0) != getattr(self, '_cur_gen', -1):
                    self._log_ai_abort('round-boundary')
                    return
                # v3.6：告诉 UI「现在是第几轮」——思考树按它分父子层级
                self.round_begin_signal.emit(_round_i + 1)
                # ⭐ 2026-11-01 引导注入点：「上一轮工具执行完、下一轮请求发出前」。
                #   与 AutoClaw 的「引导」同语义 —— **不取消正在进行的请求**
                #   （那边 tooltip 原文：「提交请求，但不中断模型运行」），
                #   只把插话并进下一轮 messages，模型据此调整方向。
                #   放在这里而不是流式中间：流式中途改 messages 会让本轮请求与
                #   已发出的 body 不一致（等于假注入）。
                _guides = self._drain_guides()
                if _guides:
                    for _g in _guides:
                        messages.append({'role': 'user',
                                         'content': self._guide_message_content(_g)})
                    try:
                        self._audit_guide('inject', '；'.join(_guides), 0)
                    except Exception as _exc:
                        _silent_log('_ai_worker:guide_audit', _exc)
                # 请求阶段：覆盖预判为确定状态；v6.40 真流式（SSE）
                self.ai_status_signal.emit('正在思考…' if getattr(self, 'language', 'zh') != 'en' else 'Thinking…')
                data = jsonlib.dumps(dict({
                    'model': cur_model,
                    'messages': messages,
                    # v6.53：工具按模式暴露（默认 core 8 个；MCP/插件工具始终保留）
                    # v6.62：开了 strict 时这里输出严格版 schema
                    'tools': self._tools_payload(cur_model),
                    'max_tokens': getattr(self, 'max_tokens', 1000),
                    'stream': True,
                    'stream_options': {'include_usage': True},  # v6.40 fix：流式返回 usage（api_stats 统计）
                    'temperature': getattr(self, 'temperature', 1.0),
                    # v6.62：思考开关 + 强度真正进请求体（原先只驱动 UI，等于没关）
                }, **self._thinking_fields())).encode()
                self.stream_done_signal.emit()  # 上一轮流式收尾（防残留）
                full = None
                aborted = False
                _round_rsn = ''
                for evt, val in _post_stream(data, '正在思考…', 'Thinking…'):
                    # v6.53：逐块检查代次 —— /stop 或新任务顶替时立刻停止回显
                    if getattr(self, '_ai_generation', 0) != getattr(self, '_cur_gen', -1):
                        aborted = True
                        self._log_ai_abort('stream')
                        break
                    if evt == 'reasoning':
                        self.reasoning_signal.emit(val)
                    elif evt == 'content':
                        if val:
                            self._round_has_content = True
                        self.stream_signal.emit(val)
                    elif evt == 'done':
                        full = val
                if aborted:
                    break
                if full is None:
                    raise RuntimeError('流式响应为空')
                _round_rsn = full.get('reasoning_content') or ''
                # 记录 API 用量（v6.40 fix：stream_options.include_usage 后流式响应带 usage）
                if full.get('usage'):
                    try:
                        self._record_api_usage({'usage': full['usage']}, fallback_model=cur_model)
                    except Exception as _exc:
                        _silent_log('_post_stream:2170', _exc)   # v6.54
                msg = {
                    'role': 'assistant',  # v6.40 fix：缺 role 导致工具调用后第二轮请求 400（DeepSeek 报 role 错误）
                    'content': full.get('content') or '',
                    'tool_calls': full.get('tool_calls'),
                    'reasoning_content': full.get('reasoning_content') or '',
                }
                self.stream_done_signal.emit()
                messages.append(msg)

                # 检查是否有工具调用
                tool_calls = msg.get('tool_calls') or []
                content = (msg.get('content') or '').strip()
                if not tool_calls:
                    if content:
                        final_reply = content
                        break
                    # content 为空：重试（不带工具强制纯文本回复）
                    if empty_retries < 2:
                        empty_retries += 1
                        data2 = jsonlib.dumps({
                            'model': cur_model,
                            'messages': messages[:-1] + [{'role': 'user', 'content': '请用简短中文回复上一条消息（不要调用工具）'}],
                            'max_tokens': min(4096, int(getattr(self, 'max_tokens', 4096) or 4096)),  # v6.53：原先写死 500 会截断
                            # v6.62：空回复属于“该直接说话”的场景，关掉思考直接出正文，省 token 也省时
                            'thinking': {'type': 'disabled'},
                        }).encode()
                        result2 = _post(data2, '正在思考…', 'Thinking…')
                        final_reply = (result2['choices'][0]['message'].get('content') or '').strip() or '（我刚才卡壳了，换个说法再问我一次？）'
                        break
                    final_reply = '（我刚才卡壳了，换个说法再问我一次？）'
                    break

                # 执行工具
                for tc in tool_calls:
                    fn = tc['function']
                    name = fn['name']
                    args = jsonlib.loads(fn.get('arguments') or '{}')
                    is_en = getattr(self, 'language', 'zh') == 'en'
                    st = TOOL_STATUS.get(name, (f'正在执行 {name}', f'Running {name}'))
                    self.ai_status_signal.emit((st[1] if is_en else st[0]) + '…')
                    result_text = self._execute_tool(name, args)
                    # v3.6：把工具调用挂到思考树（工具是当轮的子节点）
                    try:
                        if result_text != '__CHOICES__':
                            self.tool_trace_signal.emit(
                                str(name), str(result_text or '')[:400])
                    except Exception as _exc:
                        _silent_log('tool_trace:emit', _exc)
                    if result_text == '__CHOICES__':
                        # v6.30 情感选项：保留 AI 简短正文，暂停对话流等用户点击
                        final_reply = (msg.get('content') or '').strip()
                        self._choices_requested = True
                        break
                    messages.append({
                        'role': 'tool',
                        'tool_call_id': tc['id'],
                        'content': result_text,
                    })
                if getattr(self, '_choices_requested', False):
                    break

            # 2026-11-01：本轮若在没有「下一个回合边界」的情况下结束（模型直接给终稿，
            #   或空回复/异常退出），收件箱里的引导就永远没人取 ⇒ 用户以为说了、实际没生效。
            #   一律转成排队任务并明确告知，**不丢消息**。
            try:
                if not aborted:
                    self._settle_leftover_guides()
            except Exception as _exc:
                _silent_log('_ai_worker:settle_guides', _exc)

            if final_reply is None and not aborted:
                # 工具轮次耗尽但没生成文本回复：强制不带工具重试一次
                self.ai_status_signal.emit('正在整理结果…' if getattr(self, 'language', 'zh') != 'en' else 'Preparing result…')
                try:
                    data3 = jsonlib.dumps({
                        'model': cur_model,
                        'messages': messages + [{'role': 'user', 'content': '请用简短中文总结一下刚才的处理结果（不要调用工具）'}],
                        'max_tokens': min(4096, int(getattr(self, 'max_tokens', 4096) or 4096)),  # v6.53：原先写死 300 会截断
                    }).encode()
                    result3 = _post(data3, '正在整理结果…', 'Preparing result…')
                    final_reply = (result3['choices'][0]['message'].get('content') or '').strip()
                except Exception:
                    final_reply = None
                if not final_reply:
                    final_reply = '（刚才分析到一半走神了，换个问法再试一次？）'

            # 保存到对话记忆（占位/错误回复不存；user 消息已在开头保存，此处只存 assistant）
            if final_reply and not final_reply.startswith('（'):
                # v6.40 fix：上下文存剥标签后的回复（原始含[emotion:xxx]会污染上下文+被AI模仿输出）
                _clean_reply = self._strip_emotion_tags(final_reply)[0]
                self.chat_history_msgs.append({'role': 'assistant', 'content': _clean_reply})
                # v6.62：记下本轮思考内容（下次带 tools 的请求会回传给模型）
                self._remember_reasoning(_clean_reply, _round_rsn)
            # v6.30 好感度：对话完成事件（占位/错误回复不计）
            if final_reply and not final_reply.startswith('（'):
                try:
                    self._handle_affection(self.affection.trigger(self.current, 'chat'))
                except Exception as _exc:
                    _silent_log('_post_stream:2248', _exc)   # v6.54
            if getattr(self, '_ai_generation', 0) != getattr(self, '_cur_gen', -1):
                return  # v6.43：已被新任务取代，静默丢弃本次回复
            self.ai_reply_signal.emit(final_reply)
            # v6.63：语音朗读（P0）—— 默认关；开着的话读一遍刚刚这句话
            self._speak_reply(final_reply)   # v6.63
            self._voice_summary = ''          # v6.76：摘要只对当前这一轮有效
            # v6.41 自动记忆抽取（低频：间隔 30 分钟且 ≥4 轮对话）
            try:
                self._maybe_extract_memory()
            except Exception as _exc:
                _silent_log('_post_stream:2256', _exc)   # v6.54
        except Exception as e:
            # 400 等 HTTP 错误：把响应体里的具体原因提出来，交 pet_diagnosis 做四段归因（L2 v0）
            detail = ''
            try:
                import urllib.error as _ue
                if isinstance(e, _ue.HTTPError):
                    body = e.read().decode('utf-8', 'replace')
                    detail = body
                    try:
                        detail = jsonlib.loads(body).get('error', {}).get('message') or body[:200]
                    except Exception as _exc:
                        _silent_log('_post_stream:2267', _exc)   # v6.54
            except Exception as _exc:
                _silent_log('_post_stream:diag', _exc)   # 归因取数失败不影响原报错路径
            # L2 + L5 + v1-B：一次归因 → 既写审计（L5）又经**唯一出口**渲染四段卡片（L2）
            # v1-B 弃权处置：本轮若已被 /stop 顶替 → 不计入判错统计、不弹卡 ✗
            _stale = self._task_is_stale()
            _d = _audit_failure(e, detail=detail, context='对话', count=not _stale)
            if _stale:
                _silent_log('_post_stream:yielded', e)     # 弃权：只留痕，不出卡
            else:
                _st = self._notify_failure_card(_d, gen=self._card_gen(), source='_post_stream')
                if _st == 'error':
                    # 兜底：归因/出口不可用时，仍按旧文案报错（不静默失败）
                    self.ai_reply_signal.emit(f'（AI 出错了：{e}）')
        finally:
            # v6.43b：仅当代任务清 busy，然后自动执行队列下一任务（FCFS）
            # v6.53：被 /stop 顶替的旧线程，退出后再接续队列（_stop_ai 只置 _pending_resume）
            cur_gen_ok = getattr(self, '_ai_generation', 0) == getattr(self, '_cur_gen', -1)
            if cur_gen_ok or getattr(self, '_pending_resume', False):
                self._pending_resume = False
                self._ai_busy = False
                self._cur_task_text = None
                try:
                    self._refresh_task_sidebar()
                except Exception as _exc:
                    _silent_log('_post_stream:2284', _exc)   # v6.54
                self._next_task()

    EMOTION_STATE_MAP = {
        'happy': 'happy', 'excited': 'excited', 'calm': 'idle',
        'thinking': 'thinking', 'sleep': 'sleep', 'tired': 'sleep',
        'shy': 'shy', 'angry': 'angry', 'sad': 'sad', 'cry': 'sad',
    }
    EMOTION_EMOJI_MAP = {
        'happy': '😊', 'excited': '🎉', 'calm': '😌',
        'thinking': '🤔', 'sleep': '💤', 'tired': '😪',
        'shy': '😳', 'angry': '😠', 'sad': '😢', 'cry': '😭',
    }

    @staticmethod
    def _strip_emotion_tag(text):
        """剥离文本中的 [emotion:xxx] / [emotion=xxx] 标签，返回 (剥离后的文本, 情绪名或None)
        （实现已搬至 pet_bubble.strip_emotion_tag）"""
        return pb.strip_emotion_tag(text)
    def _apply_emotion(self, emotion):
        """应用情绪：切立绘 + emoji 气泡 + 定时恢复（10 秒，可重启不叠加）"""
        if self.sleeping:
            return  # 睡觉时不切情绪立绘（AI 回复照常显示，但立绘保持睡眠图）
        target_state = self.EMOTION_STATE_MAP.get(emotion)
        if not target_state:
            return
        # v6.79 缺陷 74④：补 state —— 原先只渲染不设 state，5 秒表情期内 state 仍是 'idle'，
        # blink_tick/_blend_end 会按 idle 提前把情绪图刷回待机（与 _special_reaction 同类竞态）
        self.state = target_state
        self.phase = 0
        self._show_state_image(target_state)
        self.show_emotion(self.EMOTION_EMOJI_MAP.get(emotion, '✨'), 2000)
        if self._emotion_restore_timer is None:
            self._emotion_restore_timer = QTimer(self)
            self._emotion_restore_timer.setSingleShot(True)
            self._emotion_restore_timer.timeout.connect(self._restore_state_after_emotion)
        self._emotion_restore_timer.start(5000)  # 表情持续 5 秒后恢复 idle

    # ---------- v6.40 真流式渲染（思考+正文同卡片，AutoClaw 风格） ----------
    def _chat_type_stream_begin(self):
        """流式渲染开始：创建气泡（思考折叠区 + 正文流式区）"""
        # v6.76：增量渲染的进度跟踪（每个气泡重新计数）
        self._stream_done_blocks = 0
        self._stream_last_render = 0.0
        self._stream_render_len = 0
        import datetime as _dt
        ts = _dt.datetime.now().strftime('%m-%d %H:%M')
        self._remove_status_line()
        self._chat_type_bubble, self._chat_type_content = self._new_bubble('桌宠', ts, is_user=False, text='')
        # 思考折叠区（同卡片顶部，AutoClaw 风格）
        # v3.6（2026-11-06）：由「单按钮 + 单 label」改为**树** ——
        #   父 = 第 N 轮推理，子 = 工具调用（可继续下分到工具结果）；
        #   某轮完成 → 该轮收起；整棵树完成 → 根收起（其下子节点随之不可见）。
        # ⛔ 外部折叠按钮仍用 QPushButton 且文字格式不变（💭 思考过程 ▼/▶）：
        #   regression_test 的 B2/B3/B5 与 ui_probe 都按这个文案/行为断言。
        thinking_label = None
        trace_tree = None
        self._trace_tree = None
        try:
            import chat_trace as _ct
            trace_tree = _ct.TraceTree(
                self,
                title='💭 思考过程',
                node_style_cb=lambda _w: (
                    'color:%s; font-size:12px; background:%s;'
                    ' border-radius:6px; padding:4px;'
                    % (self._tk('ui_status_text'), self._tk('ui_input_bg'))),
                on_expand_changed=self._trace_on_expand)
            # 根节点的按钮由外部 QPushButton 代替（两者都控同一件事）
            trace_tree.root.button.setVisible(False)
            trace_tree.set_expanded(True)
            self._trace_tree = trace_tree
        except Exception as _exc:
            _silent_log('_chat_type_stream_begin:trace', _exc)
        try:
            head = self._chat_type_bubble.layout().itemAt(0).layout()
            thinking_toggle = QPushButton('💭 思考过程 ▼')
            self._set_themed_qss(thinking_toggle, lambda: (
                'QPushButton { background:transparent; color:%s; border:none;'
                ' font-size:11px; padding:0; text-align:left; }'
                'QPushButton:hover { color:%s; }'
                % (self._tk('ui_status_text'), self._tk('ui_accent_soft'))))
            thinking_toggle.setCursor(Qt.PointingHandCursor)
            thinking_toggle._collapsed = False

            def _toggle():
                # v6.40 fix：闭包捕获本气泡局部变量（旧代码引用 self._thinking_* 最新值，
                # 导致多轮对话后旧气泡的折叠按钮操作的是最新气泡——旧对话无法折叠）
                collapsed = not getattr(thinking_toggle, '_collapsed', False)
                thinking_toggle._collapsed = collapsed
                if trace_tree is not None:
                    trace_tree.set_expanded(not collapsed)   # 树根收起 = 所有轮次不可见
                elif thinking_label is not None:
                    thinking_label.setVisible(not collapsed)
                thinking_toggle.setText('💭 思考过程 ▶' if collapsed else '💭 思考过程 ▼')

            thinking_toggle.clicked.connect(_toggle)
            head.insertWidget(2, thinking_toggle)
            # 收起后的摘要（「2 轮 · 1 次工具」）单放一个 label：
            #   不改按钮文字，既有测试按 `text().endswith('▶')` 断言，改文案会误伤。
            summary_lbl = QLabel('')
            self._set_themed_qss(summary_lbl, lambda: (
                'color:%s; font-size:11px;' % self._tk('ui_status_text')))
            head.insertWidget(3, summary_lbl)
            self._think_summary_lbl = summary_lbl
            head.insertStretch(4, 1)
            # 把本气泡的按钮/摘要绑到本气泡的树上（回调据此更新，不串到别的气泡）
            if trace_tree is not None:
                trace_tree.owner_toggle = thinking_toggle
                trace_tree.owner_summary = summary_lbl
            self._thinking_toggle = thinking_toggle
            self._thinking_collapsed = False
        except Exception:
            self._thinking_toggle = None
        if trace_tree is not None:
            self._chat_type_content.addWidget(trace_tree)
        else:
            # 树建不起来时的兜底：老的单 label（至少不丢思考内容）
            thinking_label = QLabel('')
            thinking_label.setWordWrap(True)
            thinking_label.setTextFormat(Qt.PlainText)
            self._set_themed_qss(thinking_label, lambda: (
                'color:%s; font-size:12px; background:%s; border-radius:6px; padding:6px;'
                % (self._tk('ui_status_text'), self._tk('ui_input_bg'))))
            thinking_label.hide()  # 无思考时不占位
            self._chat_type_content.addWidget(thinking_label)
            self._thinking_label = thinking_label
        # 正文流式区
        self._stream_label = QLabel('')
        self._stream_label.setWordWrap(True)
        self._stream_label.setTextFormat(Qt.PlainText)
        self._set_themed_qss(self._stream_label,
                             lambda: f'color:{self._tk("bubble_text")}; font-size:14px;')
        self._chat_type_content.addWidget(self._stream_label)
        self._chat_scroll_bottom(force=False)   # 2026-10-27：在途刷新不打扰翻阅
        self._stream_active = True

    def _strip_emotion_tags(self, combined):
        """过滤 emotion 控制标签（跨 chunk 安全）。返回 (清理文本, 未闭合尾缀, 提取到的情绪列表)
        （实现已搬至 pet_bubble.strip_emotion_tags）"""
        return pb.strip_emotion_tags(combined)
    def _on_stream(self, chunk):
        """主线程槽：流式正文 chunk → 直接渲染（真流式，无卡顿）"""
        try:
            if not self._stream_active:
                # v3.6：同一轮内的续写先复用已有 label。
                #   `_on_stream_done` 在每次轮请求前都会发（清状态行用），它把 active 置 False，
                #   但不该因此重建控件 —— 旧实现就这么干，结果每轮多一个空 label（实测）。
                _lb = getattr(self, '_stream_label', None)
                _can_reuse = False
                try:
                    _can_reuse = (_lb is not None and _lb.parent() is not None)
                except Exception as _exc:
                    # Qt 对象已销毁时 .parent() 会抛 RuntimeError —— 不复用即可，但要留痕
                    # （tests/test_silent_guard.py 明令禁止新增静默点）
                    _silent_log('_on_stream:reuse_check', _exc)
                    _can_reuse = False
                if _can_reuse:
                    pass                     # 复用本气泡里已有的正文 label
                elif (getattr(self, '_thinking_label', None) is not None
                        and getattr(self, '_chat_type_content', None) is not None
                        and self._thinking_label.parent() is not None):
                    # v6.40 fix：工具调用轮次续用——思考区已在本气泡，复用气泡只重建正文 label
                    self._stream_label = QLabel('')
                    self._stream_label.setWordWrap(True)
                    self._stream_label.setTextFormat(Qt.PlainText)
                    self._set_themed_qss(self._stream_label,
                                         lambda: f'color:{self._tk("bubble_text")}; font-size:14px;')
                    self._chat_type_content.addWidget(self._stream_label)
                else:
                    self._chat_type_stream_begin()
                self._stream_active = True
            # v6.41 fix：正文渲染即标记（reasoning 先触发 begin 后 content 到达也必须标记，
            # 否则 _display_ai_reply 误走非流式分支 → 正文重复打字机渲染 + 情感选项不弹出）
            self._stream_rendered = True
            combined = getattr(self, '_stream_pending', '') + chunk
            cleaned, pending, emotions = self._strip_emotion_tags(combined)
            self._stream_pending = pending
            for emo in emotions:
                try:
                    self._apply_emotion(emo)
                except Exception as _exc:
                    _silent_log('_on_stream:2397', _exc)   # v6.54
            if not cleaned:
                return
            self._stream_text += cleaned
            if self._stream_label is not None:
                # v3.6 fix：只显示「富文本块还没画到的尾巴」——
                #   原先 setText(self._stream_text) 在增量重渲染之后会把**全文**再塞一遍，
                #   而富文本块已经把前几块画过了 ⇒ 气泡里内容重复（Owner 报的“渲染不完全”）。
                self._stream_label.setText(self._stream_text[getattr(self, '_stream_render_len', 0):])
                self._chat_scroll_bottom(force=False)   # 2026-10-27：每个 chunk 都滚会把用户拉回
            # ★ v6.76 增量 markdown 渲染：不等全文，按“整块+节流”边出边渲染
            self._maybe_incremental_render()
        except Exception as _exc:
            _silent_log('_on_stream:2405', _exc)   # v6.54

    def _stream_new_label(self):
        """建一个新的流式正文 label（重渲染后需要重建，因为重渲染会清掉布局里的控件）"""
        lb = QLabel('')
        lb.setWordWrap(True)
        lb.setTextFormat(Qt.PlainText)
        self._set_themed_qss(lb, lambda: f'color:{self._tk("bubble_text")}; font-size:14px;')
        content = getattr(self, '_chat_type_content', None)
        if content is not None:
            content.addWidget(lb)
        return lb

    def _maybe_incremental_render(self):
        """增量渲染（v6.76）——使用者反馈“想边输出边渲染”

        策略（保守、不打扰流式手感）：
          · 只在正文里出现 markdown 迹象时才做（纯文本仍走快路径）
          · 只在“已完成块数增加”时做（块级提交，不会每字重渲染）
          · 硬限流：最快每 200ms 一次（避免长回复时把主线程抽干）
        重渲染会清掉布局里的正文控件（含流式 label）→ 重建一个空 label 继续接后续 chunk。
        """
        import time as _t
        try:
            text = getattr(self, '_stream_text', '') or ''
            if not text.strip() or not self._has_md_markup(text):
                return
            blocks = self._split_rich_blocks(text, with_span=True)
            done_blocks = max(0, len(blocks) - 1)      # 最后一块可能还没写完 → 先不提交
            # v3.6：但「最后一块已闭合的代码块」是例外 —— 围栏已收尾就不算半成品。
            #   不把这种算完成，代码块要等到下一块内容出现才渲染成卡片，
            #   流式期间会多一段「围栏原样显示」的空窗（test_incremental_render 实测）。
            if blocks:
                _k, _c, _s0, _s1 = blocks[-1]
                _seg = text[_s0:_s1]
                if (_k == 'code' and _seg.rstrip().endswith('```')
                        and _seg.count('```') >= 2):
                    done_blocks = len(blocks)
            if done_blocks <= 0 or done_blocks <= getattr(self, '_stream_done_blocks', 0):
                return
            now = _t.monotonic()
            if now - getattr(self, '_stream_last_render', 0.0) < 0.2:
                return
            # v3.6 fix：只渲染**已完成块**，尾巴（含未闭合的代码块/表格）留给流式 label。
            #   cut = 最后一个已完成块在原文中的结束位置。
            #   原先 _rerender_rich(text) 传全文 ⇒ 未闭合的代码块也被画成代码卡，
            #   后续 chunk 又把剩余原文当普通文本输出 ⇒ 代码被切成两半。
            cut = blocks[done_blocks - 1][3]
            self._stream_done_blocks = done_blocks
            self._stream_last_render = now
            self._rerender_rich(text[:cut])
            # 重渲染清掉了所有正文控件 → 重建流式 label 接着接 chunk
            self._stream_label = self._stream_new_label()
            self._stream_render_len = cut
            self._stream_label.setText(text[cut:])
            self._chat_scroll_bottom(force=False)   # 2026-10-27：同 _on_stream
        except Exception as _exc:
            _silent_log('_maybe_incremental_render', _exc)

    def _on_reasoning(self, chunk):
        """主线程槽：流式思考 chunk → 同卡片灰色思考区（可折叠）；过滤 emotion 标签"""
        try:
            if self._thinking_label is None:
                self._chat_type_stream_begin()
                self._stream_rendered = True
            # v3.6：没有轮次信息（直接调本方法、不经 worker 的场景，如回归脚本 B2/B5）
            #   归到第 1 轮，否则 _thinking_label 一直是 None → 思考内容读不到。
            if self._thinking_label is None and getattr(self, '_trace_tree', None) is not None:
                self._on_round_begin(1)
            if self._thinking_label is None:
                return
            combined = getattr(self, '_thinking_pending', '') + chunk
            cleaned, pending, _emotions = self._strip_emotion_tags(combined)
            self._thinking_pending = pending
            if not cleaned:
                return
            # v3.6：写进「当前轮」节点（而不是一直往同一个 label 追加）
            #   多轮工具调用时，旧实现会把两轮思考粘成一段（实测：
            #   「轮1思考：…轮2思考：…」），没法分层。
            node = self._trace_current_node()
            if node is not None:
                node.append_text(cleaned)
            else:
                if not self._thinking_label.isVisible():
                    self._thinking_label.show()
                self._thinking_label.setText('💭 ' + self._thinking_label.text()[2:] + cleaned)
            self._chat_scroll_bottom(force=False)   # 2026-10-27：思考流也不打扰
        except Exception:
            pass

    # ---------- v3.6：思考过程树（轮次 + 工具） ----------
    def _trace_on_expand(self, tree):
        """树的根展开态变了 → 同步**该气泡**的按钮箭头 + 摘要

        ⚠ 不能取 `self._thinking_toggle`：那是**最新气泡**的按钮。
        多气泡时点旧气泡会改到新气泡的按钮（regression_test B3 实测就是这个）。
        所以每个气泡把自己的按钮/摘要 label 绑在树对象上（owner_toggle / owner_summary）。
        """
        try:
            expanded = bool(getattr(getattr(tree, 'root', None), 'expanded', False))
            tog = getattr(tree, 'owner_toggle', None)
            if tog is not None:
                tog._collapsed = not expanded
                tog.setText('💭 思考过程 ▼' if expanded else '💭 思考过程 ▶')
            lbl = getattr(tree, 'owner_summary', None)
            if lbl is not None:
                sm = getattr(getattr(tree, 'root', None), 'summary', '') or ''
                lbl.setText('' if expanded else sm)
        except Exception as _exc:
            _silent_log('_trace_on_expand', _exc)

    def _trace_current_node(self):
        """当前轮的树节点；没有树就返回 None（走老的单 label 路径）"""
        tree = getattr(self, '_trace_tree', None)
        n = getattr(self, '_trace_round', 0)
        if tree is None or not n:
            return None
        return tree.round_node(n)

    def _on_round_begin(self, n):
        """agent 循环每轮开始（worker 线程 emit，主线程执行）

        轮次是思考过程唯一的可靠父子切分点（reasoning 本身无结构），
        见 chat_trace 模块头的说明。
        """
        import time as _t
        try:
            n = int(n)
            if getattr(self, '_trace_tree', None) is None:
                self._chat_type_stream_begin()
                self._stream_rendered = True
            tree = self._trace_tree
            if tree is None:
                return
            prev = getattr(self, '_trace_round', 0)
            # 上一轮还没收尾（正常流程不会，兜底）：先按耗时收起来
            if prev and prev != n:
                t0 = getattr(self, '_trace_round_t0', 0.0)
                tree.end_round(prev, seconds=(_t.monotonic() - t0) if t0 else None)
            node = tree.begin_round(n)
            prev_round = getattr(self, '_trace_round', 0)
            self._trace_round = n
            self._trace_round_t0 = _t.monotonic()
            # v3.6：新一轮 → 正文从零开始（旧的留在气泡里不动）。
            #   原先 `_stream_text` 跨轮累积，新 label 一建出来就带着上一轮全文 ⇒ 重复。
            if n > 1 and prev_round != n:
                self._stream_text = ''
                self._stream_render_len = 0
                self._stream_done_blocks = 0
                self._stream_last_render = 0.0
                self._stream_pending = ''
                self._stream_label = None
                self._stream_active = False
            self._thinking_label = node.label      # 探针/旧路径读它 = 当前轮内容
            # 新一轮开始 → 展开，让使用者看见实时推理
            tree.set_expanded(True)
            tog = getattr(self, '_thinking_toggle', None)
            if tog is not None:
                tog._collapsed = False
                tog.setText('💭 思考过程 ▼')
        except Exception as _exc:
            _silent_log('_on_round_begin', _exc)

    def _on_tool_trace(self, name, result):
        """在当轮节点下挂一个工具子节点（名 + 结果摘要）"""
        try:
            node = self._trace_current_node()
            if node is None:
                return
            summary = str(result or '').replace('\n', ' ').strip()
            if len(summary) > 40:
                summary = summary[:40] + '…'
            child = node.add_child('调用 %s' % str(name or '工具'), expanded=False,
                                   summary=summary)
            child.set_text(str(result or '')[:2000])
        except Exception as _exc:
            _silent_log('_on_tool_trace', _exc)

    def _on_stream_done(self):
        """主线程槽：流式结束（清状态行；思考区保留在卡片内可折叠）"""
        self._stream_active = False
        # flush 残留 pending（若流结束时仍未凑成标签 → 是普通文本，显示出来）
        # ⚠ 2026-10-27：残片可能是被扣住的 `<say_bubble>…`（等闭合标签）。
        #   收尾时若仍不闭合，它就不是正常正文 —— 必须先把标签本身剥掉再显示，
        #   否则「代码漏在聊天里」会从这条缝里再漏一次。
        if getattr(self, '_stream_pending', ''):
            _flush_tail = pb.strip_say_bubble(self._stream_pending)
            self._stream_pending = ''
            if _flush_tail:
                self._stream_text += _flush_tail
                if self._stream_label is not None:
                    # v3.6：只补未渲染的尾巴（原先 setText 全文 ⇒ 与富文本块重复）
                    self._stream_label.setText(
                        self._stream_text[getattr(self, '_stream_render_len', 0):])
                    self._chat_scroll_bottom(force=False)   # 2026-10-27：收尾刷新同样按跟随态
        if getattr(self, '_thinking_pending', ''):
            _think_tail = pb.strip_say_bubble(self._thinking_pending)
            self._thinking_pending = ''
            if _think_tail and self._thinking_label is not None:
                self._thinking_label.setText('💭 ' + self._thinking_label.text()[2:] + _think_tail)
        # v3.6：**不**清 `_stream_label` 引用 —— 同一轮内还有 chunk 要续写（见 _on_stream），
        #   清掉会让 _on_stream 每轮新建 label，旧 label（往往是空的）留在布局里堆积。
        #   实测多点一行这个赋值，多轮工具调用后正文区会多出一个空 label。
        try:
            self._remove_status_line()
        except Exception:
            pass

    # ---------- v6.40 流式富文本恢复 ----------
    @staticmethod
    def _looks_like_table(text):
        """粗略判断：多行且含管道符的表格（拆至 chat_render.looks_like_table）"""
        return looks_like_table(text)

    def _rerender_rich(self, text):
        """流式结束后：把纯文本气泡重渲染为富文本（代码卡/表格卡，含复制按钮）"""
        content = getattr(self, '_chat_type_content', None)
        if content is None:
            return
        thinking = getattr(self, '_thinking_label', None)
        # v3.6：思考区现在是树 —— 要保护的是整棵树（label 只是树里某个节点的一部分）。
        #   只保 label 会把树的根控件 deleteLater 掉 ⇒ 折叠区在重渲染后整个消失。
        trace_tree = getattr(self, '_trace_tree', None)
        while content.count():
            item = content.takeAt(0)
            w = item.widget()
            if w is thinking or (trace_tree is not None and w is trace_tree):
                continue  # v6.40 fix：思考区保留，不被重渲染清掉（否则折叠后无法展开）
            if w:
                w.deleteLater()
        blocks = self._split_rich_blocks(text)
        for kind, c in blocks:
            self._render_one_block(content, kind, c)
        keep = trace_tree if trace_tree is not None else thinking
        if keep is not None:
            content.insertWidget(0, keep)  # 思考区保持在正文上方
            if trace_tree is None:
                thinking.setVisible(not getattr(self, '_thinking_collapsed', False)
                                    and bool(thinking.text().strip()))
        self._chat_scroll_bottom()

    def _has_md_markup(self, text):
        """判断文本里有没有需要渲染的 markdown 迹象（v6.75）

        旧逻辑只认代码块与表格 → 标题/加粗/列表在流式路径下会显示成原始 .md。
        这里把常见的行内/块级 markdown 都算上；纯文本（无标记）仍走快路径不重渲染。
        """
        s = str(text or '')
        if not s.strip():
            return False
        if '```' in s or self._looks_like_table(s):
            return True
        import re as _re
        pats = (r'\*\*[^*\n]+\*\*',      # **加粗**
                r'(?m)^\s{0,3}#{1,6}\s+\S',  # # 标题
                r'(?m)^\s{0,3}[-*+]\s+\S',   # - 列表
                r'(?m)^\s{0,3}\d+[.)]\s+\S',  # 1. 列表
                r'(?m)^\s{0,3}>\s+\S',        # > 引用
                r'`[^`\n]+`',             # `行内代码`
                r'\[[^\]\n]+\]\([^)\n]+\)')  # [链接](url)
        return any(_re.search(p, s) for p in pats)

    def _display_ai_reply(self, reply):
        """主线程槽：显示 AI 回复（解析情绪标签切换立绘）"""
        # v3.7：「注入但未引用」回填 —— 本次回复有没有用上注入的记忆
        try:
            _turn = getattr(self, '_mem_usage_turn', None)
            if _turn:
                musage.record_reply(_turn, reply)
                self._mem_usage_turn = None
        except Exception as _exc:
            _silent_log('_display_ai_reply:mem_usage', _exc)
        # v6.42 fix：任何回复路径先清状态行（工具轮耗尽/超时后的非流式回复会残留 ⏳）
        try:
            self._remove_status_line()
        except Exception as _exc:
            _silent_log('_display_ai_reply:2480', _exc)   # v6.54
        # 2026-10-27：模型偶尔把 say_bubble 写成正文（实测 6 条回复尾部各一个）。
        #   显示层已剥掉（pet_bubble.strip_say_bubble），这里把它**本来想要的那个气泡**补上
        #   —— 走 _tool_say_bubble 原有三道闸（长度/频次/开关），不新造接口。
        try:
            _said = pb.extract_say_bubbles(reply)
            if _said:
                self._tool_say_bubble({'text': _said[0]})
        except Exception as _exc:
            _silent_log('_display_ai_reply:say_bubble', _exc)
        # ⭐ 方案 B（Owner 2026-10-23 定）：闸门卡**同因原地替换**，不许一条条追加 ✗
        #   原因：卡片走普通 AI 回复路径 → 进 display_msgs 并落盘 → 被拦一次就多一条，
        #   实测 60 条历史里 43 条是同一张卡（真对话被顶掉）。
        _gk = self._gate_card_key_of(reply)
        if _gk:
            return self._show_gate_card(_gk, str(reply))
        if getattr(self, '_stream_rendered', False) and reply:
            # v6.40 流式已渲染正文：只记录历史 + 情绪切换，不重复打字机
            self._stream_rendered = False
            import datetime as _dt
            ts = _dt.datetime.now().strftime('%m-%d %H:%M')
            _display, emotion = self._strip_emotion_tag(reply)
            self.display_msgs.append({'who': '桌宠', 'text': str(_display), 'ts': ts})  # v6.40 fix：历史存剥标签后的正文
            if len(self.display_msgs) > 300:
                self.display_msgs = self.display_msgs[-300:]
            self._apply_emotion(emotion)
            self._save_chat_memory()  # v6.40 fix：流式路径此前跳过保存，对话历史不落盘
            try:
                self._attach_bubble_actions(self._chat_type_bubble, _display)  # v6.40 fix：复制按钮存剥标签后的正文（原始reply含[emotion:xxx]）
            except Exception as _exc:
                _silent_log('_display_ai_reply:2495', _exc)   # v6.54
            # v6.40+ 富文本恢复：含 markdown（**加粗** / 标题 / 列表 / 引用 / 链接 / 代码 / 表格）
            #   → 同气泡重渲染成富文本（复制按钮回归）
            # ★ v6.75 fix：旧条件只认 ``` 和表格 ✗ → 标题/加粗/列表这类普通 markdown
            #   在流式路径下永远是“原始 .md”（使用者的“有时不渲染”就是这个：
            #   取决于内容里有没有代码块/表格，他出选项那次内容恰好都是普通 markdown）
            #   新版：只要看出 markdown 迹象就重渲染。
            # v3.6：整轮对话结束 → 思考树 finish（根自动收起，其下轮次/工具一并不可见）
            try:
                if getattr(self, '_trace_tree', None) is not None:
                    _n = getattr(self, '_trace_round', 0)
                    _t0 = getattr(self, '_trace_round_t0', 0.0)
                    if _n and _t0:
                        import time as _tm
                        self._trace_tree.end_round(_n, seconds=_tm.monotonic() - _t0)
                    # finish() 内部经 set_expanded(False) 触发 _trace_on_expand，
                    # 自动把外部按钮箭头与摘要同步 —— 这里不再手写按钮文字
                    self._trace_tree.finish()
            except Exception as _exc:
                _silent_log('_display_ai_reply:trace_finish', _exc)
            if self._has_md_markup(_display):
                try:
                    self._rerender_rich(_display)
                except Exception as _exc:
                    _silent_log('_display_ai_reply:2501', _exc)   # v6.54
            # v6.41 fix：流式路径也渲染情感选项（AI 正文 + offer_choices 工具调用时）
            if getattr(self, '_choices_requested', False):
                self._choices_requested = False
                try:
                    self._render_choices()
                except Exception as _exc:
                    _silent_log('_display_ai_reply:2508', _exc)   # v6.54
            return
        if not reply and getattr(self, '_choices_requested', False):
            self._choices_requested = False
            self._render_choices()
            return
        display, emotion = self._strip_emotion_tag(reply)
        if emotion:
            self._apply_emotion(emotion)
        # AI 回复流式显示到聊天框（打字机效果），不弹气泡避免挡脸
        self._chat_type_start(display)
        self._play_sound('msg')
        self._save_chat_memory()

    # ---------- 聊天面板打字机（v6.15 流式显示，按 Markdown 块渲染） ----------
    @staticmethod
    def _split_md_blocks(text):
        """把 markdown 拆成渲染块（拆至 chat_render.split_md_blocks）
        （实现已搬至 pet_bubble.split_typewriter_blocks）"""
        return pb.split_typewriter_blocks(text)
    def _chat_type_start(self, text):
        """开始流式显示：拆块预渲染，逐块插入（回复到达时先清掉残留状态行）"""
        text = self._strip_emotion_tags(str(text))[0]  # v6.40 出口统一剥 emotion 标签
        self.chat_type_blocks = self._split_rich_blocks(text)  # (类型, 内容) 元组列表
        self.chat_type_index = 0
        # 记录显示历史（AI 回复全文，与面板显示同步——打字机只是动画，历史立即入栈）
        import datetime as _dt
        ts = _dt.datetime.now().strftime('%m-%d %H:%M')
        self.display_msgs.append({'who': '桌宠', 'text': str(text), 'ts': ts})
        if len(self.display_msgs) > 300:
            self.display_msgs = self.display_msgs[-300:]
        # 回复到达：自动检查代码块语法（v6.17），并清除残留状态行
        self._code_check_warning = self._check_code_blocks(text)
        self._remove_status_line()
        # 创建气泡骨架（头部 + 空内容区，逐块填充；v6.19b 传 text 使 AI 消息也有复制/存图按钮）
        self._chat_type_bubble, self._chat_type_content = self._new_bubble('桌宠', ts, is_user=False, text=str(text))
        self._chat_scroll_bottom()
        if not self.chat_type_blocks:
            return
        self.chat_type_timer.start(30)

    def _chat_type_tick(self):
        """打字机 tick：渲染一块（文本段落/代码卡片/表格卡片）"""
        if self.chat_type_index >= len(self.chat_type_blocks):
            self.chat_type_timer.stop()
            return
        kind, content = self.chat_type_blocks[self.chat_type_index]
        self._render_one_block(self._chat_type_content, kind, content)
        self.chat_type_index += 1
        self._chat_scroll_bottom(force=False)   # 2026-10-27：打字机每 tick 不打扰
        if self.chat_type_index >= len(self.chat_type_blocks):
            self.chat_type_timer.stop()
            # v6.30 打字机完成：追加待展示的选项按钮（同气泡）
            if getattr(self, '_pending_choices', None):
                self._render_choices()
            self._maybe_append_code_warning()

    def _chat_type_finish(self):
        """立即完成剩余块（新消息到达时 fast-forward）"""
        if not self.chat_type_timer.isActive():
            return
        self.chat_type_timer.stop()
        while self.chat_type_index < len(getattr(self, 'chat_type_blocks', [])):
            self._chat_type_tick()

    # ---------- 对话记忆（按角色隔离，v6.16） ----------
    def _chat_memory_path(self):
        """每个角色独立的对话历史文件"""
        return os.path.join(BASE_DIR, f'chat_memory_{self.current}.json')

    def _load_chat_memory(self):
        """从文件加载当前角色的历史对话（LLM 上下文 + 显示历史分离）——只加载数据，回显由 _echo_display_history 在面板创建后执行"""
        mem_path = self._chat_memory_path()
        try:
            if os.path.exists(mem_path):
                with open(mem_path, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                self.chat_history_msgs = data.get('messages', [])
                self.display_msgs = data.get('display', [])[-300:]
                # v6.40：净化历史数据中残留的 emotion 控制标签（旧版保存过含标签的显示历史）
                import re as _re
                for _m in self.display_msgs:
                    if isinstance(_m, dict) and _m.get('text'):
                        _m['text'] = _re.sub(r'\[emotion:[^\]]*\]', '', str(_m['text']))
                        # ⭐ 方案 B：老历史没有 gate_key 字段 ⇒ 按文本补一次（只读推断，不改文案）
                        if not _m.get('gate_key'):
                            _gk = self._gate_card_key_of(_m['text'])
                            if _gk:
                                _m['gate_key'] = _gk
        except Exception as _exc:
            _silent_log('_load_chat_memory:2593', _exc, user_facing=True)   # v1-B：记忆读失败→“它怎么不记得了”

    def _echo_display_history(self):
        """回显最近 30 条显示历史到面板（在聊天历史区创建后调用）

        ⭐ 方案 B（Owner 2026-10-23 定）：闸门卡**按因只回显最新一条** ✓
          ⭐ 原因：卡片当普通消息存进历史 ⇒ 每次开机都把旧卡重新回显 ✗
            实测 60 条里 43 条是卡（最长连续 40 条），最后 30 条里 20 条是卡
            ⇒ Owner 截图里那张「10-21 23:21」就是这么被重新显示出来的（不是新拦截）。
          ⭐ 只影响回显，**不删数据** ✓（历史文件保持原样，审计可查）
        """
        shown = self.display_msgs[-30:]
        # ⭐ 先算出「每个闸门原因在本次回显里最后出现的位置」✓
        _last_pos = {}
        for _i, _m in enumerate(shown):
            if isinstance(_m, dict) and _m.get('gate_key'):
                _last_pos[str(_m['gate_key'])] = _i
        _skipped = 0
        for _i, m in enumerate(shown):
            # ⛔ 同因旧卡（不是最新那条）→ 不回显 ✗ 但不删数据 ✓
            if isinstance(m, dict) and m.get('gate_key') and \
                    _last_pos.get(str(m['gate_key'])) != _i:
                _skipped += 1
                continue
            ts = m.get('ts', '')
            who = m.get('who', '桌宠')
            bubble, content = self._new_bubble(who, ts, is_user=(who == '我'), text=str(m.get('text', '')))
            # ⭐ 方案 B：回显时也带上 gate_key，否则重启后找不到那张卡 ✗
            if isinstance(m, dict) and m.get('gate_key'):
                bubble._gate_key = str(m.get('gate_key'))
                bubble._content_layout = content
            self._render_md_into(content, str(m.get('text', '')))
        self._display_offset = max(0, len(self.display_msgs) - len(shown))
        self._update_more_button()

    def _save_chat_memory(self):
        """保存当前角色的对话历史到文件（LLM 上下文 + 显示历史）"""
        mem_path = self._chat_memory_path()
        try:
            # 只保留最近 50 条 LLM 上下文 + 最近 300 条显示历史
            msgs = self.chat_history_msgs[-50:]
            self._atomic_write_json(mem_path, {'messages': msgs, 'display': self.display_msgs[-300:]})
        except Exception as _exc:
            _silent_log('_save_chat_memory:2614', _exc, user_facing=True)   # v1-B：记忆写失败→“它忘了”

    def _clear_chat_memory(self):
        self.chat_history_msgs = []
        self.display_msgs = []
        self._display_offset = 0
        self._save_chat_memory()
        self._clear_chat_history()
        self._update_more_button()

    def _select_msgs_dialog(self):
        """导出前选择要导出的聊天消息（可视化勾选）——返回选中的 display_msgs 子集；取消返回 None"""
        from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QTableWidget, QTableWidgetItem,
                                       QPushButton, QHeaderView, QCheckBox, QWidget, QAbstractItemView)
        msgs = self.display_msgs
        if not msgs:
            self._notify('没有可导出的聊天记录')
            return None
        is_en = getattr(self, 'language', 'zh') == 'en'
        T = self._t
        dlg = QDialog(self)
        dlg.setWindowTitle(T('export_chat'))
        dlg.resize(640, 460)
        lay = QVBoxLayout(dlg)

        table = QTableWidget(len(msgs), 4)
        table.setHorizontalHeaderLabels(['✓', T('mem_time'), T('mem_who'), T('mem_content')])
        table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        table.setColumnWidth(0, 40)
        table.setColumnWidth(1, 100)
        table.setColumnWidth(2, 60)
        table.verticalHeader().setVisible(False)
        table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        checks = []
        for i, m in enumerate(msgs):
            cb = QCheckBox()
            cb.setChecked(True)
            w = QWidget()
            from PySide6.QtWidgets import QHBoxLayout as _HL
            hl = _HL(w)
            hl.addWidget(cb)
            hl.setAlignment(Qt.AlignCenter)
            hl.setContentsMargins(0, 0, 0, 0)
            table.setCellWidget(i, 0, w)
            checks.append(cb)
            table.setItem(i, 1, QTableWidgetItem(m.get('ts', '')))
            table.setItem(i, 2, QTableWidgetItem(m.get('who', '桌宠')))
            text = str(m.get('text', '')).replace('\n', ' ')
            table.setItem(i, 3, QTableWidgetItem(text[:60] + ('…' if len(text) > 60 else '')))
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        lay.addWidget(table, 1)

        def set_all(v):
            for c in checks:
                c.setChecked(v)

        def set_who(who):
            for i, m in enumerate(msgs):
                checks[i].setChecked(m.get('who') == who)

        top = QHBoxLayout()
        b_all = QPushButton(T('mem_select_all'))
        b_all.clicked.connect(lambda: set_all(True))
        b_none = QPushButton(T('mem_select_none'))
        b_none.clicked.connect(lambda: set_all(False))
        b_me = QPushButton(T('mem_select_me'))
        b_me.clicked.connect(lambda: set_who('我'))
        b_pet = QPushButton(T('mem_select_pet'))
        b_pet.clicked.connect(lambda: set_who('桌宠'))
        for b in (b_all, b_none, b_me, b_pet):
            top.addWidget(b)
        top.addStretch(1)
        lay.addLayout(top)

        bottom = QHBoxLayout()
        label = QTableWidgetItem if False else None
        b_ok = QPushButton(T('mem_export'))
        b_cancel = QPushButton('✕')
        bottom.addStretch(1)
        bottom.addWidget(b_ok)
        bottom.addWidget(b_cancel)
        lay.addLayout(bottom)

        def update_count():
            """按钮显示选中条数；0 条时禁用"""
            sel = sum(1 for c in checks if c.isChecked())
            b_ok.setText(T('mem_export') + f' ({sel})')
            b_ok.setEnabled(sel > 0)

        for c in checks:
            c.toggled.connect(update_count)
        update_count()

        result = {'selected': None}

        def on_ok():
            result['selected'] = [m for m, c in zip(msgs, checks) if c.isChecked()]
            dlg.accept()

        b_ok.clicked.connect(on_ok)
        b_cancel.clicked.connect(dlg.reject)
        dlg.exec()
        return result['selected']

    def _export_chat(self):
        """导出聊天记录——先可视化勾选要导出的消息，再选保存位置（默认 聊天记录/ 文件夹）"""
        try:
            import datetime as _dt
            from PySide6.QtWidgets import QFileDialog
            msgs = self._select_msgs_dialog()
            if msgs is None:
                return  # 用户取消选择
            if not msgs:
                self._notify('未选择任何消息')
                return
            # 默认导出目录：BASE_DIR/聊天记录/（不存在则创建）
            export_dir = os.path.join(BASE_DIR, '聊天记录')
            os.makedirs(export_dir, exist_ok=True)
            default_name = f'聊天记录_{_dt.datetime.now().strftime("%Y%m%d_%H%M%S")}.txt'
            default_path = os.path.join(export_dir, default_name)
            path, _ = QFileDialog.getSaveFileName(
                self, '导出聊天记录', default_path, '文本文件 (*.txt)')
            if not path:
                return  # 用户取消保存
            # v6.53：改为原子写（先写临时文件再替换，防导出中途失败留下半截文件）
            import re as _rex
            _buf = [f'DeepSeek 桌宠聊天记录（导出时间 {_dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")}，共 {len(msgs)} 条）\n',
                    '=' * 40 + '\n']
            for m in msgs:
                who = m.get('who', '桌宠')
                c = (m.get('text') or '').strip()
                ts = m.get('ts', '')
                if c:
                    c = _rex.sub(r'\[emotion:[a-z_]+\]?\s*', '', c)
                    _buf.append(f'[{ts}] {who}: {c}\n')
            _atomic_write_text(path, ''.join(_buf))
            self._notify(f'📤 已导出 {len(msgs)} 条：{path}')
        except Exception as e:
            self._notify(f'导出失败：{e}')

    def _scan_live2d_models(self):
        """扫描 assets/live2d/ 下所有含 model3.json 的模型目录，返回 {目录名: 路径}"""
        result = {}
        root = os.path.join(BASE_DIR, 'assets', 'live2d')
        if os.path.isdir(root):
            for d in os.listdir(root):
                sub = os.path.join(root, d)
                if os.path.isdir(sub):
                    for f in os.listdir(sub):
                        if f.endswith('.model3.json'):
                            result[d] = os.path.join(sub, f)
                            break
        return result

    def _live2d_model_path(self):
        """当前配置的 Live2D 模型路径（不存在则回退第一个可用）"""
        models = self._scan_live2d_models()
        name = getattr(self, 'live2d_model', 'mao')
        if name in models:
            return models[name]
        if models:
            self.live2d_model = next(iter(models))
            return models[self.live2d_model]
        return None

    def _l2d_unavailable_reason(self):
        """Live2D 起不来的**具体原因**（用于提示，不许静默）—— 2026-10-25

        为什么单独一个函数：原先 `_create_l2d_embedded` 里三处
        `except Exception: return None` 把原因全吞了，调用方只能给
        「缺少 live2d-py 或模型文件」这种笼统话术。

        而便携版的真相更具体：`_internal/live2d/v3/` 里只有 `_v3cpp.pyd`，
        缺 `__init__.py` / `lapp_model.py` / `params.py`，也没有 pyopengl。
        Python 会把没有 `__init__.py` 的目录当 namespace package ⇒
        `import live2d.v3` **成功**，`init()` 才炸。若还按老话术提示
        「去 pip install」，便携版用户根本没有 pip，那是条死路。
        所以这里把四种情况分开说，并区分便携版与源码运行。
        """
        model_path = self._live2d_model_path()
        if model_path is None or not os.path.exists(model_path):
            return '模型文件不存在（assets/live2d/）'
        try:
            import live2d.v3 as _l2d
        except Exception as _exc:
            _silent_log('_l2d_unavailable_reason', _exc)   # 留痕：不许静默吞
            if getattr(sys, 'frozen', False):
                return ('便携版不含 Live2D 运行时（需从源码运行并安装 '
                        'live2d-py + pyopengl）')
            return '未安装 live2d-py（pip install live2d-py pyopengl）'
        if not hasattr(_l2d, 'init') or not hasattr(_l2d, 'LAppModel'):
            return ('live2d 包不完整（缺 __init__.py / lapp_model.py），'
                    '请重装 live2d-py')
        return ''

    def _create_l2d_embedded(self):
        """创建内嵌 Live2D 显示部件（透明 GL，替代静态立绘区域）

        2026-10-25：失败原因一律落到 `self._l2d_fail_msg`。
        原先三处 `except Exception: return None` 把原因吞掉，调用方无从解释。
        """
        self._l2d_fail_msg = ''
        model_path = self._live2d_model_path()
        if model_path is None or not os.path.exists(model_path):
            self._l2d_fail_msg = '模型文件不存在（assets/live2d/）'
            return None
        try:
            import live2d.v3 as live2d
            from PySide6.QtOpenGLWidgets import QOpenGLWidget
        except Exception as _exc:
            _silent_log('_create_l2d_embedded.import', _exc)
            self._l2d_fail_msg = (self._l2d_unavailable_reason()
                                  or ('依赖导入失败：%s' % _exc))
            return None
        # namespace package 陷阱：打包不全时 import 不报错，方法却根本不存在
        if not hasattr(live2d, 'init') or not hasattr(live2d, 'LAppModel'):
            self._l2d_fail_msg = ('live2d 包不完整（缺 __init__.py / '
                                  'lapp_model.py），请重装 live2d-py')
            return None
        if not getattr(self, '_l2d_inited', False):
            try:
                live2d.init()
                self._l2d_inited = True
            except Exception as _exc:
                _silent_log('_create_l2d_embedded.init', _exc)
                self._l2d_fail_msg = 'live2d.init() 失败：%s' % _exc
                return None

        class L2DPet(QOpenGLWidget):
            def __init__(self, pet, parent=None):
                super().__init__(parent)
                self.pet = pet
                self.model = None
                self.t = 0
                self._look = None
                self._gl_ready = False
                self.setMouseTracking(True)

            def initializeGL(self):
                try:
                    live2d.glInit()
                    self.model = live2d.LAppModel()
                    self.model.LoadModelJson(model_path)
                    self.model.Resize(max(1, self.width()), max(1, self.height()))
                    self.model.SetAutoBlinkEnable(True)
                    self.model.SetAutoBreathEnable(True)
                    self.model.StartRandomMotion('Idle', 1)
                    self._gl_ready = True
                    # 动画驱动 30fps
                    from PySide6.QtCore import QTimer as _QT
                    self.drive_timer = _QT(self)
                    self.drive_timer.timeout.connect(self._drive)
                    self.drive_timer.start(33)
                except Exception:
                    import traceback
                    traceback.print_exc()

            def _drive(self):
                if self.model is None or not self._gl_ready:
                    return
                import math
                self.t += 0.033
                try:
                    if self._look:
                        nx, ny = self._look
                        self.model.SetParameterValue('ParamEyeBallX', nx * 1.0)
                        self.model.SetParameterValue('ParamEyeBallY', ny * 0.8)
                        self.model.SetParameterValue('ParamAngleZ', nx * 12.0)
                        self.model.SetParameterValue('ParamAngleX', ny * 10.0)
                    else:
                        self.model.SetParameterValue('ParamAngleZ', math.sin(self.t * 1.2) * 8.0)
                        self.model.SetParameterValue('ParamAngleX', math.sin(self.t * 0.8) * 4.0)
                    self.model.SetParameterValue('ParamBodyAngleZ', math.sin(self.t * 0.6) * 4.0)
                    blink = max(0.0, math.sin(self.t * math.pi / 3.0))
                    self.model.SetParameterValue('ParamEyeLOpen', blink)
                    self.model.SetParameterValue('ParamEyeROpen', blink)
                    self.model.SetParameterValue('ParamBreath', math.sin(self.t * 1.5) * 0.5 + 0.5)
                    self.update()
                except Exception as _exc:
                    _silent_log('_drive:2847', _exc)   # v6.54

            def paintGL(self):
                live2d.clearBuffer(0, 0, 0, 0)
                if self.model and self._gl_ready:
                    self.model.Update()
                    self.model.Draw()

            def resizeGL(self, w, h):
                if self.model:
                    self.model.Resize(max(1, w), max(1, h))

            def mousePressEvent(self, e):
                self.pet.mousePressEvent(e)

            def mouseReleaseEvent(self, e):
                self.pet.mouseReleaseEvent(e)
                if self.model and not self.pet.dragging:
                    self.model.StartRandomMotion('TapBody', 2)

            def mouseDoubleClickEvent(self, e):
                self.pet.mouseDoubleClickEvent(e)

            def mouseMoveEvent(self, e):
                self._look = ((e.position().x() / max(1, self.width()) - 0.5) * 2,
                              (e.position().y() / max(1, self.height()) - 0.5) * 2)
                if self.pet.dragging and (e.buttons() & Qt.LeftButton):
                    self.pet.move(e.globalPosition().toPoint() - self.pet.drag_offset)

            def leaveEvent(self, e):
                self._look = None

        w = L2DPet(self)
        w.setMinimumSize(200, 300)
        return w

    def _set_live2d_model(self, name):
        """切换 Live2D 模型（重建显示部件）"""
        is_en = getattr(self, 'language', 'zh') == 'en'
        models = self._scan_live2d_models()
        if name not in models:
            self._notify('模型不存在' if not is_en else 'Model not found')
            return
        self.live2d_model = name
        self._save_cfg_value('live2d_model', name)
        if getattr(self, 'display_mode', 'static') == 'live2d':
            # 销毁旧部件重建
            old = getattr(self, '_l2d_widget', None)
            if old is not None:
                self.pet_stack.removeWidget(old)
                old.deleteLater()
                self._l2d_widget = None
            w = self._create_l2d_embedded()
            if w is not None:
                self.pet_stack.addWidget(w)
                self._l2d_widget = w
                self.pet_stack.setCurrentWidget(w)
                self.bubble.raise_()
            else:
                # 2026-10-25：原先这里会**先销毁旧部件、再建不出来**，
                #   然后照样 _notify('已切换模型') 报成功 —— 画面其实是静态图，
                #   display_mode 还写着 live2d。第三条漏掉的静默降级路径。
                _why = (getattr(self, '_l2d_fail_msg', '') or '未知原因')
                self.display_mode = 'static'
                self._save_cfg_value('display_mode', 'static')
                self.pet_stack.setCurrentWidget(self.pet_label)
                log.warning('Live2D 换模型降级为静态立绘：%s', _why)
                self._notify(('Live2D 未能切换到「%s」：%s；已回到静态立绘'
                              % (name, _why)) if not is_en else
                             ('Live2D could not switch to "%s": %s; reverted to static art'
                              % (name, _why)))
                return
        self._notify(f'🤖 已切换 Live2D 模型：{name}' if not is_en else f'🤖 Switched Live2D model: {name}')

    def _apply_display_mode(self):
        """启动时应用 config 里的显示模式（2026-10-25 从 __init__ 抽出）

        抽出原因：原先这段埋在 `__init__` 里，测试只能"读代码觉得对"，
        无法验证。项目规矩是验证要验行为，所以给它一个名字、单独可测。

        关键行为（这一条是本批修的重点）：
            config 写了 live2d 但实际建不出来时，**不许静默退回静态**。
            要记录原因并明确告知用户 —— 与「语音在线失败静默换声线」同类问题。
        """
        if getattr(self, 'display_mode', 'static') != 'live2d':
            return
        w = self._create_l2d_embedded()
        if w is not None:
            self.pet_stack.addWidget(w)
            self._l2d_widget = w
            self.pet_stack.setCurrentWidget(w)
            self.bubble.raise_()
            return
        # 建不出来：退回静态 + 说清楚为什么
        self.display_mode = 'static'
        # 2026-10-25 第四条静默路径（评审-119 §3.5）：**必须把配置也改掉**。
        #   只改内存的话，_load_ai_config（8 个调用点，含 ask_ai 每次聊天前）
        #   会无条件 `self.display_mode = cfg.get('display_mode','static')`
        #   把它翻回 'live2d' ⇒ 降级只活到用户说的第一句话，之后
        #   _show_idle / _show_peek / pet_anim 三个渲染入口全都 return，
        #   待机立绘与扒边立绘都不画（比"显示静态图"严重）。
        #   另两条降级路径（_set_display_mode / _set_live2d_model）本来就是
        #   这么做的，这里补齐口径一致性。
        try:
            self._save_cfg_value('display_mode', 'static')
        except Exception as _exc:
            _silent_log('_apply_display_mode:save', _exc)
        _why = (getattr(self, '_l2d_fail_msg', '') or '未知原因')
        log.warning('Live2D 启动降级为静态立绘（已把配置改回 static）：%s', _why)
        try:
            self._notify('Live2D 未能启用，已显示静态立绘，'
                         '并把显示模式改回「静态」以免下次启动再报：%s' % _why)
        except Exception as _exc:
            _silent_log('_apply_display_mode', _exc)

    def _set_random_action(self, mode):
        """设置「什么时候随机演动作」（2026-10-31，评审-237 + Owner 追加时机可选）

        mode: 'always' / 'hidden' / 'off'。写错的名字返回 False 且不改档位 ——
              不能因为配置里一个字母写错就静默变成某一档。
        """
        m = str(mode or '').strip().lower()
        if m not in self.RANDOM_ACTION_MODES:
            _silent_log('_set_random_action:bad_mode',
                        ValueError('未知的演动作时机 %r（保持原档位 %r）'
                                   % (mode, getattr(self, 'random_action_when', '?'))))
            return False
        self.random_action_when = m
        self._save_cfg_value('random_action_when', m)
        if m == 'off':
            try:
                self._random_action_timer.stop()
            except Exception as _exc:
                _silent_log('_set_random_action:stop', _exc)
        else:
            self._start_random_action_timer()
        try:
            self._append_chat('桌宠', '随机动作：%s' % self._MODE_LABELS.get(m, m))
        except Exception as _exc:
            _silent_log('_set_random_action:chat', _exc)
        return True

    def _set_affection_mode(self, mode):
        """切换好感度减分档位（2026-10-31，Owner 拍：三档让主人自己选）

        off    只增不减
        gentle 只接「模型判断主人真生气」
        full   行为信号 + 情绪判断都接（默认）

        ⛔ 只给主人从设置界面调；AI 的工具白名单里没有这一项。
        """
        m = str(mode or '').strip().lower()
        if not self.affection.set_mode(m):
            return False
        self.affection_mode = m
        self._save_cfg_value('affection_mode', m)
        _zh = {'off': '只增不减', 'gentle': '只在真生气时扣', 'full': '行为+情绪都算'}
        try:
            self._append_chat('桌宠', '好感度档位：%s' % _zh.get(m, m))
        except Exception as _exc:
            _silent_log('_set_affection_mode:chat', _exc)
        return True

    def _set_display_mode(self, mode):
        """切换显示模式：static 静态立绘 / live2d 模型"""
        if mode not in ('static', 'live2d'):
            return
        is_en = getattr(self, 'language', 'zh') == 'en'
        if mode == 'live2d':
            if not hasattr(self, '_l2d_widget') or self._l2d_widget is None:
                w = self._create_l2d_embedded()
                if w is None:
                    # 2026-10-25：原来是一句笼统的「缺少 live2d-py 或模型文件」，
                    # 便携版用户照它去 pip install 会发现根本没有 pip。
                    # 现在说具体原因（缺模型 / 没装依赖 / 包不完整 / init 失败）。
                    _why = (getattr(self, '_l2d_fail_msg', '')
                            or '缺少 live2d-py 或模型文件')
                    self._notify(('Live2D 不可用：%s' % _why) if not is_en
                                 else ('Live2D unavailable: %s' % _why))
                    return
                self.pet_stack.addWidget(w)
                self._l2d_widget = w
            self.display_mode = 'live2d'
            self.pet_stack.setCurrentWidget(self._l2d_widget)
            self.bubble.raise_()
            self._save_cfg_value('display_mode', 'live2d')
            self._notify('🎬 已切换到 Live2D 模式（右键可切回静态立绘）' if not is_en else '🎬 Switched to Live2D mode')
        else:
            self.display_mode = 'static'
            self.pet_stack.setCurrentWidget(self.pet_label)
            self._save_cfg_value('display_mode', 'static')
            self._notify('🖼️ 已切换回静态立绘模式' if not is_en else '🖼️ Switched to static art mode')

    def _open_live2d_preview(self):
        """Live2D 预览窗口（Mao 模型：自动眨眼/呼吸/跟随光标），与静态立绘并行"""
        if getattr(self, '_l2d_win', None) is not None:
            try:
                self._l2d_win.show()
                self._l2d_win.raise_()
                return
            except Exception:
                self._l2d_win = None
        if not os.path.exists(LIVE2D_MODEL):
            self._notify('Live2D 模型不存在（assets/live2d/mao/），无法预览')
            return
        try:
            import live2d.v3 as live2d
            from PySide6.QtWidgets import QMainWindow
            from PySide6.QtOpenGLWidgets import QOpenGLWidget
        except Exception as e:
            self._notify(f'Live2D 依赖缺失：{e}（需要 pip install live2d-py）')
            return
        if not getattr(self, '_l2d_inited', False):
            try:
                live2d.init()
                self._l2d_inited = True
            except Exception as e:
                self._notify(f'Live2D 初始化失败：{e}')
                return

        class L2DWidget(QOpenGLWidget):
            def __init__(self, parent=None):
                super().__init__(parent)
                self.model = None
                self.t = 0
                self.ids = []
                self._look = None  # 视线跟随目标 (nx, ny)，None=无鼠标
                self.setMouseTracking(True)  # 关键：不按鼠标也触发 mouseMoveEvent（视线跟随）

            def initializeGL(self):
                try:
                    live2d.glInit()
                    self.model = live2d.LAppModel()
                    self.model.LoadModelJson(LIVE2D_MODEL)
                    self.model.Resize(self.width(), self.height())
                    self.ids = self.model.GetParamIds()
                    self.model.SetAutoBlinkEnable(True)
                    self.model.SetAutoBreathEnable(True)
                    self.model.StartRandomMotion('Idle', 1)
                    # 手动动画驱动 30fps：头部摆动/眨眼/呼吸，确保明显可见
                    self.anim_timer = QTimer(self)
                    self.anim_timer.timeout.connect(self._drive)
                    self.anim_timer.start(33)
                except Exception:
                    import traceback
                    traceback.print_exc()

            def _drive(self):
                """每帧驱动：视线跟随（有鼠标）或自动摆动（无鼠标）+ 眨眼呼吸"""
                if self.model is None:
                    return
                import math
                self.t += 0.033
                try:
                    if self._look:
                        # 鼠标在窗口内：头部+眼球跟随光标（满幅度）
                        nx, ny = self._look
                        self.model.SetParameterValue('ParamEyeBallX', nx * 1.0)
                        self.model.SetParameterValue('ParamEyeBallY', ny * 0.8)
                        self.model.SetParameterValue('ParamAngleZ', nx * 12.0)
                        self.model.SetParameterValue('ParamAngleX', ny * 10.0)
                    else:
                        # 无鼠标：自动缓慢摆动
                        self.model.SetParameterValue('ParamEyeBallX', 0.0)
                        self.model.SetParameterValue('ParamEyeBallY', 0.0)
                        self.model.SetParameterValue('ParamAngleZ', math.sin(self.t * 1.2) * 8.0)
                        self.model.SetParameterValue('ParamAngleX', math.sin(self.t * 0.8) * 4.0)
                    self.model.SetParameterValue('ParamBodyAngleZ', math.sin(self.t * 0.6) * 4.0)
                    blink = max(0.0, math.sin(self.t * math.pi / 3.0))
                    self.model.SetParameterValue('ParamEyeLOpen', blink)
                    self.model.SetParameterValue('ParamEyeROpen', blink)
                    self.model.SetParameterValue('ParamBreath', math.sin(self.t * 1.5) * 0.5 + 0.5)
                    self.update()  # 关键：每帧请求重绘，否则画面不刷新
                except Exception as _exc:
                    _silent_log('_drive:3012', _exc)   # v6.54

            def paintGL(self):
                try:
                    live2d.clearBuffer(0, 0, 0, 0)
                    if self.model:
                        self.model.Update()
                        self.model.Draw()
                except Exception:
                    pass

            def resizeGL(self, w, h):
                if self.model:
                    self.model.Resize(w, h)

            def mouseMoveEvent(self, e):
                if self.model:
                    # 归一化到 -1~1（相对窗口中心），供参数驱动
                    self._look = (
                        (e.position().x() / max(1, self.width()) - 0.5) * 2,
                        (e.position().y() / max(1, self.height()) - 0.5) * 2,
                    )
                    self.update()

            def leaveEvent(self, e):
                self._look = None

            def mousePressEvent(self, e):
                if self.model:
                    self.model.StartRandomMotion('TapBody', 2)

        win = QMainWindow()
        win.setWindowTitle('Live2D Preview' if getattr(self, 'language', 'zh') == 'en' else 'Live2D 预览')
        win.resize(420, 520)
        win.setCentralWidget(L2DWidget(win))
        pl.set_topmost(win, True)   # v6.72 批次2
        win.show()
        self._l2d_win = win

    def _archive_and_clear(self):
        """存档当前对话（带时间戳 txt）并清空，重新开始"""
        is_en = getattr(self, 'language', 'zh') == 'en'
        if not self.chat_history_msgs:
            self._notify('没有可存档的对话' if not is_en else 'No conversation to archive')
            return
        try:
            import datetime as _dt
            import re as _rex
            fname = f'聊天存档_{self.current}_{_dt.datetime.now().strftime("%Y%m%d_%H%M%S")}.txt'
            path = os.path.join(BASE_DIR, fname)
            # v6.53：原子写 + 写成功校验 —— 存档必须先真正落盘，才允许清空对话
            _buf = [f'角色: {CHARACTERS[self.current]["name"]}  时间: {_dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")}\n',
                    '=' * 40 + '\n']
            for m in self.chat_history_msgs:
                who = '我' if m.get('role') == 'user' else '桌宠'
                c = (m.get('content') or '').strip()
                if c and not c.startswith('（'):
                    c = _rex.sub(r'\[emotion[:=][a-z_]+\]?\s*', '', c)
                    _buf.append(f'{who}: {c}\n')
            _atomic_write_text(path, ''.join(_buf))
            if not (os.path.exists(path) and os.path.getsize(path) > 0):
                raise RuntimeError('存档写入校验失败，已取消清空对话')
            # 清空对话
            self.chat_history_msgs = []
            self._clear_chat_history()
            self._save_chat_memory()
            self._notify(f'📦 已存档并清空：{fname}' if not is_en else f'📦 Archived and cleared: {fname}')
        except Exception as e:
            self._notify(f'存档失败：{e}' if not is_en else f'Archive failed: {e}')

    def _open_memory_manager(self):
        """记忆管理窗口：表格视图，支持筛选/搜索/编辑/删除/添加"""
        from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QTableWidget, QTableWidgetItem,
                                       QPushButton, QComboBox, QLineEdit, QHeaderView, QInputDialog, QMessageBox)
        is_en = getattr(self, 'language', 'zh') == 'en'
        T = self._t

        dlg = QDialog(self)
        dlg.setWindowTitle(T('memory_menu'))
        dlg.resize(600, 440)
        lay = QVBoxLayout(dlg)

        # 顶部：角色筛选 + 搜索
        top = QHBoxLayout()
        role_box = QComboBox()
        role_box.addItem(T('mem_all'), '')
        role_box.addItem('⚡ Flash', 'flash')
        role_box.addItem('🐋 Pro', 'pro')
        top.addWidget(role_box)
        search_edit = QLineEdit()
        search_edit.setPlaceholderText(T('mem_search'))
        top.addWidget(search_edit, 1)
        lay.addLayout(top)

        # 表格
        table = QTableWidget(0, 5)
        table.setHorizontalHeaderLabels([T('mem_imp'), T('mem_content'), T('mem_role'), T('mem_time'), ''])
        table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        table.setColumnWidth(0, 70)
        table.setColumnWidth(2, 70)
        table.setColumnWidth(3, 110)
        table.setColumnWidth(4, 60)
        table.verticalHeader().setVisible(False)
        table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        lay.addWidget(table, 1)

        def refresh():
            """刷新表格（按筛选+搜索）"""
            rfilter = role_box.currentData()
            kw = search_edit.text().strip().lower()
            active = [f for f in self.memory_facts if f.get('status') == 'active']
            if rfilter:
                active = [f for f in active if f.get('roles', 'both') in (rfilter, 'both')]
            if kw:
                active = [f for f in active if kw in (f.get('content') or '').lower()]
            active.sort(key=lambda x: -x.get('importance', 3))
            self._mem_current_ids = [f.get('id') for f in active]
            table.setRowCount(0)
            for f in active:
                r = table.rowCount()
                table.insertRow(r)
                table.setItem(r, 0, QTableWidgetItem('★' * f.get('importance', 3)))
                table.setItem(r, 1, QTableWidgetItem(f.get('content', '')))
                roles = f.get('roles', 'both')
                table.setItem(r, 2, QTableWidgetItem({'flash': 'Flash', 'pro': 'Pro', 'both': 'Both'}.get(roles, 'Both')))
                table.setItem(r, 3, QTableWidgetItem(f.get('created_at', '')[:16]))
                del_btn = QPushButton(T('mem_edit'))
                del_btn.setFixedWidth(52)
                del_btn.clicked.connect(lambda checked, fid=f.get('id', ''): _edit_row(fid, table.currentRow()))
                table.setCellWidget(r, 4, del_btn)

        def _edit_row(fid, row):
            """编辑单条记忆（内容+重要度）"""
            f = next((x for x in self.memory_facts if x.get('id') == fid), None)
            if not f:
                return
            new_text, ok1 = QInputDialog.getText(dlg, T('mem_edit'), T('mem_content'), text=f.get('content', ''))
            if ok1 and new_text.strip():
                imp, ok2 = QInputDialog.getInt(dlg, T('mem_edit'), T('mem_imp'), f.get('importance', 3), 1, 5)
                if ok2:
                    f['content'] = new_text.strip()
                    f['importance'] = imp
                    f['updated_at'] = __import__('datetime').datetime.now().isoformat(timespec='seconds')
                    self._save_memory()
                    refresh()

        def on_double(row, col):
            item = table.item(row, 1)
            if item:
                fid = self._memory_fid_by_row(row)
                if fid:
                    _edit_row(fid, row)

        def add_memory():
            text, ok = QInputDialog.getText(dlg, T('mem_add'), T('mem_content'))
            if ok and text.strip():
                imp, ok2 = QInputDialog.getInt(dlg, T('mem_add'), T('mem_imp'), 3, 1, 5)
                if ok2:
                    self._remember_fact('add', text.strip(), imp)
                    refresh()

        def delete_selected():
            rows = sorted({i.row() for i in table.selectedIndexes()}, reverse=True)
            if not rows:
                return
            for r in rows:
                fid = self._memory_fid_by_row(r)
                if fid:
                    self._remember_fact('delete', fid=fid)
            refresh()

        # 底部按钮
        bottom = QHBoxLayout()
        btn_add = QPushButton(T('mem_add'))
        btn_add.clicked.connect(add_memory)
        btn_del = QPushButton(T('mem_delete'))
        btn_del.clicked.connect(delete_selected)
        btn_clear = QPushButton(T('clear_memory'))
        btn_clear.clicked.connect(self._clear_memory_confirm)
        btn_close = QPushButton('✕')
        btn_close.clicked.connect(dlg.close)
        bottom.addWidget(btn_add)
        bottom.addWidget(btn_del)
        bottom.addWidget(btn_clear)
        bottom.addStretch(1)
        bottom.addWidget(btn_close)
        lay.addLayout(bottom)

        role_box.currentIndexChanged.connect(refresh)
        search_edit.textChanged.connect(refresh)
        table.cellDoubleClicked.connect(on_double)
        self._mem_current_ids = []
        refresh()
        dlg.exec()

    def _memory_fid_by_row(self, row):
        """辅助：按表格行号取当前筛选列表中的记忆 id"""
        ids = getattr(self, '_mem_current_ids', [])
        if 0 <= row < len(ids):
            return ids[row]
        return None

    # ---------- 定时提醒 ----------
    def _reminders_path(self):
        """提醒持久化文件（关机后重启不丢失）"""
        return os.path.join(BASE_DIR, 'reminders.json')

    def _save_reminders(self):
        try:
            self._atomic_write_json(self._reminders_path(), self.reminders)
        except Exception as exc:
            # ⭐ 风险 1 后续：提醒也是**用户数据** ✗ —— 静默 = 关机后丢了都不知道 ✗
            _silent_log('_save_reminders', exc)
            try:
                self._notify('⚠ 提醒保存失败：%s' % type(exc).__name__)
            except Exception as _e2:
                _silent_log('_save_reminders.notify', _e2)

    def _load_reminders(self):
        """加载持久化提醒：关机期间已到期的 → 补发到聊天面板（用户能看到）；未到期 → 继续计时"""
        try:
            if os.path.exists(self._reminders_path()):
                with open(self._reminders_path(), 'r', encoding='utf-8') as f:
                    data = json.load(f)
                now = time.time()
                missed = [r for r in data if now >= r.get('time', 0)]
                pending = [r for r in data if now < r.get('time', 0)]
                self.reminders = pending
                self._save_reminders()   # 关键：补发过的从文件移除，防重启/重开重复补发
                for r in missed:
                    self._deliver_missed_reminder(r)
        except Exception as exc:
            # ⭐ 风险 1 后续（护栏抓出 ✓）：这里**连读带存**都吞 ✗
            #    —— 提醒读不出来 = 用户数据**静默丢** ✗（且补发过的存不回去 → 重启会重复补 ✗）
            _silent_log('_load_reminders', exc)
            try:
                self._notify('⚠ 提醒读取异常：%s' % type(exc).__name__)
            except Exception as _e2:
                _silent_log('_load_reminders.notify', _e2)

    def _deliver_missed_reminder(self, r):
        """补发关机期间错过的提醒到聊天面板"""
        import datetime as _dt
        due = _dt.datetime.fromtimestamp(r.get('time', 0)).strftime('%m-%d %H:%M')
        text = r.get('text', '')
        if r.get('type') == 'followup':
            # v6.60 批 3：改走关心气泡（不再重复写聊天列表）
            self.say_care('早安呀，昨晚休息得怎么样？记得吃早餐哦', kind='greet')
        else:
            self.say_care(f'⏰ 补发提醒（原定 {due}，关机期间错过）：{text}', kind='remind')
            self._play_sound('remind')

    def _check_reminders(self):
        """每秒检查提醒是否到期（普通提醒=气泡；回访=触发 AI 主动关心）"""
        now = time.time()
        due = [r for r in self.reminders if now >= r['time']]
        if due:
            self.reminders = [r for r in self.reminders if now < r['time']]
            self._save_reminders()
            for r in due:
                if r.get('type') == 'followup':
                    self._ai_followup(r['text'])
                else:
                    self.say_care(f'⏰ 提醒：{r["text"]}', kind='remind')
                    self._play_sound('remind')

    def _add_reminder(self, seconds, text, rtype='normal'):
        self.reminders.append({'time': time.time() + seconds, 'text': text, 'type': rtype})
        self._save_reminders()
        if rtype == 'followup':
            self._notify(f'好，{seconds} 秒后我再来关心你：{text}')
        else:
            self.say_plain(f'好，{seconds} 秒后提醒你：{text}')
            self._notify(f'已设置提醒（{seconds}秒后）：{text}')

    # ---------- 提醒管理窗口（v6.22） ----------
    def _open_reminder_manager(self):
        """提醒管理：查看/取消已设提醒"""
        from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QTableWidget, QTableWidgetItem,
                                       QPushButton, QHeaderView)
        is_en = getattr(self, 'language', 'zh') == 'en'
        T = self._t
        dlg = QDialog(self)
        dlg.setWindowTitle(T('reminder_menu'))
        dlg.resize(480, 300)
        lay = QVBoxLayout(dlg)

        table = QTableWidget(0, 3)
        table.setHorizontalHeaderLabels([T('rem_left'), T('mem_content'), T('rem_type')])
        table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        table.setColumnWidth(0, 90)
        table.setColumnWidth(2, 80)
        table.verticalHeader().setVisible(False)
        table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        lay.addWidget(table, 1)

        def fmt_left(t):
            d = t - time.time()
            if d <= 0:
                return '0s'
            h, m, s = int(d // 3600), int(d % 3600 // 60), int(d % 60)
            if h:
                return f'{h}h{m}m'
            if m:
                return f'{m}m{s}s'
            return f'{s}s'

        def refresh():
            table.setRowCount(0)
            if not self.reminders:
                return
            for r in sorted(self.reminders, key=lambda x: x['time']):
                row = table.rowCount()
                table.insertRow(row)
                table.setItem(row, 0, QTableWidgetItem(fmt_left(r['time'])))
                table.setItem(row, 1, QTableWidgetItem(r['text']))
                table.setItem(row, 2, QTableWidgetItem(T('rem_followup') if r.get('type') == 'followup' else T('rem_normal')))

        def cancel_selected():
            rows = sorted({i.row() for i in table.selectedIndexes()}, reverse=True)
            if not rows:
                return
            rems = sorted(self.reminders, key=lambda x: x['time'])
            for rr in rows:
                if 0 <= rr < len(rems):
                    r = rems[rr]
                    if r in self.reminders:
                        self.reminders.remove(r)
            self._save_reminders()
            refresh()

        def clear_all():
            if self.reminders:
                self.reminders.clear()
                self._save_reminders()
                refresh()

        bottom = QHBoxLayout()
        b_cancel = QPushButton(T('rem_cancel'))
        b_cancel.clicked.connect(cancel_selected)
        b_clear = QPushButton(T('rem_clear'))
        b_clear.clicked.connect(clear_all)
        b_close = QPushButton('✕')
        b_close.clicked.connect(dlg.close)
        bottom.addWidget(b_cancel)
        bottom.addWidget(b_clear)
        bottom.addStretch(1)
        bottom.addWidget(b_close)
        lay.addLayout(bottom)
        refresh()
        dlg.exec()

    # ---------- 久坐提醒 + 打盹 + 输入感知（v6.22，零依赖） ----------
    def _start_idle_system(self):
        """启动输入感知系统：打盹 / 久坐提醒 / 光标跟随 / 唤醒"""
        self._last_input_tick = 0
        self._idle_warned = False
        self._dozing = False
        self.idle_timer = QTimer(self)
        self.idle_timer.timeout.connect(self._check_idle_state)
        self.idle_timer.start(2000)
        self.cursor_timer = QTimer(self)
        self.cursor_timer.timeout.connect(self._cursor_follow)
        self.cursor_timer.start(100)

    def _get_idle_seconds(self):
        """系统空闲秒数（GetLastInputInfo，零依赖）
        （实现已搬至 pet_anim.idle_seconds）"""
        return anim.idle_seconds()
    def _check_idle_state(self):
        """每 2s：打盹切换 / 久坐提醒 / 输入唤醒"""
        if self.sleeping:
            return
        idle = self._get_idle_seconds()
        if self._edge_side is not None or self._edge_popped or self.dragging:
            return
        # 久坐提醒（默认 50 分钟，可配置）
        limit = getattr(self, 'sedentary_minutes', 50) * 60
        if idle >= limit and not self._idle_warned:
            self._idle_warned = True
            is_en = getattr(self, 'language', 'zh') == 'en'
            msg = (f'😴 你已经连续坐 {int(idle // 60)} 分钟了，起来活动一下、喝口水吧！' if not is_en
                   else f'😴 You have been sitting for {int(idle // 60)} minutes. Time to stretch!')
            self.say_care(msg, kind='remind')
        elif idle < 60 and self._idle_warned:
            self._idle_warned = False
        # 打盹：空闲 3 分钟 → 切换睡眠立绘；有输入 → 唤醒（Live2D 模式跳过，模型自带动画）
        if getattr(self, 'display_mode', 'static') == 'live2d':
            return
        if idle >= 180:
            if not self._dozing and self.state == 'idle':
                sleep_img = self._get_state_img('sleep')
                if sleep_img is not None:
                    self._dozing = True
                    self._render_frame(sleep_img)
        elif self._dozing:
            self._dozing = False
            if self.state == 'idle':
                self._show_idle()

    def _cursor_follow(self):
        """光标跟随：立绘轻微侧倾（左右 ±4px），仅待机态"""
        if self.sleeping or self.state != 'idle' or self._edge_side is not None or self._edge_popped or getattr(self, '_dozing', False):
            return
        try:
            center_x = self.geometry().center().x()
            dx = (QCursor.pos().x() - center_x)
            dx = max(-400, min(400, dx)) // 100  # -4 ~ 4
            if dx != getattr(self, '_last_follow_dx', 99):
                self._last_follow_dx = dx
                if dx == 0:
                    if self.state == 'idle':
                        self._show_idle()
                else:
                    self._render_idle_offset(dx)
        except Exception:
            pass

    def _render_idle_offset(self, dx):
        """渲染待机图带水平偏移（光标跟随用）

        ⭐ D11-5（2026-10-11）：改为复用 `_render_frame` ✓（原来自己重画一遍 ✗，
        且**不用缓存** ⇒ 每帧重新 scaled ✗）。逻辑等价 ✓ 但少了重复代码与重复缩放 ✓
        """
        self._render_frame(self.full_idle, dx=dx)

    # ---------- 早安日报（v6.22） ----------
    def _start_morning_report(self):
        """每天 08:30 早安日报：问候 + 天气 + 提醒概况"""
        self.morning_timer = QTimer(self)
        self.morning_timer.timeout.connect(self._morning_report)
        self._schedule_morning()

    def _schedule_morning(self):
        now = time.localtime()
        target = time.mktime((now.tm_year, now.tm_mon, now.tm_mday, 8, 30, 0, 0, 0, -1))
        if target <= time.time():
            target += 86400
        self.morning_timer.start(int((target - time.time()) * 1000))

    def _morning_report(self):
        """生成早安日报（天气异步查询，不卡 UI）"""
        self._schedule_morning()
        is_en = getattr(self, 'language', 'zh') == 'en'
        import datetime as _dt
        week = ['一', '二', '三', '四', '五', '六', '日'][_dt.datetime.now().weekday()]
        n_rem = len(self.reminders)
        if is_en:
            base = (f'☀️ Good morning! Today is {_dt.datetime.now().strftime("%m/%d")}. '
                    f'You have {n_rem} reminder(s) set.')
        else:
            base = (f'☀️ 早上好！今天是 {_dt.datetime.now().month}月{_dt.datetime.now().day}日 星期{week}。'
                    f'当前设置了 {n_rem} 条提醒。')
        self.say_care(base, kind='greet')
        # 异步查天气（线程 → weather_signal 回主线程）
        city = self.pet_city
        def fetch():
            try:
                import urllib.request, urllib.parse
                url = f'https://wttr.in/{urllib.parse.quote(city)}?format=3&lang=zh'
                req = urllib.request.Request(url, headers={'User-Agent': 'curl/8.0'})
                with urllib.request.urlopen(req, timeout=15) as resp:
                    return resp.read().decode('utf-8').strip()
            except Exception:
                return None
        import threading
        def worker():
            r = fetch()
            if r:
                self.weather_signal.emit(r)
        threading.Thread(target=worker, daemon=True).start()

    def _on_weather_result(self, result):
        """早安日报天气结果（主线程）"""
        if not result:
            return
        is_en = getattr(self, 'language', 'zh') == 'en'
        wmsg = f'🌤 天气：{self.pet_city} {result}' if not is_en else f'🌤 Weather: {result}'
        self.say_plain(wmsg)
        self._append_chat('桌宠', wmsg)

    # ---------- 记忆备份/导入（v6.22） ----------
    def _export_memory_backup(self):
        """导出全部记忆为 JSON 备份"""
        import datetime as _dt
        is_en = getattr(self, 'language', 'zh') == 'en'
        try:
            path = os.path.join(BASE_DIR, f'记忆备份_{_dt.datetime.now().strftime("%Y%m%d_%H%M%S")}.json')
            # v6.53：改为原子写（与 memory.json 落盘同一套机制）
            _atomic_write_json_impl(path, self.memory_facts)
            self._notify(f'💾 记忆已备份：{path}' if not is_en else f'💾 Memory backed up: {path}')
        except Exception as e:
            self._notify(f'备份失败：{e}' if not is_en else f'Backup failed: {e}')

    def _import_memory_backup(self):
        """导入记忆备份（JSON，按 id 去重合并）"""
        from PySide6.QtWidgets import QFileDialog
        is_en = getattr(self, 'language', 'zh') == 'en'
        path, _ = QFileDialog.getOpenFileName(self, '选择备份文件' if not is_en else 'Select backup file', BASE_DIR, 'JSON (*.json)')
        if not path:
            return
        try:
            with open(path, encoding='utf-8') as f:
                data = json.load(f)
            if not isinstance(data, list):
                raise ValueError('bad format')
            exist = {f.get('id') for f in self.memory_facts}
            added = 0
            for item in data:
                if isinstance(item, dict) and item.get('id') and item.get('content') and item['id'] not in exist:
                    item.setdefault('status', 'active')
                    item.setdefault('importance', 3)
                    self.memory_facts.append(item)
                    added += 1
            self._save_memory()
            self._notify(f'📥 已导入 {added} 条记忆' if not is_en else f'📥 Imported {added} memories')
        except Exception as e:
            self._notify(f'导入失败：{e}' if not is_en else f'Import failed: {e}')

    # ---------- 立绘加载与显示 ----------
    def load_character(self, key):
        """加载角色全部立绘（待机/眨眼/扒边/状态/场景）"""
        self.current = key
        self.setWindowTitle(CHARACTERS[key]['name'])
        # 待机整图
        self.full_idle = QPixmap(asset(key, 'idle')) if os.path.exists(asset(key, 'idle')) else None
        # 眨眼图（与 idle 同尺寸画布对齐）
        self.blink_aligned = None
        blink_p = asset(key, 'blink')
        if os.path.exists(blink_p) and self.full_idle is not None:
            b = QPixmap(blink_p)
            canvas = QPixmap(self.full_idle.size())
            canvas.fill(Qt.transparent)
            p = QPainter(canvas)
            off = BLINK_OFFSETS.get(key, (0, 0))
            p.drawPixmap(off[0], off[1], b)
            p.end()
            self.blink_aligned = canvas
        # 扒边立绘（左/右竖条 + 上/下横条）+ 闭眼贴边版（睡觉时用）
        peek_p = asset(key, 'peek')
        self.peek_pixmap = QPixmap(peek_p) if os.path.exists(peek_p) else None
        peek_t = asset(key, 'peek_top')
        self.peek_top_pixmap = QPixmap(peek_t) if os.path.exists(peek_t) else None
        peek_b = asset(key, 'peek_bottom')
        self.peek_bottom_pixmap = QPixmap(peek_b) if os.path.exists(peek_b) else None
        # 闭眼贴边图（睡觉贴边专用；不存在则用完整睡姿兜底）
        ps = asset(key, 'peek_sleep')
        self.peek_sleep_pixmap = QPixmap(ps) if os.path.exists(ps) else None
        pbs = asset(key, 'peek_bottom_sleep')
        self.peek_bottom_sleep_pixmap = QPixmap(pbs) if os.path.exists(pbs) else None
        # 缺陷 1（Owner 2026-09-25 22:58 裁定）：**饥饿贴边立绘** ✓ 资产由外部评审产
        # 命名对齐现有：flash_peek_hungry.png / flash_peek_top_hungry.png / flash_peek_bottom_hungry.png
        ph = asset(key, 'peek_hungry')
        self.peek_hungry_pixmap = QPixmap(ph) if os.path.exists(ph) else None
        pth = asset(key, 'peek_top_hungry')
        self.peek_top_hungry_pixmap = QPixmap(pth) if os.path.exists(pth) else None
        pbh = asset(key, 'peek_bottom_hungry')
        self.peek_bottom_hungry_pixmap = QPixmap(pbh) if os.path.exists(pbh) else None
        self._peek_hungry_warned = False
        # 状态/场景立绘：懒加载（首次用到才读盘，加速启动）
        self.state_imgs = {}
        self.scene_imgs = {}
        self._scaled_cache = {}  # 缩放结果缓存（pixmap.cacheKey() → 已缩放小图；勿用 id()）
        self._restore_display_state()  # 睡觉时显示睡眠立绘，否则待机（切角色不丢睡眠状态）

    def _get_state_img(self, st):
        """懒加载状态立绘（sleep/happy/thinking 等，首次用到才读盘）"""
        if st not in self.state_imgs:
            pth = asset(self.current, st)
            if os.path.exists(pth):
                self.state_imgs[st] = QPixmap(pth)
        return self.state_imgs.get(st)

    def _get_scene_img(self, key):
        """懒加载场景立绘（吃饭/阅读/音乐等，首次用到才读盘）"""
        if key not in self.scene_imgs:
            pth = asset(self.current, key)
            if os.path.exists(pth):
                # ⛔ 2026-11-05（评审-180 ⑤ 指出，我实测坐实）：不能直接存 QPixmap(pth)。
                #   读成 null 时若照样入缓存，`key in self.scene_imgs` 会**恒为 True** ⇒
                #   文件明明在盘上、下一次就能读成功，代码也不再重试 ⇒
                #   **一次瞬时加载失败 = 该场景动作在本次会话内永久失效**（要重启桌宠）。
                #   实测（verify_scene_sticky.py）：
                #     第 1 次 QPixmap(坏文件).isNull()=True → 已入缓存
                #     把文件换成合法 PNG → 第 2 次仍返回 isNull=True（没重读）
                #   ⚠ 这也解释了 test_scene_not_overwritten 偶发红：那条测试红的断言
                #     （p.state == 'scene'）与用户看到「这个动作还没准备好~」是**同一处产品路径**。
                #     2400 个测试反复建控件时内存压力下加载失败一次，就会被缓存永久化。
                pm = QPixmap(pth)
                if not pm.isNull():
                    self.scene_imgs[key] = pm
            # v6.79（采纳外部评审 89 号加固建议）：**资源漏配不再静默** ——
            # `asset()` 对任何键都会兜底到 fallback / {role}_idle.png ✗ → “漏配”永远不被发现，
            # 而它正是今天缺陷 75 的共同土壤 ✓ → 无专属素材时记一条审计 warning（每键只一次 ✓）
            try:
                exact = os.path.join(ASSETS, self.current, f'{self.current}_{key}.png')
                if not os.path.exists(exact):
                    self._warn_asset_fallback(key)
            except Exception:
                pass
        return self.scene_imgs.get(key)

    def _warn_asset_fallback(self, key):
        """场景键无专属素材（已回退）：写审计 warning，每键只记一次（防噪声）"""
        seen = getattr(self, '_asset_fallback_warned', None)
        if seen is None:
            seen = self._asset_fallback_warned = set()
        if key in seen:
            return
        seen.add(key)
        try:
            import governance as _gov
            _gov.log_event('warn', 'ui.asset', '资源漏配',
                           '场景键 %s 无专属素材，已回退（fallback/idle）' % key, allowed=True)
        except Exception as _exc:
            _silent_log('_warn_asset_fallback', _exc)

    def _render_frame(self, pixmap=None, dx=0):
        """渲染一帧到 pet_label（默认待机图，等比缩放居中；缩放结果缓存复用）

        ⭐ D11-5（2026-10-11）：新增 ``dx`` —— **只让立绘水平偏移** ✓
          背景：摆头/摇曳原先靠 ``animate`` 里 ``self.move(...)`` ✗ ⇒ 搬的是**整个窗口** ✗
                ⇒ `chat_panel` 是它的子控件（`self.chat_panel = QFrame(self)`）
                ⇒ **对话面板跟着人物一起左右晃** ✗（Owner 实测「看得我头都晕了」✓）
          现改为**只偏移立绘像素** ✓ ⇒ 窗口不动 ⇒ 面板/状态栏/输入框全部稳定 ✓
        """
        src = pixmap if pixmap is not None else self.full_idle
        if src is None or src.isNull():
            return
        size = self.pet_size
        # ⛔ 2026-11-01 修：原为 `key = id(src)` —— Python 对象地址**回收后会被复用**
        #   （实测 300 次 QPixmap 创建/销毁里复用 299 次）⇒ 缓存会命中**另一张图**的
        #   缩放结果 ⇒ 立绘显示成上一张 / 场景动作看起来"被覆盖"。
        #   改用 Qt 的内容标识 cacheKey()（稳定、能区分不同图）。
        key = src.cacheKey()
        if key not in self._scaled_cache:
            # ⚠ 上限：`_feeding_image()` 每次喂食都新建 QPixmap（不走 state_imgs），
            #   cacheKey 各不相同 ⇒ 每喂一次加一条（260×260×4 ≈ 270 KB）。
            #   不设上限会一直涨；dict 保持插入序，弹最旧的一条即可。
            if len(self._scaled_cache) >= 32:
                _oldest = next(iter(self._scaled_cache), None)
                if _oldest is not None:
                    self._scaled_cache.pop(_oldest, None)
            self._scaled_cache[key] = src.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        scaled = self._scaled_cache[key]
        canvas = QPixmap(size, size)
        canvas.fill(Qt.transparent)
        p = QPainter(canvas)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.drawPixmap(int((size - scaled.width()) / 2) + int(dx),
                     int((size - scaled.height()) / 2), scaled)
        p.end()
        self.pet_label.setPixmap(canvas)

    def _show_idle(self):
        """待机显示（贴边未弹出 → 扒边立绘；Live2D 模式由模型代替）"""
        if self.sleeping:
            return  # 睡眠时不切回待机（防光标跟随/眨眼等 timer 覆盖睡眠立绘）
        if getattr(self, 'display_mode', 'static') == 'live2d':
            return
        if self._edge_side is not None and not self._edge_popped:
            if self._edge_side in ('left', 'right') and self.peek_pixmap is not None:
                self._show_peek()
                return
            if self._edge_side in ('top', 'bottom'):
                self._show_peek()
                return
        # 恢复正常 pet_label 尺寸
        if self.pet_label.width() != self.pet_size or self.pet_label.height() != self.pet_size:
            self.pet_label.setFixedSize(self.pet_size, self.pet_size)
        self._render_frame(self.full_idle)

    def _restore_display_state(self):
        """恢复显示状态：睡眠→睡眠立绘，否则→待机（贴边拖出/弹出后用）
        （实现已搬至 pet_anim.restore_display_state）"""
        return anim.restore_display_state(self)
    def _peek_hungry_variant(self, side):
        """缺陷 1：饥饿贴边图（**有则用 ✓ 缺则回落普通贴边图 ✓ 但不静默失败** ✗）

        回落时写审计 warning（沿用 `_warn_asset_fallback` 口径 ✓；每角色只记一次 ✓）
        """
        if side in ('left', 'right'):
            pm = getattr(self, 'peek_hungry_pixmap', None)
            suffix = ''
        elif side == 'top':
            pm = getattr(self, 'peek_top_hungry_pixmap', None)
            suffix = '_top'
        else:
            pm = getattr(self, 'peek_bottom_hungry_pixmap', None)
            suffix = '_bottom'
        if pm is not None and not pm.isNull():
            return pm
        if not getattr(self, '_peek_hungry_warned', False):
            self._peek_hungry_warned = True
            try:
                self._warn_asset_fallback('%s_peek%s_hungry（饥饿贴边图缺失，已回落普通贴边图）'
                                          % (self.current, suffix))
            except Exception as _exc:
                _silent_log('_peek_hungry_variant', _exc)
        return None

    def _show_peek(self):
        """扒边立绘（四方向：左右竖条镜像对齐，上下横条；Live2D 模式由模型代替）"""
        if getattr(self, 'display_mode', 'static') == 'live2d':
            return
        size = self.pet_size
        side = self._edge_side
        if side in ('left', 'right'):
            if self.sleeping:
                # 睡觉贴边：优先用专业闭眼贴边图；无则完整睡姿（左靠左缘，右翻转靠右缘）
                if self.peek_sleep_pixmap is not None and not self.peek_sleep_pixmap.isNull():
                    src = self.peek_sleep_pixmap
                    if side == 'right':
                        src = src.transformed(QTransform().scale(-1, 1))
                    canvas = QPixmap(size, size)
                    canvas.fill(Qt.transparent)
                    p = QPainter(canvas)
                    p.setRenderHint(QPainter.SmoothPixmapTransform)
                    scaled = src.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                    draw_x = 0 if side == 'left' else size - scaled.width()
                    p.drawPixmap(draw_x, int((size - scaled.height()) / 2), scaled)
                    p.end()
                    self.pet_label.setPixmap(canvas)
                    return
                img = self._get_state_img('sleep')
                if img is None or img.isNull():
                    return
                src = img
                if side == 'right':
                    src = src.transformed(QTransform().scale(-1, 1))
                canvas = QPixmap(size, size)
                canvas.fill(Qt.transparent)
                p = QPainter(canvas)
                p.setRenderHint(QPainter.SmoothPixmapTransform)
                scaled = src.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                draw_x = 0 if side == 'left' else size - scaled.width()
                p.drawPixmap(draw_x, int((size - scaled.height()) / 2), scaled)
                p.end()
                self.pet_label.setPixmap(canvas)
                return
            src = None
            if getattr(self, 'state', '') == 'hungry':
                src = self._peek_hungry_variant(side)   # 饥饿贴边图（缺则回落 ✓）
            if src is None:
                src = self.peek_pixmap
            if src is None or src.isNull():
                return
            if side == 'right':
                src = src.transformed(QTransform().scale(-1, 1))
            canvas = QPixmap(size, size)
            canvas.fill(Qt.transparent)
            p = QPainter(canvas)
            p.setRenderHint(QPainter.SmoothPixmapTransform)
            scaled = src.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            draw_x = 0 if side == 'left' else size - scaled.width()
            p.drawPixmap(draw_x, int((size - scaled.height()) / 2), scaled)
            p.end()
            self.pet_label.setPixmap(canvas)
        else:
            # 上下：横构图立绘
            if self.sleeping:
                # 睡觉贴边：优先用专业闭眼贴边图；无则完整睡姿底部对齐
                if self.peek_bottom_sleep_pixmap is not None and not self.peek_bottom_sleep_pixmap.isNull():
                    img = self.peek_bottom_sleep_pixmap
                else:
                    img = self._get_state_img('sleep')
            elif getattr(self, 'state', '') == 'hungry':
                img = self._peek_hungry_variant(side)   # 饥饿贴边图（缺则回落 ✓）
                if img is None:
                    img = self.peek_top_pixmap if side == 'top' else self.peek_bottom_pixmap
            elif side == 'top':
                img = self.peek_top_pixmap
            else:
                img = self.peek_bottom_pixmap
            if img is None or img.isNull():
                return
            # 上下贴边时 pet_label 放大为窗口尺寸
            self.pet_label.setFixedSize(self.width(), self.height())
            canvas = QPixmap(self.width(), self.height())
            canvas.fill(Qt.transparent)
            p = QPainter(canvas)
            p.setRenderHint(QPainter.SmoothPixmapTransform)
            scaled = img.scaled(self.width(), self.height(), Qt.KeepAspectRatio, Qt.SmoothTransformation)
            # 缩小到 65%，避免过大压迫感
            scaled = scaled.scaled(int(scaled.width() * 0.65), int(scaled.height() * 0.65),
                                   Qt.KeepAspectRatio, Qt.SmoothTransformation)
            # 对齐：top 立绘手在图片上边缘 → 顶部对齐（手贴屏幕顶缘）
            #      bottom 立绘手在图片下边缘 → 底部对齐（手贴屏幕底缘）
            if side == 'top':
                draw_y = 0
            else:
                draw_y = self.height() - scaled.height()
            p.drawPixmap(int((self.width() - scaled.width()) / 2), draw_y, scaled)
            p.end()
            self.pet_label.setPixmap(canvas)

    def _show_state_image(self, st):
        """显示状态立绘（sleep/happy/thinking/scared/...；Live2D 模式由模型代替）
        （实现已搬至 pet_anim.show_state_image）"""
        return anim.show_state_image(self, st)
    # ---------- 气泡（预设短台词 ≤20 字，不挡脸） ----------
    def _place_bubble(self):
        """气泡悬浮在窗口顶部（pet_label 上方区域）"""
        self.bubble.raise_()  # 置顶：防止被 pet_label（后创建，z-order 更高）遮挡
        # v6.51：气泡是窗口的子控件，而扒边/隐藏模式会把窗口缩窄（左右扒边缩到 pet_size 宽），
        # 原先只做居中、不缩气泡宽度 → 长句被窗口硬裁掉半截。这里按窗口实际宽度夹一下。
        avail = max(40, self.width() - 8)
        bw = min(max(self.bubble.sizeHint().width(), 40), 380, avail)
        bh = self.bubble.sizeHint().height()
        bx = max(0, (self.width() - bw) // 2)
        by = 6
        self.bubble.setGeometry(bx, by, bw, bh)
        self._place_status_bar()   # v6.60 批 2：窗口尺寸变化时状态条跟着走

    # ---- v6.60 气泡节奏参数（集中在此便于调，改完跑 tests/test_bubble_pacing.py） ----
    BUBBLE_HOLD_MIN_MS = 6000        # 最短停留：关心类不能一闪而过
    BUBBLE_HOLD_PER_CHAR = 120       # 每字读字时间
    BUBBLE_HOLD_BASE_MS = 3000       # 停留基数
    BUBBLE_TYPE_FAST_MS = 26         # 逐字最快
    BUBBLE_TYPE_SLOW_MS = 48         # 逐字最慢（随机，不做等速打字机）
    BUBBLE_PAUSE_COMMA_MS = 120      # 逗号后停顿
    BUBBLE_PAUSE_SENTENCE_MS = 260   # 句末标点后停顿
    BUBBLE_PAUSE_NEWLINE_MS = 200    # 换行后停顿
    BUBBLE_LONG_TEXT_CHARS = 40      # 超过此长度整段渐显（不逐字）
    BUBBLE_THINK_TICKS = 3           # “思考”点数
    BUBBLE_THINK_MS = 120            # 每个思考点间隔
    BUBBLE_QUEUE_MAX = 2             # 排队上限
    BUBBLE_GAP_MS = 600              # 两条气泡之间的间隔
    # 关心气泡（v6.60 批 3）：停留更久，否则用户还没读到就消失了
    BUBBLE_CARE_MIN_MS = 8000
    BUBBLE_CARE_PER_CHAR = 150
    BUBBLE_CARE_BASE_MS = 4000

    def _bubble_hold_ms(self, text=None):
        """一条气泡应停留多久（v6.60；关心类另有更长的下限）"""
        t = self.type_buffer if text is None else str(text)
        if getattr(self, '_bubble_mode', 'say') == 'care':
            return max(self.BUBBLE_CARE_MIN_MS,
                       len(t) * self.BUBBLE_CARE_PER_CHAR + self.BUBBLE_CARE_BASE_MS)
        return max(self.BUBBLE_HOLD_MIN_MS,
                   len(t) * self.BUBBLE_HOLD_PER_CHAR + self.BUBBLE_HOLD_BASE_MS)

    def _schedule_bubble_hide(self, extra_ms=0):
        """开始倒计时隐藏（悬停中则不启动）"""
        if getattr(self, '_bubble_hover_paused', False):
            return
        self.bubble_hide_timer.start(self._bubble_hold_ms() + extra_ms)

    def say_plain(self, text, immediate=False):
        """气泡显示短文本（v6.60 拟人化改造）

        - 节奏：先"思考"3 个点 → 逐字（字速 26–48ms 随机 + 标点停顿）→ 超 40 字整段渐显
        - 停留：max(6s, 字数×120ms+3s)；鼠标悬停暂停
        - 队列：正在显示时新消息**排队**（上限 2 条）而不是覆盖旧的
        - immediate=True：跳过打字机（状态/关心类提示），仍走队列与停留规则
        v6.25.1 非主线程调用自动转发主线程（防 Qt 跨线程崩溃）
        """
        text = self._strip_emotion_tags(str(text))[0]  # v6.40 出口统一剥 emotion 标签
        if not text:
            return
        if threading.current_thread() is not threading.main_thread():
            self._run_on_ui(lambda t=text, i=immediate: self.say_plain(t, i))  # v6.58
            return
        if self._speak_busy:
            # 正在说 → 排队，不再互相覆盖
            if len(self._speak_queue) < self.BUBBLE_QUEUE_MAX:
                self._speak_queue.append((str(text), bool(immediate)))
            return
        self._speak_begin(str(text), immediate)

    def _speak_begin(self, text, immediate=False):
        """开始显示一条气泡（内部）"""
        self._speak_busy = True
        self.type_buffer = str(text)
        self.type_index = 0
        self.bubble_hide_timer.stop()
        self.bubble.show()
        if immediate or len(self.type_buffer) > self.BUBBLE_LONG_TEXT_CHARS:
            # 状态/关心类与长文本：不逐字（避免久等），直接给完整内容
            self.type_timer.stop()
            self.type_index = len(self.type_buffer)
            self.bubble.setText(self.type_buffer)
            self._place_bubble()
            self._schedule_bubble_hide()
            return
        # 短句：先“思考”再开口，像人在组织语言
        self._speak_think_ticks = 0
        self.bubble.setText('·')
        self._place_bubble()
        self.type_timer.start(self.BUBBLE_THINK_MS)

    def _type_next(self):
        """打字机（v6.60）：思考阶段 → 逐字阶段（标点停顿 + 随机字速）"""
        if self._speak_think_ticks < self.BUBBLE_THINK_TICKS:
            self._speak_think_ticks += 1
            self.bubble.setText('·' * min(self.BUBBLE_THINK_TICKS, self._speak_think_ticks + 1))
            self._place_bubble()
            if self._speak_think_ticks >= self.BUBBLE_THINK_TICKS:
                self.type_timer.stop()
                self.type_index = 0
                self.bubble.setText('')
                self._place_bubble()
                self.type_timer.start(self._char_delay(1))
            return
        if self.type_index < len(self.type_buffer):
            self.type_index += 1
            self.bubble.setText(self.type_buffer[:self.type_index])
            self._place_bubble()
            self.type_timer.start(self._char_delay(self.type_index))
        else:
            self.type_timer.stop()
            self._schedule_bubble_hide()

    def _char_delay(self, pos):
        """逐字间隔（v6.60）：标点后停顿 + 26–48ms 随机"""
        txt = self.type_buffer
        prev = txt[pos - 1] if 0 < pos <= len(txt) else ''
        if prev in '。！？!?…':
            return self.BUBBLE_PAUSE_SENTENCE_MS
        if prev in '，,、；;：':
            return self.BUBBLE_PAUSE_COMMA_MS
        if prev == '\n':
            return self.BUBBLE_PAUSE_NEWLINE_MS
        return random.randint(self.BUBBLE_TYPE_FAST_MS, self.BUBBLE_TYPE_SLOW_MS)

    def _hide_bubble(self):
        """隐藏气泡，并取出排队的下一条（v6.60：队列代替覆盖）"""
        self.bubble.hide()
        self.type_timer.stop()
        self.bubble_hide_timer.stop()
        self._speak_busy = False
        # v6.60 批 3 / v6.61：扒边探头后自动收回（收回路径收敛至 _rehide_after_probe）
        if getattr(self, '_dock_rehide', False):
            self._rehide_after_probe()
        if self._speak_queue:
            text, immediate = self._speak_queue.pop(0)
            QTimer.singleShot(self.BUBBLE_GAP_MS,
                              lambda t=text, i=immediate: self._speak_begin(t, i))

    def _bubble_hover(self, on):
        """悬停暂停（v6.60）：移入→停住不倒计时；移开→再给 2 秒后继续"""
        self._bubble_hover_paused = bool(on)
        if on:
            self.bubble_hide_timer.stop()
            self.type_timer.stop()
        elif self.bubble.isVisible() or self._speak_busy:
            if self._speak_busy:
                self.type_timer.start(self._char_delay(max(1, self.type_index)))
            else:
                self._schedule_bubble_hide(extra_ms=2000)

    # ---- v6.60 批 2：系统状态条 ----
    # 系统通知（配置变更 / 文件操作 / 能力可用性 / 进度）原先以「桌宠」身份写进聊天列表，
    # 使用者反馈「污染会话、太人机」。现改为窗口底部一条细状态条：
    # 不进聊天列表（display_msgs）、不进模型上下文（chat_history_msgs），只额外记一条日志。
    STATUS_MS = 2500                     # 状态条默认停留时长
    # v3.3（Owner 2026-10-24）：状态提示统一走**人物气泡**；超过这个长度或含换行
    #   才退回底部状态条（气泡装不下，硬塞会把窗口撑爆）。
    #   定 40 的依据：全仓 124 处 _notify 里文案中位数 13 字，>40 字只有 2 处。
    NOTIFY_BUBBLE_MAX_CHARS = 40
    COST_NOTIFY_MS = 6000                # 费用提示停留时长（v6.61：太短看不清）

    def _init_status_bar(self):
        """创建底部状态条（悬浮定位，不参与布局，避免挤压立绘导致上下跳动）"""
        self.status_bar = QLabel('', self)
        self.status_bar.setParent(self)
        self.status_bar.setAlignment(Qt.AlignCenter)
        self.status_bar.setMaximumHeight(40)
        self.status_bar.setAttribute(Qt.WA_TransparentForMouseEvents, True)  # 不挡立绘点击
        self.status_bar.hide()
        self._style_status_bar()
        self.status_hide_timer = QTimer(self)
        self.status_hide_timer.setSingleShot(True)
        self.status_hide_timer.timeout.connect(self.status_bar.hide)

    def _style_status_bar(self):
        """状态条配色走主题 token（不写死颜色；切主题时由 _apply_theme 重新调用）"""
        try:
            t = self.theme or {}
            bg = t.get('say_bg') or t.get('panel_bg') or t.get('ui_board_bg')
            fg = t.get('hint_text') or t.get('text') or t.get('ui_text')
            bd = t.get('say_border') or bg
            if bg and fg:
                self.status_bar.setStyleSheet(
                    'QLabel{background:%s;color:%s;border:1px solid %s;'
                    'border-radius:4px;padding:2px 8px;font-size:11px;}' % (bg, fg, bd))
        except Exception as e:
            log.debug('状态条样式应用失败：%s', e)

    def _place_status_bar(self):
        """贴在窗口底部（窗口小且会随扒边变窄，这里按实际宽度夹一下）"""
        try:
            if not self.status_bar.isVisible():
                return
            avail = max(60, self.width() - 8)
            w = min(max(self.status_bar.sizeHint().width(), 60), avail)
            h = min(max(self.status_bar.sizeHint().height(), 16), 40)
            self.status_bar.setGeometry(4, max(0, self.height() - h - 2), w, h)
            self.status_bar.raise_()
        except Exception:
            pass

    #: `_notify` 自动判「这是失败还是普通提示」用的词（2026-11-16 治碎片化②）
    #:
    #: 为什么要判：147 处 `_notify` 里混着 44 处真失败（导出失败/保存失败/Live2D 初始化失败…）
    #: 与 103 处普通提示/空态。日志前缀统一是「提示：」，用户和排查的人都分不出来。
    #: 逐个改 44 个调用点风险大（147 处调用、130 处测试涉及），所以按文本自动推断。
    #:
    #: ⚠ 空态词（没有 / 未选择 / 还没有）**不算失败** —— 「没有可导出的聊天记录」
    #:   是用户点了导出但确实没记录，属正常空态，不是错误。
    NOTIFY_FAIL_WORDS = ('失败', '异常', '错误', '未能', '无法', '缺失',
                         '没能', '出错', '不通过', '超时', '故障', '不可用',
                         '未配置',   # 配置缺失（与「未选择」不同：后者是空态）
                         '依赖缺失', '读不到')

    def _notify_level(self, text):
        """判定一条提示是失败（error）还是普通提示（info）。"""
        t = str(text or '')
        return 'error' if any(w in t for w in self.NOTIFY_FAIL_WORDS) else 'info'

    def _notify(self, text, ms=None, level=None):
        """系统状态提示：**人物气泡优先**，长文本/多行退回底部状态条

        v3.3（Owner 2026-10-24）：「这些都统一走人物弹出气泡那里吧」
          - 单行且 ≤ NOTIFY_BUBBLE_MAX_CHARS → 人物气泡（immediate，不逐字）
          - 长文本 / 多行 → 底部状态条（气泡装不下）
          - 气泡队列满 → 回落状态条（**不丢信息**；say_plain 满队列原本会静默丢弃）
        无论走哪条路：都 `status_bar.setText()`（兜底 + 兼容既有断言）、只写日志，
        **不写聊天列表、不进模型上下文**。非主线程调用自动转主线程。

        ⚠ 日志前缀由「状态条：」改为「提示：」—— 因为现在多数走气泡，叫状态条是错的。
          按「提示：」grep 可见全部；历史日志里旧前缀仍是「状态条：」。

        ``level``（2026-11-16 治碎片化②）：``'info'`` / ``'error'``。
        不传则按 ``NOTIFY_FAIL_WORDS`` 自动推断。
        失败类日志写 **warning 级 + 前缀「失败提示：」**，
        这样 `grep 失败提示` 能一眼捞出所有失败，不必在 147 处提示里翻。
        """
        text = self._strip_emotion_tags(str(text))[0].strip()
        if not text:
            return
        if threading.current_thread() is not threading.main_thread():
            self._run_on_ui(lambda t=text, m=ms, lv=level: self._notify(t, m, lv))
            return
        lv = level if level in ('info', 'error') else self._notify_level(text)
        try:
            if lv == 'error':
                log.warning('失败提示：%s', text)
            else:
                log.info('提示：%s', text)
        except Exception:
            pass

        _to_bubble = False
        try:
            _one_line = ('\n' not in text) and ('\r' not in text)
            if _one_line and len(text) <= self.NOTIFY_BUBBLE_MAX_CHARS:
                _to_bubble = self._notify_via_bubble(text, ms)
        except Exception as _exc:
            _silent_log('_notify:bubble', _exc)

        if getattr(self, 'status_bar', None) is None:
            return
        # 文本照旧写进去：长文本显示要用它，既有断言也读它
        self.status_bar.setText(text)
        if _to_bubble:
            # 气泡已经承担显示职责 → 收起状态条，避免同一句话出现两遍
            try:
                self.status_hide_timer.stop()
                self.status_bar.hide()
            except Exception as _exc:
                _silent_log('_notify:hide_status_bar', _exc)
            return
        self.status_bar.show()
        self._place_status_bar()
        self.status_hide_timer.start(int(ms or self.STATUS_MS))

    def _notify_via_bubble(self, text, ms=None):
        """把一条状态提示交给人物气泡；返回 True=气泡已接走，False=请调用方退回状态条

        ``ms``：调用方要求的停留时长（如余额提示 8000）。明确给了就用它，
        否则用气泡按字数算的时长 —— 不传就静默缩短，属回退。

        退回的两种情形（都**不丢信息**）：
        1. 气泡控件还没建好（启动早期）
        2. 气泡正被占用（`_speak_busy`）—— 见下

        ⚠ v3.6 fix（评审-111 §2 报的 P0，我自己复现确认）：
          原来只判「忙 **且** 队列满」，漏了「忙但未满」这一种。此时 say_plain
          走的是排队分支（不立即显示），本方法却返回 True ⇒ `_notify` 把状态条
          hide 掉 ⇒ **气泡还停在上一句、状态条被收起，两条通道同时不可用**，
          用户在这段时间里什么都看不到。
          实测（复现-P0忙未满.py）：
            A 空闲     → 用户可见 ✓
            B 忙未满   → 用户看不到 ✗  ← 就是这个洞
            C 忙已满   → 用户可见 ✓
          AI 逐字回答期间 `_speak_busy` 会长达几秒到几十秒，而这段时间用户完全
          可能点保存、查余额、备份记忆 —— 那些提示一个都看不见。

          修法：**忙就一律回落状态条**。状态提示的价值在于「即时」，
          "保存失败"晚 20 秒出现等于没出现。
          （真排队也行，但那就不能 hide 状态条，否则又变成「气泡和状态条
            同一句话显示两遍」—— 那是第 1 处断言禁止的。）
        """
        try:
            if getattr(self, 'bubble', None) is None:
                return False
            if getattr(self, '_speak_busy', False):
                return False
            self.say_plain(text, immediate=True)
            # ms 明确给了 → 覆盖气泡按字数算的停留（否则 8 秒的提示会被缩短到 6 秒）
            if ms:
                try:
                    self.bubble_hide_timer.start(int(ms))
                except Exception as _exc:
                    _silent_log('_notify_via_bubble:hold', _exc)
            return True
        except Exception as _exc:
            _silent_log('_notify_via_bubble', _exc)
            return False

    # ---- v6.60 批 3：关心通道（独立外观 + 可点开接话 + 回忆日志留痕） ----
    # 此前关心/回访/提醒与系统提示共用一个气泡外观、且“气泡 + 聊天列表”各写一遍（重复），
    # 使用者反馈「开了主动关心会混在一起、效果不明显」。现关心走独立样式与独立记录。
    _CARE_LABEL = {'care': '主动关心', 'remind': '提醒', 'greet': '问候'}

    # ---------- 喂食：食物表（2026-10-31，Owner：「可以选择一些更多样性的食物」）----------
    #
    # ⚠ 设计取舍：素材里只有一张 flash_eating.png，**没有不同食物的立绘**
    #   ⇒ 食物的差异只能体现在 emoji / 饱食恢复量 / 台词上，立绘统一用 eating。
    # ⚠ 好感增量**不按食物区分**，统一走 EVENTS 里的 feed 事件（+2，30 分钟冷却）：
    #   按食物给不同好感会绕开 EVENTS 的防刷设计（冷却 / 每日上限），
    #   要改那套得动整个事件系统，收益不成比例。
    FOODS = {
        'noodle': {'name': '面', 'emoji': '🍜', 'restore': 40, 'line': '这个面好好吃！'},
        'cake':   {'name': '小蛋糕', 'emoji': '🍰', 'restore': 28, 'line': '甜甜的～谢谢！'},
        'rice':   {'name': '饭', 'emoji': '🍚', 'restore': 45, 'line': '吃饱啦，有精神了！'},
        'tea':    {'name': '奶茶', 'emoji': '🧋', 'restore': 20, 'line': '喝一口，暖暖的。'},
        'apple':  {'name': '苹果', 'emoji': '🍎', 'restore': 22, 'line': '脆脆的，很新鲜！'},
        'candy':  {'name': '糖', 'emoji': '🍬', 'restore': 12, 'line': '就一颗哦…嘿嘿。'},
    }
    #: 默认食物（右键「喂食」不带参数时用）
    FOOD_DEFAULT = 'noodle'

    #: 食物 → 动作图状态（2026-11-01，Owner：「有多样化的食物那么应该有对应的动作图片」）
    #:
    #: 素材来源：以 flash_eating.png 作角色参考，逐个生成后抠图（见 tools/… 的处理说明）。
    #: 实测与基准一致：透明比例 63~65%（基准 64.1%）、角色包围盒 727x935（基准 734x939）
    #:   ⇒ 同规格同构图，切换动作时角色不会跳。
    #: ⚠ noodle 复用现有 flash_eating.png（本来就是「吃面」），不重复做素材。
    FOOD_STATE = {
        'noodle': 'eating',       # 现有素材：端碗吃面
        'rice':   'eat_rice',     # 新素材：捧饭碗夹饭
        'cake':   'eat_cake',     # 新素材：捧小蛋糕咬一口
        'tea':    'eat_tea',      # 新素材：含着吸管喝珍珠奶茶
        'apple':  'eat_apple',    # 新素材：抱着红苹果要吃
        'candy':  'eat_candy',    # 新素材：捏着糖凑到嘴边
    }

    def _affection_now(self):
        """当前角色好感度快照（写回忆时记「当时关系多深」用）

        v3.1：不编数字 —— 取不到就返回 None，回忆里留空，回头能看出这段没采到。
        """
        try:
            return int(self.affection.snapshot(self.current)['affection'])
        except Exception as _exc:
            _silent_log('_affection_now', _exc)
            return None

    def say_care(self, text, kind='care', mark_purpose=True, emotion_hint=''):
        """关心气泡（v6.60 批 3）

        - 外观：左侧 accent 色条（与普通说话气泡一眼分开）
        - 鼠标变手型 + tooltip，点一下 → 展开到聊天列表（可接着回）
        - 留痕：写入回忆日志（memory_events）；**不写聊天列表**
          ⚠ 2026-10-31 更正：原文写「不进模型上下文」，与实现相反 —— 
          关心件会被 memory_events.prompt_hint 注入 system prompt。现仅
          「余额/花费/问候模板」三类可重算播报被 is_recomputable_notice 排除。
        - 停留：≥8 秒，且悬停暂停（见 _bubble_hold_ms）
        非主线程调用自动转主线程。
        """
        # v3.1：情绪标签里的情绪**留下来**写进回忆（原先只取 [0]，把情绪丢了）
        text, _em_pending, _emotions = self._strip_emotion_tags(str(text))
        text = text.strip()
        # v3.2：文本里没标签时，用调用方已经解析出的情绪兜底。
        #   实测：所有 say_care 调用方都不带 [emotion:] 标签 ⇒ 不给兜底，
        #   这条采集链路等于永远不生效（真实库 200 条 emotion 全空）。
        if not _emotions and emotion_hint:
            _emotions = [str(emotion_hint).strip()] if str(emotion_hint).strip() else []
        if not text:
            return
        if threading.current_thread() is not threading.main_thread():
            # v3.1c（评审-107 §3）：原来漏转发 mark_purpose → 非主线程调用时
            #   重入后走默认 True ⇒ 静默打上 care 用途标（串到下一次真对话）
            self._run_on_ui(lambda t=text, k=kind, m=mark_purpose:
                            self.say_care(t, k, m))
            return
        self._bubble_mode = 'care'
        self._care_click_text = text
        self._care_kind = kind if kind in self._CARE_LABEL else 'care'
        # 批 C：标记本轮用途为**主动关心** ✓（供记账分项；一次性 ✓ 由 `_run_task` 消费 ✗）
        # v3.1：`mark_purpose=False` 时不打标 —— 余额盯梢不是「主动关心」，
        #   否则下一次真对话的用途会被错记成 care，用途分项就不准了
        if mark_purpose:
            self._pending_purpose = 'care'
        try:
            pb.apply_say_bubble_theme(self.bubble, self.theme, 'care')
            self.bubble.setCursor(Qt.PointingHandCursor)
            self.bubble.setToolTip('点一下 → 展开到聊天，接着聊')
        except Exception as e:
            log.debug('关心气泡样式失败：%s', e)
        try:
            label = self._CARE_LABEL.get(self._care_kind, '关心')
            self.memories.add(self.current, 'event',
                              '%s：%s' % (label, text[:28]),
                              text,
                              emotion=','.join(_emotions)[:20],
                              affection_at=self._affection_now(),
                              # v3.4：这是桌宠自己推的（定时/情绪触发），不是主人说的。
                              #   合并时只记次数不涨权重，否则定时器跑几十次就推满格。
                              origin='pet')
        except Exception as e:
            log.debug('关心入回忆日志失败：%s', e)
        # 一次性提示（本次运行第一条关心）：告知气泡可点（不污染聊天列表）
        if not getattr(self, '_care_hint_shown', False):
            self._care_hint_shown = True
            self._notify('提示：点一下关心气泡可展开到聊天', ms=4000)
        self._speak_begin(text, immediate=False)

    def _reset_bubble_mode(self):
        """回到普通说话气泡样式（v6.60 批 3）"""
        self._bubble_mode = 'say'
        self._care_click_text = ''
        try:
            pb.apply_say_bubble_theme(self.bubble, self.theme, 'say')
            self.bubble.setCursor(Qt.ArrowCursor)
            self.bubble.setToolTip('')
        except Exception:
            pass

    def _bubble_clicked(self, event=None):
        """点关心气泡 → 展开到聊天列表并打开聊天窗（v6.60 批 3）

        普通说话气泡点击无副作用（不把自言自语塞进聊天记录）。
        注意：只有用户显式点击才写聊天列表——这是「关心不污染会话」与「可接着聊」的平衡点。
        """
        try:
            if self._bubble_mode == 'care' and self._care_click_text:
                text = self._care_click_text
                self._reset_bubble_mode()
                # v6.61：扒边窄窗里展开聊天会被截断 —— 用户主动点击时允许弹出（不算「自动探头」）
                if self._edge_side is not None and self._edge_mode == 'peek' and not self._edge_popped:
                    try:
                        self._popup_from_dock()
                        self._dock_rehide = False
                    except Exception as e:
                        log.debug('点关心气泡时弹出失败：%s', e)
                self._append_chat('桌宠', text)
                self.chat_panel.show()
                self._chat_scroll_bottom()
                self._hide_bubble()
                return
            # 普通气泡：点击不做事（事件交回默认处理）
            if event is not None and hasattr(QLabel, 'mousePressEvent'):
                QLabel.mousePressEvent(self.bubble, event)
        except Exception as e:
            log.debug('关心气泡展开失败：%s', e)

    def show_emotion(self, emoji, ms=2000):
        """头顶 emoji 气泡（情绪表达，不挡脸）"""
        self.bubble.setText(str(emoji))
        self.bubble.show()
        self._place_bubble()
        self.bubble_hide_timer.start(ms)

    # ---------- 说话/思考 ----------
    def _char_lines(self, key):
        """按当前语言取角色台词（greetings/think_lines/happy_lines/scared_lines）"""
        conf = CHARACTERS[self.current]
        if getattr(self, 'language', 'zh') == 'en':
            return conf.get(key + '_en') or conf.get(key) or []
        return conf.get(key) or []

    def say_random(self, into_history=False):
        """随机说一句问候（实现已搬至 pet_anim.say_random）

        v3.1：默认**不写聊天历史**（只出气泡）；右键「说点什么」传 into_history=True
        """
        return anim.say_random(self, into_history=into_history)
    def do_thinking(self):
        """思考状态（3 秒后恢复）"""
        if self.sleeping:
            return
        self.state = 'thinking'
        self.phase = 0
        lines = self._char_lines('think_lines')
        text = random.choice(lines) if lines else 'Hmm…'
        self.say_plain(text)
        self._notify(text)
        self._show_state_image('thinking')
        if self.thinking_timer is not None:
            self.thinking_timer.stop()
        self.thinking_timer = QTimer(self)
        self.thinking_timer.setSingleShot(True)
        self.thinking_timer.timeout.connect(self._end_thinking)
        self.thinking_timer.start(3000)

    def _end_thinking(self):
        if not self.sleeping and self.state == 'thinking':
            self.state = 'idle'
            self._show_idle()

    def _restore_state_after_emotion(self):
        """情绪立绘结束后恢复（v6.79）：仍低饱食 → 回饥饿态；否则交回 pet_anim 原语回待机
        （Owner 2026-09-23 14:53：饥饿期间被情绪接管，情绪收尾后仍回饥饿状态）"""
        return self._rest_idle_or_hungry(lambda: anim.restore_after_emotion(self))
    # ---------- 场景动作 ----------
    def play_scene(self, key):
        """播放场景动作立绘（6 秒后恢复待机）
        （实现已搬至 pet_anim.play_scene）"""
        return anim.play_scene(self, key)
    def _end_scene(self):
        """场景动作结束（v6.79）：仍低饱食 → 回饥饿态；否则交回 pet_anim 原语回待机"""
        return self._rest_idle_or_hungry(lambda: anim.end_scene(self))

    def _warn_unknown_scene(self, key):
        """未登记的场景动作键（v6.79 缺陷 75）：降级保可用，同时**写审计 warning 保可诊** ——
        未知键是「代码与数据不同步」的信号 ✗，完全静默会把它丢掉（定稿依据：外部评审 88 号 ✓）。"""
        try:
            import governance as _gov
            _gov.log_event('warn', 'ui.scene', '场景动作',
                           '未登记的 key：%s（已降级为「还没准备好」）' % key, allowed=True)
        except Exception as _exc:
            _silent_log('_warn_unknown_scene', _exc)
    # ---------- 眨眼 ----------
    def _do_blink(self):
        """眨眼定时器回调（实现已搬至 pet_anim.blink_tick）"""
        return anim.blink_tick(self)
    def _blend_end(self):
        """眨眼结束收尾（实现已搬至 pet_anim.blend_end）"""
        return anim.blend_end(self)
    # ---------- 聊天窗口 ----------
    def _record_api_usage(self, resp, fallback_model=''):
        """从 API 响应解析 usage 并记录（v6.18 自监控）

        fallback_model：流式响应体不带 model 字段时，用本次实际请求的模型补上
        （原先流式只传 usage → model 为空串 → 费用一律按兜底价算）"""
        try:
            dbg = os.path.join(BASE_DIR, '_apistats_debug.log')
            with open(dbg, 'a', encoding='utf-8') as _f:
                _f.write(f"[{datetime.datetime.now().strftime('%H:%M:%S')}] "
                         f"type={type(resp).__name__} keys={list(resp.keys())[:6] if isinstance(resp, dict) else '-'} "
                         f"usage={'有' if isinstance(resp, dict) and resp.get('usage') else '无'}\n")
        except Exception as _exc:
            _silent_log('_record_api_usage:3839', _exc, user_facing=True)   # v1-B：记账失败→账不准（闸门依赖它）
        try:
            if not isinstance(resp, dict):
                return
            usage = resp.get('usage')
            if not usage:
                return
            model = resp.get('model') or fallback_model or ''
            cost = self.api_stats.record(usage, model,
                                         purpose=getattr(self, '_cur_task_purpose', 'chat'))
            # v6.62：模型没配价格时提醒一次（不再拿别人价目编数字，但要让用户知道钱没算上）
            try:
                _last = self.api_stats.last or {}
                if _last.get('price_unknown') and not getattr(self, '_unknown_price_notified', False):
                    self._unknown_price_notified = True
                    if model:
                        self._notify('⚠ 模型 %s 未配置价格，费用未计入「设置 → 模型管理」可填' % model,
                                     ms=self.COST_NOTIFY_MS)
            except Exception as _exc:
                _silent_log('_record_api_usage:price_unknown', _exc, user_facing=True)   # v1-B：记账失败
            if cost:
                self.cost_bubble_signal.emit(cost)  # v6.30 费用气泡
            # v6.61：余额缓存过期（默认 10 分钟）→ 后台静默刷一次（不弹提示、不阻塞）
            try:
                if self.api_stats.balance_stale(getattr(self, 'balance_auto_minutes', 10)):
                    self._query_balance_async(manual=False)
            except Exception as _exc:
                # ⭐ 风险 1 第一批（夜检报告）：网络路径失败至少留日志 ✓
                #   （仍**不弹提示** ✓ 保持原有“不打扰”语义 ✗）
                _silent_log('_record_api_usage:balance_auto', _exc)
        except Exception as _exc:
            _silent_log('_record_api_usage:3851', _exc, user_facing=True)   # v1-B：记账失败

    def _show_api_stats_history(self):
        """显示最近 API 调用历史（消息框）"""
        from PySide6.QtWidgets import QMessageBox
        st = self.api_stats
        with st.lock:
            calls = list(reversed(st.calls[-20:]))
            today = dict(st.today)
            total = dict(st.total)
        lines = [f"今日 {today.get('count',0)}次/{today.get('total',0)}tok/{today.get('cost',0):.4f}元 · 累计 {total.get('count',0)}次/{total.get('total',0)}tok/{total.get('cost',0):.4f}元", '']
        if not calls:
            lines.append('（暂无调用记录——发消息后自动统计）')
        for c in calls:
            flag = ' ⚠价格未知' if c.get('price_unknown') else ''
            lines.append(f"{c['time']} {c['model']} in{c['prompt']} out{c['completion']} 缓存{c['cache_hit']}hit {c['cost']:.4f}元{flag}")
        QMessageBox.information(self, 'API 统计历史', '\n'.join(lines))

    def _show_model_stats(self):
        """按模型汇总用量与费用（含价格未知提示）——看清钱花在哪个模型上"""
        from PySide6.QtWidgets import QMessageBox
        rows = self.api_stats.model_breakdown()
        if not rows:
            QMessageBox.information(self, '按模型统计', '（暂无调用记录——发消息后自动统计）')
            return
        lines = ['按模型汇总（终身口径）', '']
        for r in rows:
            lines.append('· %s' % r.get('model', '?'))
            lines.append('    %d 次 · 输入 %s / 输出 %s · 费用 %.4f 元'
                         % (r.get('count', 0), format(r.get('prompt', 0), ','),
                            format(r.get('completion', 0), ','), float(r.get('cost') or 0)))
            if r.get('unknown'):
                lines.append('    ⚠ 其中 %d 次价格未知（按兜底价估算，去「模型管理」把价格补上）'
                             % r['unknown'])
        tot = sum(float(r.get('cost') or 0) for r in rows)
        unk = sum(int(r.get('unknown') or 0) for r in rows)
        lines.append('')
        lines.append('合计 %.4f 元' % tot
                     + ('；其中 %d 次是价格未知的估算' % unk if unk else ''))
        QMessageBox.information(self, '按模型统计', '\n'.join(lines))

    def _close_usage_stats(self):
        """关掉「用量分析」窗口（设置面板关闭时自动调用）

        为什么需要它（Owner 2026-10-24 实测）：
          把 dlg 的 parent 设成设置面板，本以为 parent 关掉时会连带关闭；
          实测 **QDialog 是顶层窗口，parent.hide() 不会隐藏它**
          ⇒ 留下一个孤儿窗口浮在桌面上，用户还得手动关第二次。
        """
        dlg = getattr(self, '_usage_stats_dlg', None)
        self._usage_stats_dlg = None
        if dlg is None:
            return
        try:
            dlg.close()
        except Exception as _exc:
            # RuntimeError = C++ 对象已被 parent 连带销毁（Qt 语义），属预期内：
            #   此时只剩 Python wrapper，close() 必然抛，清引用即可，不必落错误日志。
            #   其余异常才是真问题，必须留痕（对齐 test_silent_guard 的护栏口径）。
            if not isinstance(_exc, RuntimeError):
                _silent_log('_close_usage_stats', _exc)

    def _open_usage_stats(self, parent=None):
        """打开/关闭「📈 用量分析」大窗（按天表格 + 柱状趋势 + 用途/模型占比）

        v3.4（Owner 2026-10-24「统计更丰富一点，比如花到哪个模块、时间啊」）
        与「📊 统计悬浮窗」分工：小窗=实时看今日，本窗=看历史趋势。

        ``parent``：设置页会显式传自己，右键菜单不传走探测。

        ⚠ v3.6e（Owner 2026-10-24 报的真问题）：**必须非模态 show()，不能用 exec()**
          原实现 `dlg.exec()` 是应用级模态，会 disable 它的 parent（设置面板）
          ⇒ **设置面板的「关闭」按钮点不到**，用户想关整个设置却关不掉。

          这是我自己写出来的：v3.4 为了躲 v3.1d 那个「看得见点不动」，
          用了 exec() 让它能激活 —— 结果制造了反向问题「父窗关不掉」。

          为什么不用 WindowModal：同样会挡 parent，症状不变。
          用量分析是**只读查看窗**（不写文件、不改统计值），
          没有「必须先处理完」的语义，**不该阻塞任何操作**。

          toggle 语义（与「📊 统计悬浮窗」一致）：已有窗开着时再点一次 = 关掉，
          避免连点开出多个窗。

          parent 仍传：设置面板关闭时，子窗跟着消失
          ⇒ 用户点设置「关闭」= 整个设置连同用量分析一起关，符合直觉。
        """
        # toggle：已有窗 → 关掉它
        _existing = getattr(self, '_usage_stats_dlg', None)
        if _existing is not None:
            try:
                if not _existing.isHidden():
                    _existing.close()
                    self._usage_stats_dlg = None
                    return
            except RuntimeError:
                # C++ 侧已被 parent 连带销毁（Qt 对象失效）→ 清引用后当没有
                self._usage_stats_dlg = None
            except Exception as _exc:
                _silent_log('_open_usage_stats:toggle', _exc)
                self._usage_stats_dlg = None

        _modal = parent
        if _modal is None:
            try:
                from PySide6.QtWidgets import QApplication as _QA
                _modal = _QA.activeModalWidget()
            except Exception as _exc:
                _silent_log('_open_usage_stats:modal', _exc)
        try:
            from stats_ui import UsageStatsDialog
            dlg = UsageStatsDialog(self, parent=_modal)
            # show() 后必须留强引用，否则 Python GC 会把窗口收走（窗口闪一下就没了）
            self._usage_stats_dlg = dlg
            dlg.show()
            # ⚠ 设置面板关闭时**主动**关掉本窗（实测：QDialog 作为 parent 的子窗，
            #   parent.hide() 不会连带隐藏它 —— 会留一个孤儿窗口浮在桌面上）。
            #   用 UniqueConnection 防重复连接累积；非 QDialog 无 finished 则跳过。
            if _modal is not None:
                try:
                    from PySide6.QtCore import Qt as _Qt2
                    _modal.finished.connect(self._close_usage_stats, _Qt2.UniqueConnection)
                except Exception as _exc:
                    _silent_log('_open_usage_stats:connect_finished', _exc)
        except Exception as _exc:
            self._usage_stats_dlg = None
            _silent_log('_open_usage_stats', _exc, user_facing=True)

    def _toggle_api_stats_window(self, parent=None):
        """开关 API 统计悬浮窗（透明置顶小窗，实时刷新 + 缓存命中率图表）"""
        WIN_W = 320          # v6.62：宽度固定 320，高度按内容算（不再写死）
        if self._api_stats_win is not None:
            try:
                self._api_stats_win.close()
            except Exception:
                pass
            self._api_stats_win = None
            return
        from PySide6.QtWidgets import QVBoxLayout as _VL, QProgressBar, QPushButton

        # v3.1d（Owner 2026-10-24 反馈「设置面板开着时统计窗关不掉」）：
        #   设置面板是 `dlg.exec()` = **应用级模态**，而这里原来建的是**无 parent**
        #   顶层窗。真机实测（收件箱/02-加工/实测-模态是否挡住统计窗.py）：
        #     activeModalWidget=QDialog 期间，无父窗 activateWindow 后**仍不是活动窗**
        #   ⇒ 加了 WindowStaysOnTopHint 就成了「看得见、点不动」，必须先关设置。
        #
        #   ⚠ 必须**构造时**传 parent：对照实验（对照-建窗方式与模态.py）三种写法
        #     A 先 QWidget() 再 setParent(dlg) → 仍不能激活 ✗
        #     B QWidget(dlg) 构造带 parent     → 能激活     ✓
        #     C QWidget() 无 parent            → 不能激活 ✗
        #   ⇒ 所以先探测模态窗，再决定构造参数；不能建完再 setParent。
        # v3.1e（评审-108 §6.2）：**显式传参优先，全局探测兜底**
        #   理由：调用方（设置面板）天然知道自己正在模态里，比瞬时探测准；
        #   探测有窗口期（exec() 之前 / show() 之后 exec() 之前 / 平台延迟）。
        #   右键菜单那条路没有 parent 可传，才落到探测。
        _modal = parent
        if _modal is None:
            try:
                from PySide6.QtWidgets import QApplication as _QA
                _modal = _QA.activeModalWidget()
            except Exception as _exc:
                _silent_log('_toggle_api_stats_window:modal', _exc)

        win = QWidget(_modal) if _modal is not None else QWidget()
        win.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint |
                           Qt.Tool | Qt.NoDropShadowWindowHint)
        win.setAttribute(Qt.WA_TranslucentBackground)
        self._set_themed_qss(win, lambda: (          # v6.58 主题化
            "QWidget#ap { background: %s; border: 1px solid %s;" % (self._tk('ui_stats_bg'), self._tk('ui_border_soft'))
            + " border-radius: 10px; }"
            + "QLabel { color: %s; font-size: 11px; background: transparent; }" % self._tk('ui_text')
            + "QLabel#t { color: %s; font-size: 12px; font-weight: bold; }" % self._tk('ui_accent')
            + "QLabel#v { color: %s; font-size: 11px; }" % self._tk('ui_green')
            # 账户级（余额）用橙色：与堆叠图里「账户里别处」同色，语义一致
            + "QLabel#vb { color: %s; font-size: 11px; }" % self._tk('ui_orange')
            + "QLabel#d { color: %s; font-size: 10px; }" % self._tk('ui_text_dim')
            + "QProgressBar { background: %s; border: none; border-radius: 4px;" % self._tk('ui_stats_track')
            + " text-align: center; color: %s; font-size: 10px; }" % self._tk('ui_text')
            + "QProgressBar::chunk { background: %s; border-radius: 4px; }" % self._tk('ui_green')))
        panel = QWidget(win)
        panel.setObjectName('ap')
        v = _VL(panel)
        v.setContentsMargins(10, 6, 10, 6)
        v.setSpacing(3)
        title = QLabel('\U0001F4CA API 统计')
        title.setObjectName('t')
        v.addWidget(title)

        def _fmt(n):
            try:
                n = float(n or 0)
            except Exception:
                return '0'
            if n >= 1e8:
                return f'{n/1e8:.1f}亿'
            if n >= 1e4:
                return f'{n/1e4:.1f}万'
            if n >= 1e3:
                return f'{n/1e3:.1f}k'
            return f'{int(n)}'

        l_last = QLabel('最近: —'); l_last.setObjectName('v')
        l_cache = QLabel('缓存: —'); l_cache.setObjectName('d')
        cache_bar = QProgressBar()
        cache_bar.setRange(0, 100)
        cache_bar.setValue(0)
        cache_bar.setFixedHeight(10)
        l_today = QLabel('今日: —'); l_today.setObjectName('v')
        l_total = QLabel('累计: —'); l_total.setObjectName('v')
        l_app = QLabel('来源: —'); l_app.setObjectName('d')
        # 2026-10-28：余额是**账户级**（全项目共享，别处也在花），
        #   与「今日/累计」（桌宠自己算的）同色会误导 ⇒ 单独一个 objectName。
        l_bal = QLabel('余额: 未查询'); l_bal.setObjectName('vb')   # v6.61
        l_bal.setWordWrap(False)                                   # v6.62：不允许换行撑宽窗口
        lbl_slot = QLabel('时段: —'); lbl_slot.setObjectName('d')   # v6.62：当前是按高峰还是空闲计价
        # v6.62：未配置价格的调用单独一行（不塞进「今日」行 —— 那行会被按像素收口截掉）
        lbl_unk = QLabel(''); lbl_unk.setObjectName('d')
        btn_bal = QPushButton('💰 查询余额')
        btn_bal.setFixedWidth(150)      # v6.62：只占一半宽，四周留出可拖动区域
        btn_bal.clicked.connect(lambda: self._query_balance_async(True))
        v.addWidget(l_last); v.addWidget(l_cache); v.addWidget(cache_bar)
        v.addWidget(l_today); v.addWidget(l_total); v.addWidget(l_app)
        v.addWidget(lbl_slot)
        v.addWidget(lbl_unk)
        v.addWidget(l_bal); v.addWidget(btn_bal, 0, Qt.AlignHCenter)

        def refresh():
            st = self.api_stats
            with st.lock:
                last = st.last
                today = dict(st.today)
                total = dict(st.total)
            if last:
                warn = '  ⚠ 价格未知（按兜底价估算）' if last.get('price_unknown') else ''
                l_last.setText(f"最近: {last['model']} {_fmt(last['prompt'])}in/{_fmt(last['completion'])}out "
                               f"{last['cost']:.4f}元{warn}")
            hit = today.get('cache_hit', 0) or 0
            miss = today.get('cache_miss', 0) or 0
            l_cache.setText(f"缓存: {_fmt(hit)} 命中 / {_fmt(miss)} 未命中")
            total_in = hit + miss
            rate = int(hit / total_in * 100) if total_in else 0
            cache_bar.setValue(rate)
            cache_bar.setFormat(f'缓存命中率 {rate}%')
            l_today.setText(f"今日: {today.get('count',0)}次 · {_fmt(today.get('total',0))} tok · {today.get('cost',0):.4f}元")
            l_total.setText(f"累计: {total.get('count',0)}次 · {_fmt(total.get('total',0))} tok · {total.get('cost',0):.4f}元")
            by_app = today.get('by_app', {})
            if by_app:
                # v6.62：来源行可能无限长（多个 app），只列前 3 个并截断，避免把窗口顶宽
                _items = list(by_app.items())[:3]
                parts = [f"{k} {v['count']}次/{_fmt(v['total'])}tok" for k, v in _items]
                if len(by_app) > 3:
                    parts.append('…')
                l_app.setText(('来源: ' + ' · '.join(parts))[:64])
            else:
                l_app.setText('来源: —')
            # v6.61：余额常驻行（无缓存时明说「未查询」，不编数字）
            # v6.62 fix：文案改短 + 完整信息进 tooltip —— 原先「余额: ¥70.68（赠金 …）· 3 分钟前更新」
            # 把 320px 窗口的布局最小宽度顶到 361px（装不下 → 挤压/抖动）
            try:
                short = st.balance_text(False)
                if short:
                    l_bal.setText('余额: %s · %s' % (short, st.balance_updated_text()))
                    l_bal.setToolTip(st.balance_text(True) + '\n' + st.balance_updated_text())
                else:
                    l_bal.setText('余额: 未查询（点下面按钮查）')
                    l_bal.setToolTip('')
            except Exception:
                l_bal.setText('余额: —')
            # v6.62：当前按高峰还是空闲计价（用北京时间，与用户时区/本机时钟无关）
            try:
                import server_clock as _sc
                _bj = _sc.beijing_now()
                _peak = self.api_stats.is_peak_now(_bj)
                _txt = '时段: %s（北京 %s）' % ('高峰' if _peak else '空闲',
                                              _bj.strftime('%m-%d %H:%M'))
                _skew = _sc.skew_text()
                if _skew:
                    _txt += ' · ' + _skew
                lbl_slot.setText(_txt)
                lbl_slot.setToolTip('官方峰谷定价：高峰=北京时间周一至周五 9:00–12:00、14:00–18:00（不含法定节假日）；'
                                    '其余（含周末与节假日）为空闲，空闲价是高峰的一半')
            except Exception:
                lbl_slot.setText('时段: —')
            # v6.62：未配置价格的调用单独提示（不编数字，用户能一眼看出钱没算上）
            try:
                _unk = (st.today.get('unknown', 0) or 0)
                if _unk:
                    lbl_unk.setText('⚠ %d 次调用未配价格，未计入费用' % _unk)
                    lbl_unk.setToolTip('有模型没配价格（如第三方模型），这部分费用未计入统计 —— '
                                       '可在「设置 → 模型管理」填价格')
                else:
                    lbl_unk.setText('')
                    lbl_unk.setToolTip('')
            except Exception:
                lbl_unk.setText('')
            # v6.62 fix：最后统一按像素宽收口 —— 任何一行（尤其「来源」多 app）
            # 都不允许把窗口顶宽（之前内容 620px 塞 320px 窗口 → 挤压/发沏）
            try:
                _budget = max(80, int(WIN_W) - 26)
                for _l in (l_last, l_cache, l_today, l_total, l_app, l_bal, lbl_slot, lbl_unk):
                    _t = _l.text()
                    _fm = QFontMetrics(_l.font())
                    if _fm.horizontalAdvance(_t) > _budget:
                        _l.setText(_fm.elidedText(_t, Qt.ElideRight, _budget))
            except Exception:
                pass
            _fit_window()   # v6.70：内容变了就重新贴合窗口（余额/来源到达时不再挤压）

        timer = QTimer(win)  # 父对象 win，防止被 GC 导致悬浮窗不刷新
        timer.timeout.connect(refresh)
        timer.start(1000)

        # v6.62 fix：窗口任意位置都能拖（原先只有 panel 能拖，抓到按钮/边缘就「拖不动」）；
        # 拖动期间暂停 1 秒刷新，避免刷新与移动互相干扰；松手后记住位置
        _drag = {'on': False, 'x': 0, 'y': 0}

        def _drag_handler(obj, ev):
            t = ev.type()
            if t == QEvent.MouseButtonPress and ev.button() == Qt.LeftButton:
                if isinstance(obj, QPushButton):
                    return False                       # 按钮保留点击语义
                _drag['on'] = True
                _drag['x'] = int(ev.globalPosition().x() - win.x())
                _drag['y'] = int(ev.globalPosition().y() - win.y())
                timer.stop()
                return False
            if t == QEvent.MouseMove and _drag['on']:
                win.move(int(ev.globalPosition().x() - _drag['x']),
                         int(ev.globalPosition().y() - _drag['y']))
                return True
            if t == QEvent.MouseButtonRelease and _drag['on']:
                _drag['on'] = False
                timer.start(1000)
                try:
                    self._save_cfg_value('stats_win_pos', [win.x(), win.y()])
                except Exception:
                    pass
                return True
            return False

        class _DragFilter(QObject):
            def eventFilter(self, obj, ev):
                try:
                    return bool(_drag_handler(obj, ev))
                except Exception:
                    return False

        _df = _DragFilter(win)
        for _w in [win, panel] + panel.findChildren(QWidget):
            _w.installEventFilter(_df)

        win.setContextMenuPolicy(Qt.CustomContextMenu)
        def _menu(pos):
            m = QMenu(win)
            a = m.addAction('关闭统计')
            a.triggered.connect(lambda: self._toggle_api_stats_window())
            m.exec(win.mapToGlobal(pos))
        win.customContextMenuRequested.connect(_menu)

        def _fit_window():
            """v6.70：按内容自适应窗口宽高（含布局最小尺寸），任何时刻（含余额加载后）都不挤压。

            旧实现的问题：`win.setFixedHeight(panel.sizeHint().height())` 取的是**刷新前**的
            估值，且第二次 refresh() 之后没有重算布局 → 字体正常（文字有真实宽高）时
            “最胖内容”装不下 → 真机出现挤压 / 拖不动（使用者反馈）。
            另外旧实现只在开窗时算一次，余额 / 来源行后来变胖就不会再贴合。
            """
            nonlocal WIN_W
            try:
                v.activate()
                _need_w = max(panel.sizeHint().width(), v.minimumSize().width())
                WIN_W = min(460, max(320, _need_w))
                panel.setFixedWidth(WIN_W)
                win.setFixedWidth(WIN_W)
                v.activate()
                _need_h = max(panel.sizeHint().height(), v.minimumSize().height())
                win.setFixedHeight(max(120, _need_h + 2))
            except Exception as e:
                log.debug('统计窗自适应尺寸失败：%s', e)

        panel.setFixedWidth(WIN_W)
        refresh()
        panel.adjustSize()
        _fit_window()
        win.setToolTip('按住窗口任意位置拖动 · 右键菜单可关闭')
        try:
            with open(CONFIG_PATH, encoding='utf-8') as _f:
                _p = (json.load(_f) or {}).get('stats_win_pos')
        except Exception:
            _p = None
        if isinstance(_p, (list, tuple)) and len(_p) == 2:
            win.move(int(_p[0]), int(_p[1]))
        else:
            win.move(40, 40)
        win.show()
        self._api_stats_win = win

        if _modal is not None:
            def _release_from_modal():
                """设置面板关闭 → 统计窗脱离父关系继续独立存活（v3.1d/e）

                不这样做的话，parent=dlg 的窗口会随 dlg 一起销毁/隐藏，
                用户会以为「关掉设置，统计窗自己没了」。
                setParent(None) 在 Qt 里会隐藏窗口，故随后复位位置 + show()。

                v3.1e（评审-108 §6.1）两点加固：
                1. 先记 isVisible —— 本来不可见的窗口别 show（否则意外弹出）
                2. 顺序必须 move 在 show 之前（反了会先闪一下旧位置）

                ONLY finished, NOT destroyed（v3.1f，评审-109 §4.2 报的注释反实现）
                   destroyed 在 C++ 析构**过程中**发出，此时回调 Qt 属未定义行为；
                   实测接上后跑全量 -> rc=0xC0000005（ACCESS_VIOLATION）。
                   且逻辑上也晚了：parent 析构时子窗口已被一起销毁，setParent 无对象可救。
                   若某平台真不走 finished，代价是统计窗随设置一起消失（用户重开一次即可），
                   比崩溃好。见 tests/test_stats_window_modal.py::
                   test_release_only_on_finished_not_destroyed
                """
                try:
                    if self._api_stats_win is not win:
                        return
                    _was_visible = win.isVisible()
                    _pos = win.pos()
                    win.setParent(None)
                    win.move(_pos)
                    if _was_visible:
                        win.show()
                except Exception as _exc:
                    _silent_log('_toggle_api_stats_window:release', _exc)
            try:
                _modal.finished.connect(_release_from_modal)
            except Exception as _exc:
                # 非 QDialog（没有 finished 信号）→ 只能接受"随模态窗一起消失"
                _silent_log('_toggle_api_stats_window:connect_finished', _exc)

    def _new_bubble(self, who, ts, is_user=False, text=''):
        """创建消息气泡（头部名字+时间+操作按钮 + 空内容区），追加到消息流（v6.19 微信式左右布局）
        is_user=True 时名字靠右（用户消息），False 时靠左（桌宠/AI 消息）"""
        bubble = QFrame()
        v = QVBoxLayout(bubble)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(4)
        head = QHBoxLayout()
        head.setSpacing(6)
        name = QLabel(who)
        name_color = self.theme.get('name_user') if is_user else self.theme.get('name_ai')
        name.setStyleSheet(f'color:{name_color};font-size:11px;font-weight:bold;background:transparent;')
        self._register_theme_widget(name, 'name', is_user)  # v6.58 切主题时名字色同步
        tl = QLabel(ts)
        tl.setStyleSheet(f'color:{self._tk("ui_text_muted")};font-size:10px;background:transparent;')
        if is_user:
            head.addStretch(1)
            head.addWidget(name)
            head.addWidget(tl)
        else:
            head.addWidget(name)
            head.addWidget(tl)
            head.addStretch(1)
        # 操作按钮：复制文字 / 复制图片到剪贴板 / 另存为图片（hover 消息才显示；不污染对话历史）
        self._attach_bubble_actions(bubble, text)
        v.addLayout(head)
        content = QVBoxLayout()
        content.setSpacing(4)
        v.addLayout(content)
        self.chat_history_layout.insertWidget(self.chat_history_layout.count() - 1, bubble)
        return bubble, content

    def _bubble_text_label(self, html_text, is_user=False):
        """消息文本标签：富文本（<b>/<i>/<br> 等），自动换行，可选中复制；
        用户/AI 不同背景色+对齐（v6.19 对比度增强 + v6.23 主题变量）
        （实现已搬至 pet_bubble.bubble_text_label；v6.58 登记为受主题控件，切主题时刷新）"""
        lbl = pb.bubble_text_label(html_text, self.theme, is_user=is_user)
        self._register_theme_widget(lbl, 'text', is_user)
        return lbl
    def _copy_message_text(self, text):
        """复制单条消息文本到剪贴板（用气泡提示，不污染对话历史）"""
        try:
            if pl.clipboard_set(str(text)):
                self.say_plain('✅ 已复制该消息', immediate=True)
            else:
                self.say_plain('复制失败', immediate=True)
        except Exception:
            self.say_plain('复制失败', immediate=True)

    # 气泡出图倍率（2026-10-31）。Owner 实测「相当之糊」：原来用 bubble.grab()，
    #   得到的是**逻辑像素**（一条 360x98 的气泡，14px 文字），放大看或贴进文档必糊。
    #   3x 出 1080x294，实测笔画锐利。
    #   ⚠ 只能走 render(QPaintDevice)：实测「painter.scale + render(painter)」会让内容
    #     只画进左上角（非背景占比 3.3% vs 1x 基线 55.7%），「grab 后平滑放大」等于糊图。
    BUBBLE_IMAGE_SCALE = 3

    def _render_bubble_pixmap(self, bubble, scale=None):
        """把消息气泡渲染成 QPixmap（合成深色背景，与聊天面板风格一致）

        2026-10-27：从 `_save_bubble_image` 抽出来，「复制到剪贴板」与「另存为图片」共用
        —— 原先这段合成逻辑只活在保存函数里，加个复制功能就得把它复制一遍。
        2026-10-31：改为高倍渲染（默认 3x）。原实现 `bubble.grab()` 只出逻辑像素，
                    文字小、放大即糊。（见 BUBBLE_IMAGE_SCALE 的注释）
        返回 None 表示截图失败（调用方各自提示，不在这里静默）。
        """
        s = int(scale or self.BUBBLE_IMAGE_SCALE or 1)
        s = max(1, min(6, s))
        try:
            bubble.ensurePolished()
        except Exception as _exc:
            _silent_log('_render_bubble_pixmap:polish', _exc)
        w = max(1, bubble.width())
        h = max(1, bubble.height())
        bg = QPixmap(w * s, h * s)
        if bg.isNull():
            return None
        bg.setDevicePixelRatio(float(s))
        bg.fill(QColor(20, 20, 30))
        try:
            bubble.render(bg)          # 关键：渲染到「已设 dpr 的 QPaintDevice」
        except Exception as _exc:
            _silent_log('_render_bubble_pixmap:render', _exc)
            return None
        if bg.isNull():
            return None
        return bg

    def _copy_bubble_image(self, bubble):
        """把这一条消息渲染成图片放进剪贴板（Owner 2026-10-27 要求）

        Owner 原话：「我之前其实想的是把它整成一个粘贴板，也就是说我点了之后
        它是存在我的粘贴板里面的，当然它也可以存成图片，不过名字应该叫做另存为图片」。
        """
        try:
            bg = self._render_bubble_pixmap(bubble)
            if bg is None:
                self.say_plain('截图失败', immediate=True)
                return False
            img = bg.toImage()
            img.setDevicePixelRatio(bg.devicePixelRatio())   # 保留 dpr，粘贴后不被放大成糊
            QApplication.clipboard().setImage(img)
            self.say_plain('✅ 图片已复制到剪贴板（%dx%d，可直接粘贴）'
                           % (img.width(), img.height()), immediate=True)
            return True
        except Exception as _exc:
            _silent_log('_copy_bubble_image', _exc)
            self.say_plain('复制图片失败（看日志）', immediate=True)
            return False

    def _save_bubble_image(self, bubble):
        """把消息气泡渲染成 PNG **另存为**文件

        2026-10-27：文案由「存为图片」改为「另存为图片」—— 与「复制到剪贴板」区分开，
        否则两个动作都叫"存"，用户分不清哪个是进剪贴板。
        """
        from PySide6.QtWidgets import QFileDialog
        try:
            default = os.path.join(os.path.expanduser('~'), 'Desktop', '桌宠消息.png')
            path, _ = QFileDialog.getSaveFileName(self, '另存为图片', default, 'PNG 图片 (*.png)')
            if not path:
                return
            bg = self._render_bubble_pixmap(bubble)
            if bg is None:
                self.say_plain('截图失败', immediate=True)
                return
            if bg.save(path):
                self.say_plain(f'✅ 已保存：{os.path.basename(path)}', immediate=True)
            else:
                self.say_plain('保存失败', immediate=True)
        except Exception as e:
            self.say_plain(f'保存失败：{e}', immediate=True)

    def _make_bubble_action_btns(self, bubble, text):
        """气泡 hover 按钮：复制文字 / 复制图片到剪贴板 / 另存为图片（2026-10-27）

        为什么抽出来：这两个按钮原先在 `_new_bubble`（历史回放）与 `_attach_bubble_actions`
        （正常渲染）里**各写一遍**，内容几乎一样 —— 加第三个按钮就得改两处，
        漏一处就是"历史消息没有新按钮"。现在只留一份。
        """
        v = bubble.layout()
        if v is None or v.count() == 0:
            return []
        head = v.itemAt(0).layout()
        if head is None:
            return []
        style = (f'color:{self._tk("ui_text_dim")};font-size:11px;'
                 f'background:transparent;padding:0 2px;')
        cp = QLabel('⧉')
        cp.setStyleSheet(style)
        cp.setCursor(Qt.PointingHandCursor)
        cp.setToolTip('复制该消息文字（含图）')
        cp.mousePressEvent = lambda e, t=text: self._copy_rich_text(t)
        ci = QLabel('🖼')
        ci.setStyleSheet(style)
        ci.setCursor(Qt.PointingHandCursor)
        ci.setToolTip('复制成图片到剪贴板（可直接粘贴）')
        ci.mousePressEvent = lambda e, b=bubble: self._copy_bubble_image(b)
        sv = QLabel('💾')
        sv.setStyleSheet(style)
        sv.setCursor(Qt.PointingHandCursor)
        sv.setToolTip('另存为图片…')
        sv.mousePressEvent = lambda e, b=bubble: self._save_bubble_image(b)
        btns = [cp, ci, sv]
        for b in btns:
            b.hide()
            head.addWidget(b)
        bubble._action_btns = btns
        bubble._msg_text = text
        bubble.enterEvent = lambda e, bb=bubble: [x.show() for x in getattr(bb, '_action_btns', [])]
        bubble.leaveEvent = lambda e, bb=bubble: [x.hide() for x in getattr(bb, '_action_btns', [])]
        return btns

    def _check_code_blocks(self, text):
        """自动检查回复中 Python 代码块语法（拆至 code_checker.check_python_blocks）
        （实现已搬至 pet_bubble.check_code_blocks）"""
        return pb.check_code_blocks(text)
    def _maybe_append_code_warning(self):
        """回复渲染完成后，若有语法错误的代码块，追加黄色提示（不阻止显示，仅提醒）"""
        warns = getattr(self, '_code_check_warning', None)
        if not warns:
            return
        parts = '；'.join(f'第{n}个: {m}' for n, m in warns[:3])
        if len(warns) > 3:
            parts += f'…（共{len(warns)}处）'
        warn = QLabel(f'⚠️ 自动检查：上述回复有 {len(warns)} 处 Python 代码块语法错误（{parts}），建议让我重新生成。')
        warn.setWordWrap(True)
        warn.setStyleSheet(f'color:{self._tk("ui_warn")}; font-size:11px; background:transparent; padding:2px 0;')
        self._chat_type_content.addWidget(warn)
        self._chat_scroll_bottom()

    def _render_md_into(self, content_layout, text):
        """把 markdown 文本分块渲染进内容区：代码/表格成卡片，连续文本合为一个段落（v6.17）
        （实现已搬至 pet_bubble.render_md_into；v6.58 把新建控件登记为受主题控件）"""
        made = pb.render_md_into(content_layout, text, self.theme)
        for w in made:
            if isinstance(w, QLabel):
                self._register_theme_widget(w, 'text', False)
            else:
                self._register_theme_widget(w, 'factory', False)   # 卡片：走 apply_theme()
        return made
    @staticmethod
    def _split_rich_blocks(text, with_span=False):
        """把 markdown 拆成渲染块（拆至 chat_render.split_rich_blocks）
        （实现已搬至 pet_bubble.split_blocks）

        with_span=True → [(kind, content, start, end), ...]，start/end 是原文区间
        （v3.6：流式增量渲染要知道「已画到原文哪个位置」）
        """
        return pb.split_blocks(text, with_span=with_span)
    def _render_one_block(self, content_layout, kind, content):
        """渲染单个块到内容区（文本/代码卡片/表格卡片）
        （实现已搬至 pet_bubble.render_one_block）"""
        return pb.render_one_block(content_layout, kind, content, self.theme)
    @staticmethod
    def _md_table_from_text(text):
        """把纯文本表格块转 HTML（供 _TableCard 使用）
        （实现已搬至 pet_bubble.md_table_from_text）"""
        return pb.md_table_from_text(text)
    def _chat_scroll_bottom(self, force=True):
        """消息流滚动到底部

        force=True（默认）：不管用户当前在哪都滚到底。
            用于「新消息落地」「用户主动点击」这类**用户期待跳到最新**的场景，
            保持全部既有调用点的行为不变。
        force=False：只在用户**本来就贴着底部**时才滚。
            用于「在途刷新」——状态秒表每秒一帧、流式输出每个 chunk、打字机每 tick。
            2026-10-27 修：原先这些地方无条件滚，导致用户往上翻看历史时
            每秒被拉回最底部一次（Owner 实测报障）。

        ⚠ 为什么用 `_chat_follow` 状态而不是每次现算 `maximum - value`：
            内容增长时 `maximum()` 会变大，用户明明停在底部也会被算成「不在底部」，
            原本该跟随的场景就失效了。必须记「用户有没有主动离开底部」。
        """
        sb = self.chat_history_scroll.verticalScrollBar()
        if not force and not getattr(self, '_chat_follow', True):
            return
        self._chat_auto_scroll = True
        try:
            sb.setValue(sb.maximum())
        finally:
            self._chat_auto_scroll = False
        self._chat_follow = True

    def _on_chat_scrolled(self, value):
        """滚动条变化 → 维护「用户是否还贴着底部」

        程序自己滚的那次（`_chat_auto_scroll`）不算用户意图，直接跳过，
        否则每次自动滚动都会被当成「用户回到/离开底部」而互相覆盖。
        """
        if getattr(self, '_chat_auto_scroll', False):
            return
        try:
            sb = self.chat_history_scroll.verticalScrollBar()
            self._chat_follow = (sb.maximum() - int(value)) <= self.CHAT_FOLLOW_SLACK
            # 用户自己滚回底部 → 提示条没意义了，清掉
            if self._chat_follow and int(getattr(self, '_pending_new_msgs', 0) or 0) > 0:
                self._clear_new_msg_hint()
        except Exception as _exc:
            _silent_log('_on_chat_scrolled', _exc)

    def _on_chat_range_changed(self, _min, _max):
        """滚动范围变化（内容变高/变矮）→ 用户仍贴底就跟到新底部

        为什么需要它（2026-10-27，修「新消息落地距底 50px」）：
          `_chat_scroll_bottom` 里 `setValue(sb.maximum())` 执行那一刻，
          新气泡刚 `insertWidget`、**布局尚未完成** ⇒ `maximum()` 还是旧值，
          新气泡的高度没算进去。等布局完成后 maximum 变大，value 就落后了 50px。

          ⚠ 我曾以为「布局没完成所以设了旧值」，实验证明不完整：那一刻 value 与 max
            都还没含新气泡（距底 0）；现象是**布局完成之后**才出现的（max +50、value 没跟）。
          ⚠ 猜时机再设一次不可靠：`QTimer.singleShot(0)` 实测仍落在布局之前（距底仍是 50）。
          ⇒ 改由 Qt 通知：maximum 真正变了就跟着走。实测距底 50 → 0。
        """
        if getattr(self, '_chat_auto_scroll', False):
            return
        if not getattr(self, '_chat_follow', True):
            return
        sb = self.chat_history_scroll.verticalScrollBar()
        self._chat_auto_scroll = True
        try:
            sb.setValue(int(_max))
        finally:
            self._chat_auto_scroll = False

    def _note_new_message(self):
        """新消息落地后的滚动策略（2026-10-27）

        用户贴着底部 → 正常跟到底（原行为不变）
        用户正在翻历史 → **不打扰**，只把「↓ N 条新消息」提示条亮出来
        """
        if getattr(self, '_chat_follow', True):
            self._chat_scroll_bottom()
            self._clear_new_msg_hint()
            return
        self._pending_new_msgs = int(getattr(self, '_pending_new_msgs', 0) or 0) + 1
        self._show_new_msg_hint()

    def _show_new_msg_hint(self):
        """刷新提示条文案并显示（条数 >1 才报数字，避免「↓ 1 条」这种啰嗦）"""
        try:
            n = int(getattr(self, '_pending_new_msgs', 0) or 0)
            if n <= 0:
                self.chat_new_btn.hide()
                return
            self.chat_new_btn.setText('↓ %d 条新消息' % n if n > 1 else '↓ 有新消息')
            self.chat_new_btn.show()
        except Exception as _exc:
            _silent_log('_show_new_msg_hint', _exc)

    def _clear_new_msg_hint(self):
        """清零并隐藏提示条"""
        self._pending_new_msgs = 0
        btn = getattr(self, 'chat_new_btn', None)
        if btn is not None:
            btn.hide()

    def _jump_to_latest(self):
        """点「↓ N 条新消息」→ 跳到底部并清除提示"""
        self._clear_new_msg_hint()
        self._chat_scroll_bottom()

    def _clear_chat_history(self):
        """清空消息流（保留底部弹簧）"""
        while self.chat_history_layout.count() > 1:
            item = self.chat_history_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        self._status_widget = None
        self._clear_new_msg_hint()   # 2026-10-27：历史清空了，未读提示也归零

    def _update_more_button(self):
        """有更早历史时显示'显示更多'按钮"""
        if hasattr(self, 'chat_more_btn'):
            self.chat_more_btn.setVisible(self._display_offset > 0)

    def _load_more_history(self):
        """加载更早的显示历史（每次 50 条，插入到面板顶部）"""
        if self._display_offset <= 0:
            self._update_more_button()
            return
        start = max(0, self._display_offset - 50)
        chunk = self.display_msgs[start:self._display_offset]
        self._display_offset = start
        sb = self.chat_history_scroll.verticalScrollBar()
        prev = sb.value()
        new_bubbles = []
        for m in chunk:
            ts = m.get('ts', '')
            who = m.get('who', '桌宠')
            bubble, content = self._new_bubble_at_top(who, ts, is_user=(who == '我'), text=str(m.get('text', '')))
            self._render_md_into(content, str(m.get('text', '')))
            new_bubbles.append(bubble)
        self._update_more_button()
        # 保持滚动位置（顶部插入后原内容下移，滚动条值加上新插入高度）
        added = sum(b.sizeHint().height() for b in new_bubbles) + 8 * len(new_bubbles)
        sb.setValue(prev + added)

    def _new_bubble_at_top(self, who, ts, is_user=False, text=''):
        """在消息流顶部插入气泡（历史加载用，v6.19 与 _new_bubble 同构：左右布局+操作按钮）"""
        bubble = QFrame()
        v = QVBoxLayout(bubble)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(4)
        head = QHBoxLayout()
        head.setSpacing(6)
        name = QLabel(who)
        name_color = self.theme.get('name_user') if is_user else self.theme.get('name_ai')
        name.setStyleSheet(f'color:{name_color};font-size:11px;font-weight:bold;background:transparent;')
        self._register_theme_widget(name, 'name', is_user)  # v6.58 切主题时名字色同步
        tl = QLabel(ts)
        tl.setStyleSheet(f'color:{self._tk("ui_text_muted")};font-size:10px;background:transparent;')
        if is_user:
            head.addStretch(1)
            head.addWidget(name)
            head.addWidget(tl)
        else:
            head.addWidget(name)
            head.addWidget(tl)
            head.addStretch(1)
        v.addLayout(head)
        content = QVBoxLayout()
        content.setSpacing(4)
        v.addLayout(content)
        # 2026-10-27：与正常渲染同源（helper），历史消息也有三个按钮且文案一致
        if text:
            self._make_bubble_action_btns(bubble, text)
        self.chat_history_layout.insertWidget(0, bubble)
        return bubble, content

    def _append_chat(self, who, text):
        """追加一条聊天记录（纯文本路径：系统提示/用户消息，不解析 markdown；多行自动换行）
        v6.25.1 非主线程调用自动转发主线程——修复 AI 后台线程直接操作 Qt 控件导致的崩溃（Qt6Gui.dll 访问违规）"""
        text = self._strip_emotion_tags(str(text))[0]  # v6.40 出口统一剥 emotion 标签
        if threading.current_thread() is not threading.main_thread():
            self._run_on_ui(lambda w=who, t=text: self._append_chat(w, t))  # v6.58
            return
        import datetime as _dt
        ts = _dt.datetime.now().strftime('%m-%d %H:%M')
        self.display_msgs.append({'who': who, 'text': str(text), 'ts': ts})
        if len(self.display_msgs) > 300:
            self.display_msgs = self.display_msgs[-300:]
        safe = str(text).replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;').replace('\n', '<br>')
        bubble, content = self._new_bubble(who, ts, is_user=(who == '我'), text=str(text))
        content.addWidget(self._bubble_text_label(safe, is_user=(who == '我')))
        # 2026-10-27：贴底才跟到底；用户在翻历史时改为「↓ N 条新消息」提示，不打断
        self._note_new_message()

    def _append_chat_md(self, who, text):
        """追加一条聊天记录（AI 回复用，markdown 分块渲染：代码/表格成卡片）
        v6.25.1 非主线程调用自动转发主线程（防 Qt 跨线程崩溃）"""
        if threading.current_thread() is not threading.main_thread():
            self._run_on_ui(lambda w=who, t=text: self._append_chat_md(w, t))  # v6.58
            return
        import datetime as _dt
        ts = _dt.datetime.now().strftime('%m-%d %H:%M')
        self.display_msgs.append({'who': who, 'text': str(text), 'ts': ts})
        if len(self.display_msgs) > 300:
            self.display_msgs = self.display_msgs[-300:]
        bubble, content = self._new_bubble(who, ts, is_user=False, text=str(text))
        self._render_md_into(content, str(text))
        # 2026-10-27：同 _append_chat —— 不打断正在翻历史的用户
        self._note_new_message()

    def _attach_bubble_actions(self, bubble, text):
        """给消息气泡补复制/存图按钮（hover 显示）。v6.40：流式气泡创建时 text 为空，流式结束后补上"""
        if not text or getattr(bubble, '_action_btns', None):
            return
        v = bubble.layout()
        if v is None or v.count() == 0:
            return
        head = v.itemAt(0).layout()
        if head is None:
            return
        # 2026-10-27：三个按钮统一由 helper 建（复制文字 / 复制图片 / 另存为图片）
        self._make_bubble_action_btns(bubble, text)
        # v6.76：气泡右键菜单（**新增**，hover 那两个按钮保留不动 —— 使用者明确要求保留）
        for _w in [bubble] + bubble.findChildren(QWidget):
            try:
                _w.setContextMenuPolicy(Qt.CustomContextMenu)
                _w.customContextMenuRequested.connect(
                    lambda pos, b=bubble, t=text: self._bubble_context_menu(b, t))
            except Exception as _exc:
                _silent_log('_attach_bubble_actions:menu', _exc)

    def _bubble_context_menu(self, bubble, text):
        """气泡右键菜单：朗读选中 / 复制 / 只复制文字 / 复制图片到剪贴板 / 另存为图片

        设计取舍：**不替代 hover 按钮**，只是多一个入口（使用者要求保留原交互）。
        """
        try:
            text = str(text or '')
            sel = ''
            try:
                for lb in bubble.findChildren(QLabel):
                    if lb.hasSelectedText():
                        sel = lb.selectedText()
                        break
                if not sel:
                    for te in bubble.findChildren(QTextEdit):
                        c = te.textCursor()
                        if c and c.hasSelection():
                            sel = c.selectedText()
                            break
            except Exception:
                sel = sel or ''
            m = QMenu(self)
            if sel.strip():
                m.addAction('🔊 朗读选中', lambda: self._speak_text_now(sel))
                m.addAction('📋 复制选中', lambda: self._copy_rich_text(sel))
                m.addSeparator()
            m.addAction('📋 复制（含图）', lambda: self._copy_rich_text(text))
            m.addAction('📋 只复制文字', lambda: self._copy_message_text(text))
            # 2026-10-27（Owner 要求）：图片先进剪贴板；落文件叫「另存为图片」
            m.addAction('🖼 复制图片到剪贴板', lambda: self._copy_bubble_image(bubble))
            m.addAction('💾 另存为图片…', lambda: self._save_bubble_image(bubble))
            m.addAction('🔊 朗读这条（按当前策略）', lambda: self._speak_text_now(text))
            m.exec(QCursor.pos())
        except Exception as _exc:
            _silent_log('_bubble_context_menu', _exc)

    def _speak_text_now(self, text):
        """朗读指定文本（用户主动 → force=True，忽略开关与夜间静音）"""
        try:
            v = getattr(self, 'voice', None)
            if v is None:
                return False
            if v.speak(str(text or ''), force=True):
                self._notify('🔊 正在朗读')
                return True
            self._notify('没能出声（看日志里的原因）')
        except Exception as _exc:
            _silent_log('_speak_text_now', _exc)
        return False

    def _copy_rich_text(self, text):
        """复制为**富剪贴板**（v6.76）：text/plain + text/html，其中本地图片内联成 data URI

        为什么：原先的复制只写纯文本 → 粘到 Word/飞书/微信**图片会丢**（使用者反馈）。
        取舍：单条消息图片总量限 `MAX_IMG_BYTES`；超限就把那张图降级为原链接并提示一句，
        **绝不静默丢图**；远程图片保留链接（不联网下载、不膖胀）。
        """
        import base64
        import re as _re
        from PySide6.QtCore import QMimeData
        MAX_IMG_BYTES = 8 * 1024 * 1024
        text = str(text or '')
        try:
            blocks = self._split_rich_blocks(text)
            parts, img_bytes, degraded = [], 0, 0
            for kind, content in blocks:
                if kind == 'code':
                    esc = (content.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;'))
                    parts.append('<pre style="font-family:Consolas,monospace;white-space:pre-wrap">%s</pre>'
                                 % esc)
                elif kind == 'table':
                    parts.append(self._md_table_from_text(content))
                else:
                    parts.append(self._md_to_html(content))
            html_body = ''.join(parts)

            def _inline(m):
                nonlocal img_bytes, degraded
                src = m.group(1)
                if src.startswith(('data:', 'http://', 'https://')):
                    return m.group(0)                      # 远程/已内联：不动
                p = src if os.path.isabs(src) else os.path.join(BASE_DIR, src)
                if not os.path.isfile(p):
                    return m.group(0)
                try:
                    with open(p, 'rb') as _fh:      # ⭐ S3：with 关句柄（长驻 GUI 里漏句柄是真隐患 ✗）
                        raw = _fh.read()
                except Exception:
                    return m.group(0)
                if img_bytes + len(raw) > MAX_IMG_BYTES:
                    degraded += 1
                    return m.group(0)                      # 超限：保留原路径（降级不丢）
                img_bytes += len(raw)
                ext = os.path.splitext(p)[1].lower().lstrip('.')
                mime = {'jpg': 'jpeg', 'jpeg': 'jpeg', 'png': 'png', 'gif': 'gif',
                        'webp': 'webp', 'bmp': 'bmp'}.get(ext, 'png')
                b64 = base64.b64encode(raw).decode('ascii')
                return m.group(0).replace(src, 'data:image/%s;base64,%s' % (mime, b64))

            html_body = _re.sub(r'src="([^"]+)"', _inline, html_body)
            mime = QMimeData()
            mime.setText(text)
            mime.setHtml('<div style="font-size:13px;line-height:1.7">%s</div>' % html_body)
            QApplication.clipboard().setMimeData(mime)
            if degraded:
                self.say_plain('⚠️ 已复制（有 %d 张图超过 %d MB 上限，保留为原链接）'
                               % (degraded, MAX_IMG_BYTES // 1048576), immediate=True)
            else:
                self.say_plain('✅ 已复制（含图 %d KB）' % (img_bytes // 1024)
                               if img_bytes else '✅ 已复制', immediate=True)
            return True
        except Exception as _exc:
            _silent_log('_copy_rich_text', _exc)
            try:
                return self._copy_message_text(text)   # 兑底：至少把文字复制过去
            except Exception:
                return False

    @staticmethod
    def _md_to_html(text):
        """轻量 Markdown → HTML（拆至 chat_render.md_to_html）
        （实现已搬至 pet_bubble.to_html）"""
        return pb.to_html(text)
    @staticmethod
    def _md_table(m):
        """Markdown 表格块 → HTML table（拆至 chat_render.md_table）
        （实现已搬至 pet_bubble.to_table_html）"""
        return pb.to_table_html(m)
    def _remove_status_line(self):
        """删除状态行 widget（⏳/思考中）"""
        try:
            if getattr(self, '_ai_status_timer', None) is not None:
                self._ai_status_timer.stop()     # v6.79 L1：状态行没了，秒表必须停（否则空转）
        except Exception:
            pass
        if self._status_widget is not None:
            try:
                self.chat_history_layout.removeWidget(self._status_widget)
                self._status_widget.deleteLater()
            except Exception:
                pass
            self._status_widget = None
            return True
        return False

    AI_STATUS_TICK_MS = 1000      # v6.79 L1：在途状态每秒刷一帧（秒表）
    # 2026-10-27：判定「用户还贴着底部」的容差（px）。
    #   小于这个距离就算在底部 —— 自动跟随；超过就算用户主动翻上去了，不再打扰。
    CHAT_FOLLOW_SLACK = 24

    def _update_ai_status(self, text):
        """更新 AI 处理状态（v6.79 L1：**在途状态带秒表**）

        原先每次状态变更都“删旧建新”11px 灰字 ✗ → ① 看不清 ② 重试文案一闪即过 ✗
        ③ **看不出“已经等了多久”** ✗ —— 使用者遇到上游中断时无法区分“在正常等”与“已经死了”。
        现在：状态行**原地刷新**，文本附上已等秒数（每秒更新）✓
        """
        if self._status_widget is None:      # 新一轮状态（任务开始）→ 重置秒表
            self._ai_status_t0 = time.time()
        self._ai_status_text = str(text or '')
        self._render_ai_status(create=True)
        if getattr(self, '_ai_status_timer', None) is None:
            self._ai_status_timer = QTimer(self)
            self._ai_status_timer.setInterval(self.AI_STATUS_TICK_MS)
            self._ai_status_timer.timeout.connect(lambda: self._render_ai_status())
        self._ai_status_timer.start()

    def _render_ai_status(self, create=False):
        """渲染在途状态行：`⏳ 正在思考… · 已等 12s`（v6.79 L1）"""
        txt = getattr(self, '_ai_status_text', '') or ''
        try:
            waited = int(max(0.0, time.time() - float(getattr(self, '_ai_status_t0', 0) or 0)))
        except Exception:
            waited = 0
        label = '⏳ %s · 已等 %ds' % (txt, waited)
        if self._status_widget is None:
            if not create:
                return
            self._status_widget = QLabel(label)
            self._status_widget.setWordWrap(True)
            self._status_widget.setStyleSheet(
                f'color:{self._tk("ui_text_dim")}; font-size:11px; background:transparent; padding:2px 0;')
            self.chat_history_layout.insertWidget(self.chat_history_layout.count() - 1,
                                                  self._status_widget)
        else:
            try:
                self._status_widget.setText(label)
            except Exception:
                return
        # 2026-10-27 修：原先这里**无条件**滚到底，而本函数由 AI_STATUS_TICK_MS(1000ms)
        #   定时器每秒触发一次刷「已等 Ns」⇒ 用户往上翻看历史时，每秒被拉回最底部。
        #   改成按跟随态：用户贴着底部才跟随，翻上去了就不打扰。
        self._chat_scroll_bottom(force=False)

    def _panel_qss(self):
        """按当前主题变量生成聊天面板样式（v6.23 主题系统）"""
        t = self.theme
        return f"""
            QFrame {{ background-color: {t['panel_bg']}; border-radius: 12px; }}
            QTextBrowser {{ background: transparent; color: {t['text']}; border: none; font-size: 12px; padding: 6px; }}
            QTextEdit {{ background: {t['input_bg']}; color: {t.get('input_text') or DEFAULT_THEME['input_text']}; border: none; border-radius: 8px; padding: 6px 10px; font-size: 12px; }}
            QTextEdit:focus {{ background: {t['input_focus']}; }}
            QTextEdit viewport {{ background: transparent; }}
            QScrollArea {{ background: transparent; border: none; }}
            QScrollBar:vertical {{ background: {t['scroll_bg']}; width: 8px; border-radius: 4px; margin: 0; }}
            QScrollBar::handle:vertical {{ background: {t['scroll_handle']}; border-radius: 4px; min-height: 20px; }}
            QScrollBar::handle:vertical:hover {{ background: {t['scroll_handle_hover']}; }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
        """

    def _set_theme_data(self, tname):
        """只更新主题数据（不碰 GUI）——可在后台线程调用，与 apply_theme_named 共用"""
        self.current_theme = tname
        self.theme = dict(DEFAULT_THEME)
        if tname != 'default':
            self.theme.update(self.plugin_mgr.theme_vars(tname))

    def apply_theme_named(self, tname):
        """切换主题（右键菜单「形象 → 主题」入口；AI 工具 set_theme 共用数据逻辑）。

        v6.51：此前只有 AI 工具能切主题，右键菜单与设置窗口都没入口——装了主题插件的
        用户自己反而用不上。这里补上入口，并让气泡一起跟随主题。
        """
        try:
            available = ['default'] + [str(x) for x in self.plugin_mgr.theme_names()]
        except Exception:
            available = ['default']
        if tname not in available:
            return False
        self._set_theme_data(tname)
        self._apply_theme()
        self._save_cfg_value('theme', tname)
        self.say_plain(('已切换主题：%s' % tname) if tname != 'default' else '已切回默认主题')
        return True

    def _apply_bubble_theme(self):
        """说话气泡跟随主题（v6.51）：颜色取自主题，缺键时回退原来的浅色外观
        （实现已搬至 pet_bubble.apply_say_bubble_theme）"""
        try:
            pb.apply_say_bubble_theme(self.bubble, self.theme, self._bubble_mode)  # v6.60 批3：关心模式跟随
        except Exception as e:
            log.debug('气泡主题应用失败：%s', e)
    def _apply_theme(self):
        """把当前主题应用到面板、说话气泡与已有消息

        v6.25.1 必须主线程调用（修复 AI 后台线程跨线程 setStyleSheet 崩溃）；
        v6.58 追加 _retheme_messages()：切主题时把已有消息气泡一起刷新。"""
        try:
            self.chat_panel.setStyleSheet(self._panel_qss())
        except Exception as e:
            log.warning('主题样式应用失败：%s', e)
        self._apply_bubble_theme()
        self._style_status_bar()   # v6.60 批 2：状态条同步换色
        self._retheme_messages()   # v6.58：历史消息气泡同步换色
        self._publish_theme()  # v6.58：发布给所有订阅模块（小游戏等）

    def _publish_theme(self):
        """把当前生效主题发布给所有订阅模块（小游戏 / 卡片 / 关系面板 …；v6.58 A2-2）

        实现：pet_theme.set_active() 更新全局生效主题并通知订阅者 —— 各 UI 模块
        只需在导入时 pet_theme.subscribe(自己的重刷函数)，不再各自维护一份主题拷贝。"""
        try:
            pet_theme.set_active(self.theme)
        except Exception as e:
            log.debug('主题发布失败：%s', e)

    # ---------- v6.58 主题生效链路（修"AI 装了主题却不生效"） ----------
    def _run_on_ui(self, fn):
        """把 GUI 操作安全投递到主线程执行。

        背景：此前用 `QTimer.singleShot(0, fn)` 从工作线程"回主线程"，但 QTimer 需要目标
        线程有事件循环——AI 工具是在工作线程（Thread）里跑的，那里没有事件循环，定时器
        **永不触发**。表现：AI 装了主题插件、config 也写了，界面却毫无变化。
        这里改用跨线程信号（项目既有做法，见 ai_reply_signal / confirm_signal）。
        """
        if threading.current_thread() is threading.main_thread():
            try:
                fn()
            except Exception as e:
                log.warning('主线程执行失败：%s', e)
            return
        self.ui_call_signal.emit(fn)

    def _tk(self, key):
        """取当前主题色（v6.58 宿主侧唯一入口；缺键回退 pet_theme 默认值）"""
        return self.theme.get(key) or DEFAULT_THEME.get(key) or '#ff00ff'  # theme-exempt（缺键兜底色）

    def _set_themed_qss(self, w, factory):
        """给控件挂"按主题生成样式"的工厂：切主题时由 _retheme_messages() 统一重刷（v6.58）"""
        try:
            w._theme_qss = factory
            w.setStyleSheet(factory())
        except Exception as e:
            log.debug('主题化控件失败：%s', e)
        self._register_theme_widget(w, 'factory', False)
        return w

    def _restore_saved_theme(self):
        """启动时恢复 config 里保存的主题（v6.58：此前 theme 只写不读，重启即被重置为 default）"""
        tname = str(getattr(self, '_saved_theme', 'default') or 'default')
        if tname == 'default':
            return
        try:
            available = ['default'] + [str(x) for x in self.plugin_mgr.theme_names()]
            if tname not in available:
                log.warning('启动恢复主题跳过：「%s」不在可用列表 %s', tname, available)
                return
            self._set_theme_data(tname)
            self._apply_theme()
            log.info('已恢复上次主题：%s', tname)
        except Exception as e:
            log.warning('启动恢复主题失败：%s', e)

    def _register_theme_widget(self, w, kind, is_user):
        """登记一个受主题着色影响的控件（kind='name'|"text'），切主题时统一刷新（v6.58）"""
        try:
            self._theme_widgets.append((w, kind, is_user))
        except Exception:
            pass

    def _retheme_messages(self):
        """切主题时刷新已有消息气泡（名字色 + 文本底色）；已销毁控件自动剔除（v6.58）"""
        alive = []
        for w, kind, is_user in list(getattr(self, '_theme_widgets', [])):
            try:
                if kind == 'name':
                    c = self.theme.get('name_user') if is_user else self.theme.get('name_ai')
                    w.setStyleSheet(f'color:{c};font-size:11px;font-weight:bold;background:transparent;')
                elif kind == 'factory':
                    if hasattr(w, 'apply_theme'):
                        w.apply_theme()          # 卡片等自带 apply_theme 的控件
                    else:
                        fn = getattr(w, '_theme_qss', None)
                        if callable(fn):
                            w.setStyleSheet(fn())
                else:
                    pb.apply_message_label_theme(w, self.theme, is_user)
                alive.append((w, kind, is_user))
            except RuntimeError:
                continue          # Qt 对象已销毁
            except Exception:
                continue
        self._theme_widgets = alive

    def _sync_window_to_panel(self):
        """窗口尺寸跟随面板（保持立绘+空隙差值 320），并钳制在屏幕工作区内——
        修复：面板被拖大后重新显示，窗口 440x560 装不下导致下半部分（输入框）被截断（v6.19c）"""
        try:
            scr = self.screen() or QApplication.primaryScreen()
            avail = scr.availableGeometry()
            pw = max(300, self.chat_panel.width())
            ph = max(120, self.chat_panel.height())
            win_w = pw + 20    # 水平：面板居中 + 左右边距各 10
            win_h = ph + 320   # 垂直：立绘 260 + 底部空隙 60（初始窗口 560 - 面板 240）
            # 屏幕放不下时：压缩面板高度（优先保证窗口不超屏、不截断）
            max_ph = avail.height() - 320
            if max_ph >= 120 and ph > max_ph:
                ph = int(max_ph)
                self.chat_panel.setFixedHeight(ph)
                win_h = ph + 320
            win_w = min(win_w, avail.width())
            win_h = min(win_h, avail.height())
            self.setFixedSize(win_w, win_h)
            nx = max(avail.left(), min(self.x(), avail.right() - win_w))
            ny = max(avail.top(), min(self.y(), avail.bottom() - win_h))
            self.move(nx, ny)
        except Exception:
            pass

    def toggle_chat_panel(self):
        """显示/隐藏聊天面板（v6.19c 显示时窗口跟随面板尺寸，不再截断）"""
        if self.chat_panel.isVisible():
            self.chat_panel.hide()
            self.setFixedSize(440, 340)
        else:
            self.chat_panel.show()
            self._sync_window_to_panel()

    def _chat_panel_press(self, event):
        """聊天面板按下：下两角（同时改宽高）+ 左/右/下边拖拽（v6.19c 恢复下方两角，上边禁用）"""
        x = event.position().x()
        y = event.position().y()
        w = self.chat_panel.width()
        h = self.chat_panel.height()
        edge = 14
        self._chat_drag_start_x = event.globalPosition().x()
        self._chat_drag_start_y = event.globalPosition().y()
        self._chat_drag_start_w = w
        self._chat_drag_start_h = h
        self._chat_drag_side = None
        left, right = x < edge, x > w - edge
        bottom = y > h - edge
        if left and bottom:
            self._chat_drag_mode = 'corner_bl'   # 左下角：向左+向下延伸
        elif right and bottom:
            self._chat_drag_mode = 'corner_br'   # 右下角：向右+向下延伸
        elif left:
            self._chat_drag_mode = 'h'
            self._chat_drag_side = 'left'        # 拖左边 → 左边界向左延伸
        elif right:
            self._chat_drag_mode = 'h'
            self._chat_drag_side = 'right'       # 拖右边 → 右边界向右延伸
        elif bottom:
            self._chat_drag_mode = 'v_bottom'    # 拖下边 → 下边界向下延伸
        else:
            self._chat_drag_mode = None
        event.accept()

    def _chat_panel_move(self, event):
        """面板鼠标移动：拖左→左延伸（窗口左移），拖右→右延伸，拖下→下延伸；悬停边缘显示光标（v6.19b）"""
        mode = self._chat_drag_mode
        if mode:
            dx = event.globalPosition().x() - self._chat_drag_start_x
            dy = event.globalPosition().y() - self._chat_drag_start_y
            old_w = self.chat_panel.width()
            old_h = self.chat_panel.height()
            # 屏幕工作区上限（防止拖大后面板超出屏幕）
            try:
                scr = self.screen() or QApplication.primaryScreen()
                avail = scr.availableGeometry()
                max_win_w = max(300, avail.width() - 24)
                max_win_h = max(240, avail.height() - 24)
                max_panel_w = max(300, max_win_w - (self.width() - old_w))
                max_panel_h = max(120, max_win_h - (self.height() - old_h))
            except Exception:
                max_panel_w, max_panel_h = 700, 900
            new_w = old_w
            new_h = old_h
            move_x = 0  # 窗口 x 位移（左延伸时左移）
            if mode == 'h':
                if self._chat_drag_side == 'left':
                    # 拖左边：向左拖（dx<0）→ 变宽，窗口左移（左边界向左延伸，右边界不动）
                    new_w = int(max(300, min(self._chat_drag_start_w - dx, 700, max_panel_w)))
                    move_x = -(new_w - old_w)
                else:
                    # 拖右边：向右拖（dx>0）→ 变宽，窗口位置不动（右边界向右延伸）
                    new_w = int(max(300, min(self._chat_drag_start_w + dx, 700, max_panel_w)))
            elif mode == 'v_bottom':
                # 拖下边：下拉（dy>0）→ 变高，窗口位置不动（下边界向下延伸）
                new_h = int(max(120, min(self._chat_drag_start_h + dy, 900, max_panel_h)))
            elif mode == 'corner_bl':
                # 左下角：向左+向下同时延伸（v6.19c 恢复下两角双维拖拽）
                new_w = int(max(300, min(self._chat_drag_start_w - dx, 700, max_panel_w)))
                move_x = -(new_w - old_w)
                new_h = int(max(120, min(self._chat_drag_start_h + dy, 900, max_panel_h)))
            elif mode == 'corner_br':
                # 右下角：向右+向下同时延伸
                new_w = int(max(300, min(self._chat_drag_start_w + dx, 700, max_panel_w)))
                new_h = int(max(120, min(self._chat_drag_start_h + dy, 900, max_panel_h)))
            # 基于窗口位置的底部限制：窗口底部不超屏幕底（防止输入框被屏幕/窗口截断）
            if mode in ('v_bottom', 'corner_bl', 'corner_br'):
                try:
                    avail_bottom = (self.screen() or QApplication.primaryScreen()).availableGeometry().bottom()
                    max_h_by_pos = max(120, avail_bottom - (self.y() + self.height() - old_h))
                    new_h = min(new_h, max_h_by_pos)
                except Exception:
                    pass
            delta_w = new_w - old_w
            delta_h = new_h - old_h
            if delta_w or delta_h:
                self.chat_panel.setFixedSize(new_w, new_h)
                self.setFixedSize(self.width() + delta_w, self.height() + delta_h)
                # 屏幕边界保护：窗口完整落在工作区内（左缘/底缘）
                try:
                    avail = (self.screen() or QApplication.primaryScreen()).availableGeometry()
                    nx = self.x() + move_x
                    nx = max(avail.left(), min(nx, avail.right() - self.width()))
                    ny = max(avail.top(), min(self.y(), avail.bottom() - self.height()))
                    if nx != self.x() or ny != self.y():
                        self.move(nx, ny)
                except Exception:
                    pass
        else:
            # 悬停光标提示（边缘可拖拽）——鼠标在子控件上（文本/卡片/输入框）时不干预光标，
            # 否则会把文本的选择光标盖成边缘拖拽图标（v6.17 修复）
            child = self.chat_panel.childAt(event.position().toPoint())
            if child is not None and child is not self.chat_panel:
                self.chat_panel.setCursor(Qt.ArrowCursor)
                event.accept()
                return
            x = event.position().x()
            y = event.position().y()
            w = self.chat_panel.width()
            h = self.chat_panel.height()
            edge = 14
            left, right = x < edge, x > w - edge
            bottom = y > h - edge
            if left and bottom:
                cur = Qt.SizeBDiagCursor   # 左下角（\ 方向）
            elif right and bottom:
                cur = Qt.SizeFDiagCursor   # 右下角（/ 方向）
            elif left or right:
                cur = Qt.SizeHorCursor
            elif bottom:
                cur = Qt.SizeVerCursor
            else:
                cur = Qt.ArrowCursor
            self.chat_panel.setCursor(cur)
        event.accept()

    def _chat_panel_release(self, event):
        self._chat_drag_mode = None
        event.accept()

    def _auto_resize_input(self):
        """输入框高度自适应：内容多自动增高（单行 34px ~ 上限 120px），超上限内部滚动

        ⚠ 必须**幂等地把 min/max 一起钉死**（2026-10-26 修，Owner 实测的贴边塌陷）：
          原先只在 `height() != new_h` 时才 setFixedHeight。
          一旦别处调用过 `setMinimumHeight(34)`（例如贴边拖出时恢复面板），
          min 就被解开到 34、max 仍是旧值 —— 此时若当前高度恰好等于 new_h，
          这里会**跳过重设** ⇒ 约束停在「min 小、max 大」的非锁定态
          ⇒ 紧接着 `_sync_window_to_panel()` 让父布局重算，输入框被压回 min=34
          ⇒ 表现就是「明明还有五行字，框却塌成一行；再敲一个字又自己变回来」。
        """
        try:
            doc = self.chat_input.document()
            content_h = int(doc.size().height()) + 10  # 内容高度 + 上下 padding
            new_h = max(34, min(content_h, 120))
            ci = self.chat_input
            if (ci.height(), ci.minimumHeight(), ci.maximumHeight()) != (new_h, new_h, new_h):
                ci.setFixedHeight(new_h)      # setFixedHeight 同时钉住 min 与 max
        except Exception:
            pass

    def eventFilter(self, obj, event):
        """输入框事件：Enter 发送（Shift+Enter 换行）；Ctrl+V 粘贴截图自动 OCR
        立绘区事件：拖放 → 喂食（2026-10-31）
        """
        from PySide6.QtCore import QEvent
        # 立绘区拖放（喂食）。放在最前面：pet_label 的 drop 不该走输入框那套。
        if obj is getattr(self, 'pet_label', None):
            try:
                if event.type() == QEvent.Type.DragEnter:
                    self._pet_area_drag_enter(event)
                    return True
                if event.type() == QEvent.Type.Drop:
                    self._pet_area_drop(event)
                    return True
            except Exception as _exc:
                _silent_log('eventFilter:pet_area', _exc)
        if obj is self.chat_input and event.type() == QEvent.Type.KeyPress:
            # 截图粘贴：剪贴板有图片 → OCR 流程；无图 → 正常文本粘贴
            if event.key() == Qt.Key_V and (event.modifiers() & Qt.KeyboardModifier.ControlModifier):
                if self._handle_pasted_image():
                    return True
            if event.key() in (Qt.Key_Return, Qt.Key_Enter):
                if not (event.modifiers() & Qt.KeyboardModifier.ShiftModifier):
                    # 2026-11-01（照 AutoClaw）：Ctrl+Enter = 本次临时改用另一种
                    # 「运行中追加消息」模式（排队 ⇄ 引导），只影响这一次发送。
                    self._followup_alt = bool(
                        event.modifiers() & Qt.KeyboardModifier.ControlModifier)
                    try:
                        self._on_chat_input()
                    finally:
                        # 兜底清掉：_on_chat_input 走到「不忙」路径时不会消费它
                        self._followup_alt = False
                    return True
        return super().eventFilter(obj, event)

    def _handle_pasted_image(self):
        """检测剪贴板内容：①文件（粘贴文件→附件卡片）②图片（暂存待发送）；都没有放行文本"""
        # ① 剪贴板是文件 → 统一暂存（附件卡片）
        try:
            md = QApplication.clipboard().mimeData()
            if md and md.hasUrls():
                urls = [u for u in md.urls() if u.isLocalFile()]
                if urls:
                    for u in urls:
                        self._add_attachment(u.toLocalFile())
                    return True
        except Exception:
            pass
        # ② 剪贴板是图片 → 统一暂存（附件卡片）
        try:
            img = QApplication.clipboard().image()
            if img.isNull():
                return False
        except Exception:
            return False
        # v6.51：文件名带毫秒时间戳——原先固定名 _pasted_ocr.png，连粘两张图时
        # 两个附件卡片会指向同一文件，先粘的那张内容被覆盖（OCR/送模型全错）
        path = os.path.join(BASE_DIR, '_pasted_ocr_%d.png' % int(time.time() * 1000))
        try:
            img.save(path, 'PNG')
        except Exception:
            return False
        self._add_attachment(path)
        return True

    def _insert_dropped_paths(self, urls):
        """拖放文件 → 路径插入输入框（用户可继续输入需求）"""
        from PySide6.QtCore import QUrl
        paths = []
        for u in urls:
            try:
                p = u.toLocalFile() if isinstance(u, QUrl) else str(u)
            except Exception:
                p = str(u)
            if p:
                paths.append(p)
        if not paths:
            return
        cur = self.chat_input.toPlainText()
        sep = ' ' if cur and not cur.endswith(' ') else ''
        self.chat_input.setPlainText(cur + sep + ' '.join(paths))

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()
        else:
            super().dragEnterEvent(e)

    def dropEvent(self, e):
        if e.mimeData().hasUrls():
            self._insert_dropped_paths(e.mimeData().urls())
            e.accept()
        else:
            super().dropEvent(e)





    def _add_attachment(self, path):
        """加入待发附件（统一暂存，显示卡片）"""
        if not path or not os.path.isfile(path):
            return
        ext = os.path.splitext(path)[1].lower()
        TEXT_EXTS = ('.txt', '.md', '.log', '.json', '.csv', '.py', '.ps1', '.bat', '.ini', '.cfg',
                     '.yml', '.yaml', '.xml', '.svg', '.html', '.htm', '.css', '.js', '.ts', '.java',
                     '.c', '.cpp', '.h', '.go', '.rs', '.sh', '.sql', '.toml', '.properties')
        if ext in ('.png', '.jpg', '.jpeg', '.bmp', '.webp', '.gif'):
            kind, icon = 'image', '🖼'
        elif ext in TEXT_EXTS:
            kind, icon = 'text', '📄'
        elif ext in ('.docx', '.doc'):
            kind, icon = 'docx', '📘'
        elif ext == '.pdf':
            kind, icon = 'pdf', '📕'
        elif ext in ('.xlsx', '.xls'):
            kind, icon = 'xlsx', '📗'
        elif ext in ('.pptx', '.ppt'):
            kind, icon = 'pptx', '📙'
        else:
            kind, icon = 'other', '📎'
        try:
            size = os.path.getsize(path)
            size_txt = f'{size / 1024:.0f}KB' if size < 1024 * 1024 else f'{size / 1024 / 1024:.1f}MB'
        except Exception:
            size_txt = '?'
        att = {'path': path, 'kind': kind, 'icon': icon, 'name': os.path.basename(path), 'size': size_txt}
        if att not in self._pending_attachments:
            self._pending_attachments.append(att)
        self._refresh_attach_bar()

    def _remove_attachment(self, att):
        if att in self._pending_attachments:
            self._pending_attachments.remove(att)
        self._refresh_attach_bar()

    def _refresh_attach_bar(self):
        """重建附件卡片栏"""
        lay = self.attach_bar_layout
        while lay.count() > 1:  # 保留末尾 stretch
            item = lay.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        for att in self._pending_attachments:
            lay.insertWidget(lay.count() - 1, self._make_attach_card(att))
        self.attach_bar.setVisible(bool(self._pending_attachments))

    def _make_attach_card(self, att):
        """附件卡片：图标 + 文件名 + 大小 + ✕"""
        card = QFrame(self.attach_bar)
        self._set_themed_qss(card, lambda: 'QFrame{background:%s;border:1px solid %s;border-radius:6px;}'
                             % (self._tk('ui_card_bg'), self._tk('ui_card_border')))
        hl = QHBoxLayout(card)
        hl.setContentsMargins(8, 3, 6, 3)
        hl.setSpacing(5)
        icon = QLabel(att['icon'], card)
        icon.setStyleSheet('background:transparent;border:none;font-size:13px;')
        hl.addWidget(icon)
        nm = QLabel(att['name'], card)
        nm.setStyleSheet(f'background:transparent;border:none;color:{self._tk("ui_card_text")};font-size:11px;')
        nm.setMaximumWidth(130)
        nm.setToolTip(att['path'])
        hl.addWidget(nm)
        sz = QLabel(att['size'], card)
        sz.setStyleSheet(f'background:transparent;border:none;color:{self._tk("ui_card_text_dim")};font-size:10px;')
        hl.addWidget(sz)
        xb = QPushButton('✕', card)
        xb.setFixedSize(16, 16)
        self._set_themed_qss(xb, lambda: (
            'QPushButton{background:transparent;border:none;color:%s;font-size:10px;}' % self._tk('ui_card_btn')
            + 'QPushButton:hover{color:%s;}' % self._tk('ui_card_btn_hover')))
        xb.clicked.connect(lambda: self._remove_attachment(att))
        hl.addWidget(xb)
        return card

    def _pick_attach_files(self):
        """📎 附加文件：打开文件选择器，多选后逐个处理"""
        from PySide6.QtWidgets import QFileDialog
        files, _ = QFileDialog.getOpenFileNames(
            self, self._t('attach_tip') if hasattr(self, '_t') else '附加文件',
            '', '所有文件 (*.*)')
        for f in files[:5]:
            self._add_attachment(f)
        if len(files) > 5:
            self._notify('一次最多处理 5 个文件，已忽略其余')

    def _handle_dropped_files(self, urls):
        """处理拖入的文件列表"""
        from PySide6.QtCore import QUrl
        paths = []
        for u in urls:
            try:
                p = u.toLocalFile() if isinstance(u, QUrl) else str(u)
            except Exception:
                p = str(u)
            if p and os.path.isfile(p):
                paths.append(p)
        if paths:
            for p in paths[:5]:
                self._attach_file(p)
            if len(paths) > 5:
                self._notify('一次最多处理 5 个文件，已忽略其余')

    def _attach_file(self, path):
        """按类型处理拖入文件：图片→OCR，文本→读内容发AI，其他→路径"""
        ext = os.path.splitext(path)[1].lower()
        is_en = getattr(self, 'language', 'zh') == 'en'
        base = os.path.basename(path)
        try:
            size = os.path.getsize(path)
        except Exception:
            size = 0
        size_txt = f'{size / 1024:.0f}KB' if size < 1024 * 1024 else f'{size / 1024 / 1024:.1f}MB'
        if ext in ('.png', '.jpg', '.jpeg', '.bmp', '.webp'):
            self._append_chat('我', f'🖼 [{base}]（{size_txt}·图片）')
            if self._vision_ready():
                # v6.62：图片直接交给模型看（不再先 OCR 成文字，图表/版面信息不丢）
                self.ask_ai(('（用户放入一张图片，已直接附在消息里，请直接看图回答）' if not is_en
                             else '(User dropped an image; it is attached. Please look at it.)'),
                            images=[path])
                return
            dst = os.path.join(BASE_DIR, '_dropped_img.png')
            try:
                from PIL import Image
                Image.open(path).convert('RGB').save(dst, 'PNG')
                self._notify('🔍 正在识别图片文字…' if not is_en else '🔍 Recognizing text…')
                import threading
                threading.Thread(target=lambda: self.ocr_signal.emit(self._ocr_pick(dst)), daemon=True).start()
            except Exception as e:
                self._notify(f'图片处理失败：{e}' if not is_en else f'Image error: {e}')
        elif ext in ('.txt', '.md', '.log', '.json', '.csv', '.py', '.ps1', '.bat', '.ini', '.cfg', '.yml', '.yaml'):
            try:
                with open(path, encoding='utf-8', errors='ignore') as f:
                    content = f.read(2500)
                self._append_chat('我', f'📄 [{base}]（{size_txt}·文本 {len(content)} 字）')
                self.ask_ai(f'（用户放入文件：{base}，内容如下，请分析/回答）\n{content}')
            except Exception as e:
                self._notify(f'文件读取失败：{e}' if not is_en else f'Read error: {e}')
        else:
            self._append_chat('我', f'📎 [{base}]（{size_txt}·{ext[1:] or "未知"}）')
            self.ask_ai(f'（用户放入文件：{path}。若需要读取内容请提示用户配合，或根据文件名/路径回应）')

    def _on_ocr_result(self, text):
        """OCR 完成：识别内容显示为消息并发送给 AI"""
        # v6.51：粘贴图文件名带时间戳了，这里用通配清理（旧固定名也一并清掉）
        import glob as _glob
        for p in (_glob.glob(os.path.join(BASE_DIR, '_pasted_ocr*.png')) +
                  _glob.glob(os.path.join(BASE_DIR, '_dropped_img*.png'))):
            if os.path.exists(p):
                try:
                    os.remove(p)
                except Exception:
                    pass
        is_en = getattr(self, 'language', 'zh') == 'en'
        if not text.strip():
            self._notify('😕 没识别到文字（可能是纯图片或截图太糊）' if not is_en else '😕 No text recognized')
            return
        self._chat_type_finish()
        self._append_chat('我', f'📷 截图识别（{len(text)} 字）→ 已发送分析')
        self.ask_ai((f'（用户发来一张截图，OCR 识别内容如下，请根据内容回答或处理）\n{text}'
                    if not is_en else f'(User sent a screenshot. OCR result below; answer or act on it.)\n{text}'))

    # ================= 读屏截图（2026-11-01，Owner 需求二）=================
    #: Owner 原话：「加一个选项定时截图或者加快捷键截图……可以实时互动还可以反馈」
    #:          「我说的那个截图然后反馈是指的反馈到那个气泡上面」
    #: ⇒ 结果默认走**气泡**（screenshot_feedback='bubble'），不进聊天区。
    #: ⇒ 定时截图**默认关**（截图是敏感能力）；定时只在画面变化时才问模型（省 token）。

    _SHOT_MODS = {'ctrl': 'MOD_CONTROL', 'alt': 'MOD_ALT',
                  'shift': 'MOD_SHIFT', 'win': 'MOD_WIN'}

    @staticmethod
    def _parse_hotkey(spec):
        """'ctrl+alt+d' → (mods, vk)；解析不出来返回 (None, None)

        只支持「修饰键 + 单个字母/数字/F1-F12」—— 这是能可靠映射到
        Win32 RegisterHotKey 的子集。⚠ 不假装支持任意组合：解析不了就明确返回 None，
        由调用方保留原热键并提示，而不是静默注册一个错键。
        """
        s = str(spec or '').strip().lower().replace(' ', '')
        if not s:
            return (None, None)
        parts = [p for p in s.split('+') if p]
        if len(parts) < 2:
            return (None, None)
        key = parts[-1]
        mods = 0
        for p in parts[:-1]:
            name = PetWidget._SHOT_MODS.get(p)
            if not name:
                return (None, None)
            mods |= getattr(pl, name, 0)
        if len(key) == 1 and ('a' <= key <= 'z' or '0' <= key <= '9'):
            vk = ord(key.upper())
        elif key.startswith('f') and key[1:].isdigit() and 1 <= int(key[1:]) <= 12:
            vk = 0x70 + int(key[1:]) - 1          # VK_F1 = 0x70
        else:
            return (None, None)
        return (mods, vk)

    def _apply_screenshot_hotkey(self, notify=False):
        """按当前配置（重新）注册全局截图热键。返回是否成功。

        ⚠ 注册失败必须能看出来：`register_hotkey` 会因为「键被别的程序占了」返回 False，
          这时如果静默当成成功，用户会以为能用、实际按了没反应（假绿的一种）。
        """
        mods, vk = self._parse_hotkey(getattr(self, 'screenshot_hotkey', 'ctrl+alt+d'))
        if mods is None:
            if notify:
                self._notify('截图快捷键写法不认识：%r（例：ctrl+alt+d）'
                             % getattr(self, 'screenshot_hotkey', ''))
            return False
        ok = False
        try:
            pl.unregister_hotkey(2)
        except Exception as _exc:
            _silent_log('_apply_screenshot_hotkey:unreg', _exc)
        try:
            ok = bool(pl.register_hotkey(2, mods, vk))
        except Exception as _exc:
            _silent_log('_apply_screenshot_hotkey:reg', _exc)
            ok = False
        if notify:
            if ok:
                self._notify('截图快捷键已改为 %s' % self.screenshot_hotkey)
            else:
                self._notify('截图快捷键 %s 注册失败（可能被别的程序占用）'
                             % self.screenshot_hotkey)
        return ok

    def _capture_screenshot(self, region=None):
        """截图落盘，返回路径；失败返回 None

        region='pet' 只截桌宠周围一块（更实用、也少暴露屏幕其它内容）。
        """
        try:
            from PIL import ImageGrab
        except Exception as _exc:
            _silent_log('_capture_screenshot:import', _exc)
            return None
        reg = (region or getattr(self, 'screenshot_region', 'full') or 'full').lower()
        try:
            if reg == 'pet':
                g = self.frameGeometry()
                pad = 40
                box = (max(0, g.x() - pad), max(0, g.y() - pad),
                       g.x() + g.width() + pad, g.y() + g.height() + pad)
                img = ImageGrab.grab(bbox=box)
            else:
                img = ImageGrab.grab()
            return self._save_screenshot(img)
        except Exception as _exc:
            _silent_log('_capture_screenshot:grab', _exc)
            return None

    def _save_screenshot(self, img):
        """把已抓到的图落盘，返回路径（2026-11-01 抽出）

        抽出来的理由：定时截图原先**抓两次屏**（一次算指纹、一次落盘）。
        大屏下每次白抓一整屏，既费内存也费时间。现在共用同一张。
        """
        try:
            stamp = datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
            path = os.path.join(BASE_DIR, '_screenshot_%s.png' % stamp)
            img.save(path, 'PNG')
            return path
        except Exception as _exc:
            _silent_log('_save_screenshot', _exc)
            return None

    @staticmethod
    def _screenshot_signature(img, size=16):
        """画面粗指纹（16x16 灰度）—— 用来判断「跟上一张比有没有变」

        ⚠ 不要用「存 PNG 比文件大小」那种法子：壁纸轻微变化大小可能一样，
          内容却变了，会漏报。这里比的是像素级缩略。
        """
        try:
            g = img.convert('L').resize((size, size))
            return tuple(g.getdata())
        except Exception as exc:
            # 取不到指纹就返回 None（调用方会当成「变了」而继续截图）——
            # 但必须留痕：指纹失效会让「省 token」这条路静默失效。
            _silent_log('_screenshot_signature', exc)
            return None

    def _ask_screenshot(self, path, trigger='hotkey'):
        """把截图丢给模型看一眼，结果走气泡（线程执行，不卡 UI）"""
        if getattr(self, '_shot_busy', False):
            return False
        self._shot_busy = True
        is_en = getattr(self, 'language', 'zh') == 'en'

        def worker():
            text = ''
            try:
                if self._vision_ready():
                    import base64
                    with open(path, 'rb') as f:
                        b64 = base64.b64encode(f.read()).decode()
                    prompt = ('用一句中文说说这张截图里最值得注意的内容，不超过 40 字，'
                              '不要客套。' if not is_en else
                              'In one short English sentence (max 20 words), say what is '
                              'worth noticing in this screenshot.')
                    data = jsonlib.dumps({
                        'model': self._current_model(),
                        'messages': [{'role': 'user', 'content': [
                            {'type': 'text', 'text': prompt},
                            {'type': 'image_url',
                             'image_url': {'url': 'data:image/png;base64,' + b64}},
                        ]}],
                        'max_tokens': 120,
                        'thinking': {'type': 'disabled'},
                    }).encode()
                    resp = chat_completions(self._current_api_key(), data,
                                            is_en=is_en,
                                            endpoint=self._request_endpoint())
                    text = (resp['choices'][0]['message'].get('content') or '').strip()
                else:
                    ocr = self._ocr_pick(path)
                    ocr = (ocr or '').strip()
                    text = (('屏幕上是：' + ocr[:60]) if ocr else '这张截图里没识别到文字')
            except Exception as exc:
                _silent_log('_ask_screenshot', exc)
                text = ('截图看不了：%s' % str(exc)[:60])
            finally:
                self._shot_busy = False
                try:
                    self._run_on_ui(lambda t=text: self._on_shot_feedback(t, trigger))
                except Exception as _exc:
                    _silent_log('_ask_screenshot:ui', _exc)

        threading.Thread(target=worker, daemon=True).start()
        return True

    def _on_shot_feedback(self, text, trigger='hotkey'):
        """截图结果落地：默认**气泡**（Owner 明确要求），长内容才补一条聊天记录"""
        text = (text or '').strip() or '（没看清这张截图）'
        if getattr(self, 'screenshot_feedback', 'bubble') == 'chat':
            # 老行为：进聊天区并让 AI 接着聊
            self._append_chat('桌宠', '📷 ' + text)
            return
        head = '📷 ' if trigger == 'hotkey' else '👀 '
        self.say_plain(head + text, immediate=True)
        # 长内容留痕（气泡塞不下），但**不进模型上下文**（avoid 污染对话）
        if len(text) > 60:
            try:
                self._append_chat('桌宠', '📷 截图摘要：' + text)
            except Exception as _exc:
                _silent_log('_on_shot_feedback:chat', _exc)

    def _on_screenshot_hotkey(self):
        """全局热键：截图 → 看一眼 → 气泡反馈（2026-11-01 重写）

        旧实现把图直接丢进聊天对话（`ask_ai(images=[...])`），会开一整轮 agent；
        Owner 要的是「实时互动 + 反馈到气泡」⇒ 改成一次性轻量问答，
        不占对话上下文、不触发工具循环。
        ⚠ 旧 docstring 写的是 Ctrl+Alt+S，实际注册的是 0x44 = Ctrl+Alt+D —— 已按实现改正。
        """
        is_en = getattr(self, 'language', 'zh') == 'en'
        self._notify('📸 截屏中…' if not is_en else '📸 Capturing…')
        path = self._capture_screenshot()
        if not path:
            self._notify('截图失败' if not is_en else 'Capture failed')
            return False
        return self._ask_screenshot(path, trigger='hotkey')

    # ---------- 定时截图 ----------
    def _start_screenshot_timer(self):
        """启动定时截图（幂等：重复调用不会叠加多个定时器）"""
        try:
            if self._shot_timer_obj is None:
                self._shot_timer_obj = QTimer(self)
                self._shot_timer_obj.timeout.connect(self._screenshot_tick)
            sec = max(30, int(getattr(self, 'screenshot_interval', 60) or 60))
            self._shot_timer_obj.start(sec * 1000)
            return True
        except Exception as _exc:
            _silent_log('_start_screenshot_timer', _exc)
            return False

    def _stop_screenshot_timer(self):
        try:
            if self._shot_timer_obj is not None:
                self._shot_timer_obj.stop()
            return True
        except Exception as _exc:
            _silent_log('_stop_screenshot_timer', _exc)
            return False

    def _screenshot_tick(self):
        """定时触发：先比画面变化，没变就不打扰（省 token、也不烦人）"""
        if not getattr(self, 'screenshot_timer', False):
            return False
        if getattr(self, '_shot_busy', False):
            return False
        # 别打扰：拖拽中 / 正在输入 / 面板刚被打开时不截
        try:
            if getattr(self, 'dragging', False):
                return False
            if self.chat_input is not None and self.chat_input.hasFocus():
                return False
        except Exception as _exc:
            _silent_log('_screenshot_tick:guard', _exc)
        # ⚠ 只抓一次屏：同一张图既算指纹又落盘（原先白抓两次）
        try:
            from PIL import ImageGrab
            img = ImageGrab.grab()
            sig = self._screenshot_signature(img)
            if sig is not None and sig == getattr(self, '_shot_last_sig', None):
                return False          # 画面没变 → 不问模型
            self._shot_last_sig = sig
        except Exception as _exc:
            _silent_log('_screenshot_tick:diff', _exc)
            img = None
        path = self._save_screenshot(img) if img is not None else self._capture_screenshot()
        if not path:
            return False
        return self._ask_screenshot(path, trigger='timer')

    # ---------- 设置入口（GUI 调用） ----------
    def _set_screenshot_timer(self, enabled):
        self.screenshot_timer = bool(enabled)
        self._save_cfg_value('screenshot_timer', self.screenshot_timer)
        if self.screenshot_timer:
            self._start_screenshot_timer()
            self._notify('定时截图已开启（每 %d 秒，画面有变化才反馈）'
                         % int(self.screenshot_interval))
        else:
            self._stop_screenshot_timer()
            self._notify('定时截图已关闭')
        return self.screenshot_timer

    def _set_screenshot_interval(self, seconds):
        try:
            sec = max(30, min(3600, int(seconds)))
        except Exception as exc:
            _silent_log('_set_screenshot_interval', exc)
            sec = 60
        self.screenshot_interval = sec
        self._save_cfg_value('screenshot_interval', sec)
        if getattr(self, 'screenshot_timer', False):
            self._start_screenshot_timer()      # 立即按新间隔重排
        self._notify('定时截图间隔：%d 秒' % sec)
        return sec

    def _set_screenshot_region(self, region):
        r = str(region or 'full').strip().lower()
        r = r if r in ('full', 'pet') else 'full'
        self.screenshot_region = r
        self._save_cfg_value('screenshot_region', r)
        self._notify('截图范围：%s' % ('只截桌宠周围' if r == 'pet' else '整屏'))
        return r

    def _set_screenshot_feedback(self, mode):
        m = str(mode or 'bubble').strip().lower()
        m = m if m in ('bubble', 'chat') else 'bubble'
        self.screenshot_feedback = m
        self._save_cfg_value('screenshot_feedback', m)
        self._notify('截图反馈方式：%s' % ('气泡' if m == 'bubble' else '聊天区'))
        return m

    def _set_screenshot_hotkey(self, spec):
        old = getattr(self, 'screenshot_hotkey', 'ctrl+alt+d')
        self.screenshot_hotkey = str(spec or '').strip().lower()
        if not self._apply_screenshot_hotkey(notify=True):
            self.screenshot_hotkey = old
            self._apply_screenshot_hotkey(notify=False)
            return old
        self._save_cfg_value('screenshot_hotkey', self.screenshot_hotkey)
        return self.screenshot_hotkey

    def _on_chat_input(self):
        """处理聊天输入：本地指令 / AI 对话（含暂存图片：OCR 后连同文字要求一起发）"""
        if self._pending_attachments:
            atts = list(self._pending_attachments)
            self._pending_attachments = []
            self._refresh_attach_bar()
            text = self.chat_input.toPlainText().strip()
            is_en = getattr(self, 'language', 'zh') == 'en'
            self.chat_input.clear()
            names = '、'.join(a['name'] for a in atts[:3])
            if len(atts) > 3:
                names += f' 等{len(atts)}个'
            self._append_chat('我', f'{atts[0]["icon"]} [{names}]' + (f'：{text}' if text else ''))
            import threading

            def atts_ask():
                try:
                    parts = []
                    images = [a for a in atts if a['kind'] == 'image']
                    for a in atts:
                        if a['kind'] == 'image':
                            continue
                        if a['kind'] == 'text':
                            try:
                                with open(a['path'], encoding='utf-8', errors='ignore') as fp:
                                    content = fp.read()
                                if len(content) > 8000:
                                    parts.append(f'【{a["name"]}】（共 {len(content)} 字符，仅读取前 8000 字符，如需完整内容请让用户分段提供）\n{content[:8000]}')
                                else:
                                    parts.append(f'【{a["name"]}】\n{content}')
                            except Exception:
                                parts.append(f'【{a["name"]}】（读取失败）')
                        elif a['kind'] == 'docx':
                            content = read_docx_text(a['path'])
                            if len(content) > 8000:
                                parts.append(f'【{a["name"]}】（共 {len(content)} 字符，仅读取前 8000 字符）\n{content[:8000]}')
                            else:
                                parts.append(f'【{a["name"]}】\n{content}')
                        elif a['kind'] == 'pdf':
                            content = read_pdf_text(a['path'])
                            if len(content) > 8000:
                                parts.append(f'【{a["name"]}】（共 {len(content)} 字符，仅读取前 8000 字符）\n{content[:8000]}')
                            else:
                                parts.append(f'【{a["name"]}】\n{content}')
                        elif a['kind'] == 'xlsx':
                            content = read_xlsx_text(a['path'])
                            if len(content) > 8000:
                                parts.append(f'【{a["name"]}】（共 {len(content)} 字符，仅读取前 8000 字符）\n{content[:8000]}')
                            else:
                                parts.append(f'【{a["name"]}】\n{content}')
                        elif a['kind'] == 'pptx':
                            content = read_pptx_text(a['path'])
                            if len(content) > 8000:
                                parts.append(f'【{a["name"]}】（共 {len(content)} 字符，仅读取前 8000 字符）\n{content[:8000]}')
                            else:
                                parts.append(f'【{a["name"]}】\n{content}')
                        else:
                            parts.append(f'【{a["name"]}】路径：{a["path"]}')
                    vision_imgs = []
                    if images:
                        if self._vision_ready():
                            # v6.62：图片直接附在消息里（不再 OCR）
                            vision_imgs = [a['path'] for a in images]
                        else:
                            for a in images:
                                try:
                                    ocr_text = self._ocr_pick(a['path'])
                                    parts.append(f'【图片 {a["name"]} OCR】\n{ocr_text}')
                                except Exception:
                                    parts.append(f'【图片 {a["name"]}】（OCR 失败）')
                    body = '\n\n'.join(parts) if parts else '（无内容）'
                    req = text or '请查看这些文件并简要说明内容'
                    head = f'（用户放入 {len(atts)} 个附件'
                    if vision_imgs:
                        head += f'，其中 {len(vision_imgs)} 张图片已直接附在本消息里（请直接看图，不要依赖文字描述）'
                    self.ask_ai(head + '，内容如下）' + (f'\n{body}' if parts else '')
                                  + f'\n\n用户要求：{req}', images=vision_imgs)
                except Exception:
                    pass
            threading.Thread(target=atts_ask, daemon=True).start()
            return
        raw = self.chat_input.toPlainText().strip()
        if not raw:
            self.chat_input.clear()
            return
        # 剥离用户消息的情绪标签并触发立绘
        text, u_emotion = self._strip_emotion_tag(raw)
        if not text:
            text = raw
        if u_emotion:
            self._apply_emotion(u_emotion)
        # 打字机进行中 → 先立即完成（避免两条消息交错）
        self._chat_type_finish()
        self.chat_input.clear()
        self._append_chat('我', text)
        low = text.lower()

        if low == '/stop':
            self._stop_ai()
            self._notify('⏹ 已停止当前任务并取消未完成任务')
            return
        if low == '/clear':
            self._clear_chat_memory()
            self._notify('聊天记录已清空')
            return
        if low == '/help':
            self._append_chat('桌宠', '指令：/clear 清空 · /time 时间 · /calc 算式 · /weather 天气 · /person 性格 · /run 程序 · /remind 秒 内容 · /pomo 番茄钟 · /lock 锁屏 · /sound 音效 · /todo 待办清单 · /回忆 关键词；直接聊天即可，Ctrl+V 可粘贴截图识别')
            return
        if low == '/todo':
            self._append_chat('桌宠', self._manage_todo('list'))
            return
        if low == '/time':
            import datetime
            self._append_chat('桌宠', datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S'))
            return
        if low.startswith('/calc '):
            # 复用 tools_executor.calculate_expr（AST 白名单，不再用 eval）
            self._append_chat('桌宠', calculate_expr(low[6:]))
            return
        if low == '/weather':
            self.ask_ai(f'帮我查一下{self.pet_city}现在的天气')
            return
        if low.startswith('/person'):
            parts = text.split()
            p = parts[1] if len(parts) > 1 else '温柔'
            self._set_personality(p)
            return
        if low.startswith('/run '):
            self._append_chat('桌宠', self._smart_open(low[5:].strip()))
            return
        if low == '/lock':
            try:
                pl.lock_screen()
            except Exception:
                self._notify('锁屏失败')
            return
        if low.startswith('/remind '):
            parts = text[8:].split(' ', 1)
            try:
                sec = int(parts[0].strip())
                msg = parts[1].strip() if len(parts) > 1 else '该做事啦'
                self._add_reminder(sec, msg)
            except Exception:
                self._notify('用法：/remind 60 喝水')
            return
        if low == '/pomo':
            self._add_reminder(25 * 60, '番茄钟结束，休息一下！')
            self._notify('🍅 25 分钟番茄钟已开始，到点提醒')
            return
        if low == '/sound':
            self._play_sound('msg')
            self._notify('🔔 测试音效')
            return
        if low.startswith('/回忆') or low.startswith('/recall'):
            # v6.63：搜共同经历（纯本地，不花 API）
            parts = text.split(' ', 1)
            q = parts[1].strip() if len(parts) > 1 else ''
            if not q:
                self._append_chat('桌宠', '用法：/回忆 关键词（例如 /回忆 扫雷）—— 会在「记住的事」和「共同经历」里搜')
                return
            self._append_chat('桌宠', self._recall_text(q))
            return
        # 其他走 AI
        self.ask_ai(text)

    def _save_cfg_value(self, key, value):
        """写 config.json 并热加载（改配置立即生效）"""
        try:
            cfg = {}
            if os.path.exists(CONFIG_PATH):
                with open(CONFIG_PATH, 'r', encoding='utf-8') as f:
                    cfg = json.load(f)
            cfg[key] = value
            self._atomic_write_json(CONFIG_PATH, cfg)
            self._load_ai_config()
            return True
        except Exception as e:
            self._notify(f'配置保存失败：{e}')
            return False

    def _set_reply_style(self, val, label):
        """设置回复风格（short/normal/detailed）"""
        if self._save_cfg_value('reply_style', val):
            self._notify(f'回复风格：{label}')

    def _log_ai_abort(self, stage):
        """v6.53：把“被停止 / 被新任务顶替”记进日志（原先静默 return，出问题无从下手）"""
        try:
            from pet_log import get_logger as _gl
            _gl('pet.ai').warning('AI 任务中断（%s）gen=%s cur=%s busy=%s',
                                  stage, getattr(self, '_ai_generation', None),
                                  getattr(self, '_cur_gen', None), getattr(self, '_ai_busy', None))
        except Exception:
            pass

    def set_ai_bubble(self, on):
        """AI 可调用气泡开关（v3.6，设置页调用）

        关掉时：say_bubble 工具会直接回「已在设置里关闭」，
        气泡回到原来「从台词库随机取一句」的行为。
        """
        self.ai_bubble = bool(on)
        try:
            self._save_cfg_value('ai_bubble', self.ai_bubble)
        except Exception as _exc:
            _silent_log('set_ai_bubble:save', _exc)
        self._notify('AI 气泡：%s' % ('已开启' if self.ai_bubble else '已关闭'),
                     ms=self.STATUS_MS)

    def set_foreground_aware(self, on):
        """v6.59：前台程序感知开关（默认关）。开启后仅在唤醒判断里附加「当前前台程序」信号。

        隐私：只读进程名，不读窗口标题/内容、不截屏、不联网（见 pet_foreground 模块头部）。
        """
        on = bool(on)
        self.foreground_aware = on
        if not self._save_cfg_value('foreground_aware', on):
            return
        is_en = getattr(self, 'language', 'zh') == 'en'
        if on:
            cur = pl.foreground_process() or '—'
            msg = (f'前台程序感知：已开启（当前检测到 {cur}）。只读程序名，不读窗口标题。'
                   if not is_en else f'Foreground awareness ON (now: {cur})')
        else:
            msg = '前台程序感知：已关闭' if not is_en else 'Foreground awareness OFF'
        self._notify(msg)
        self._sync_settings_ui()

    def _set_advanced_tools(self, on):
        """v6.53：切换「进阶工具模式」——开 = 放开全部工具，关 = 只留 core 8 个"""
        on = bool(on)
        self.advanced_tools = on
        if not self._save_cfg_value('advanced_tools', on):
            return
        is_en = getattr(self, 'language', 'zh') == 'en'
        try:
            n = len(tools_for_mode(on))
        except Exception:
            n = 0
        self._notify((f'工具范围：{"全部 %d 个" % n if on else "常用 %d 个（已收起进阶工具）" % n}'
                                  if not is_en else
                                  (f'Tools: all {n} enabled' if on else f'Tools: {n} core tools only')))
        self._sync_settings_ui()

    def _sync_settings_ui(self):
        """v6.53：设置窗口开着时，参数改完立即回填（修“存了但界面没变”）"""
        try:
            for w in self.findChildren(SettingsDialog):
                if w.isVisible():
                    w._refresh()
        except Exception:
            pass

    def _set_max_tokens(self, val, label):
        """设置回复 token 上限（v6.53：改走模型档案 —— 与设置窗口「回复长度」同一份真相）"""
        if self._save_profile_param('max_tokens', val):
            self._notify(f'回复长度上限：{label}')
            self._sync_settings_ui()

    def _set_max_tokens_dialog(self):
        """弹窗自定义 token 上限（对齐 DeepSeek API：输出上限 384K，给到 128K 足够日常）"""
        from PySide6.QtWidgets import QInputDialog
        is_en = getattr(self, 'language', 'zh') == 'en'
        text, ok = QInputDialog.getText(self, self._t('dlg_tokens'),
            f'输入 token 上限（{MIN_OUTPUT_TOKENS}-{MAX_OUTPUT_TOKENS}，越大回复越长）：' if not is_en
            else f'Enter token limit ({MIN_OUTPUT_TOKENS}-{MAX_OUTPUT_TOKENS}, higher = longer replies):',
            text=str(getattr(self, 'max_tokens', 1000)))
        if ok and text.strip().isdigit():
            val = clamp_tokens(text.strip())
            # v6.53：原先写 config.json（但读的是 models.json 的档案 → 界面没变、实际不生效）
            if self._save_profile_param('max_tokens', val):
                self._notify(f'回复长度上限：{val} token（已写入模型档案）' if not is_en
                                  else f'Reply length limit: {val} tokens (saved to model profile)')
                self._sync_settings_ui()

    def _set_city_dialog(self):
        """弹窗设置默认城市"""
        from PySide6.QtWidgets import QInputDialog
        is_en = getattr(self, 'language', 'zh') == 'en'
        text, ok = QInputDialog.getText(self, self._t('dlg_city'),
            '输入默认天气城市：' if not is_en else 'Enter default weather city:', text=self.pet_city)
        if ok and text.strip():
            if self._save_cfg_value('city', text.strip()):
                self._notify(f'默认城市：{text.strip()}' if not is_en else f'Default city: {text.strip()}')

    def _set_api_key_dialog(self):
        """弹窗设置 DeepSeek API Key（保存后热加载生效）"""
        from PySide6.QtWidgets import QInputDialog, QLineEdit
        is_en = getattr(self, 'language', 'zh') == 'en'
        cur = getattr(self, 'ai_key', '') or ''
        if len(cur) > 12:
            masked = cur[:6] + '…' + cur[-4:]
        elif cur:
            masked = cur
        else:
            masked = '（未配置）' if not is_en else '(not set)'
        text, ok = QInputDialog.getText(self, self._t('dlg_api'),
            (f'输入 DeepSeek API Key（留空取消）：\n当前：{masked}' if not is_en else f'Enter DeepSeek API key (leave empty to cancel):\nCurrent: {masked}'),
            QLineEdit.Password, cur)
        if ok and text.strip():
            if self._save_cfg_value('deepseek_api_key', text.strip()):
                self._notify('✅ API Key 已更新，AI 立即生效' if not is_en else '✅ API key updated, AI takes effect immediately')

    def _set_search_key_dialog(self):
        """联网搜索说明（2026-10-19 起改用 DeepSeek 官方 Search，不再需要单独 Key）"""
        from PySide6.QtWidgets import QMessageBox
        is_en = getattr(self, 'language', 'zh') == 'en'
        has_key = bool((self._api_key_for_field('deepseek_api_key') or '').strip())
        if is_en:
            title = 'Web Search'
            body = ('Web search now uses the DeepSeek Search API and reuses your DeepSeek API key. '
                    'No separate key is needed.\n\n'
                    'Current DeepSeek key: %s\n\n'
                    'Cost: CNY 5 per 1000 searches.') % ('configured' if has_key else 'NOT configured')
        else:
            title = '联网搜索'
            body = ('联网搜索已改为走 DeepSeek 官方 Search API，直接复用你的 DeepSeek API Key，'
                    '不需要再单独申请搜索服务的 Key。\n\n'
                    '当前 DeepSeek Key：%s\n\n'
                    '费用：每 1000 次搜索 5 元（约 0.005 元/次）。') % (
                        '已配置' if has_key else '尚未配置——请先到「API 设置」填写')
        QMessageBox.information(self, title, body)

    def _save_profile_param(self, name, value):
        """写当前角色的档案参数并落盘（思考开关 / 采样温度等）"""
        prof = self._current_profile()
        if prof is None:
            return False
        if not MODEL_REGISTRY.set_param(prof.key, name, value):
            return False
        MODEL_REGISTRY.save()
        self._load_ai_config()      # 热加载：参数立即生效 + 菜单勾选态刷新
        return True

    def _request_endpoint(self):
        """真正要发请求的地址（v6.62）：开了 strict 工具就走 /beta（官方要求）

        其余情况用档案里的正式地址；自定义中转地址时 beta_endpoint 会原样返回。
        """
        try:
            ep = self._current_endpoint()
        except Exception:
            ep = DEFAULT_ENDPOINT
        return beta_endpoint(ep) if getattr(self, 'strict_tools', False) else ep

    def _tools_payload(self, cur_model=None):
        """工具 schema（v6.62）：开了 strict 就把“能安全严格”的工具转严格版"""
        base = (tools_for_mode(getattr(self, 'advanced_tools', False))
                + self.mcp.tool_schemas() + self.plugin_mgr.tool_schemas())
        if not getattr(self, 'strict_tools', False):
            return base
        out, _names = strict_tools(base)
        return out

    def _remember_reasoning(self, reply, reasoning):
        """v6.62：记住本轮回复的思考内容（官方称带 tools 时应随历史回传）

        只留一轮、并截断到 4000 字符：回传是官方推荐，但不该把历史 token 吹大。
        """
        rsn = str(reasoning or '').strip()
        self._last_turn_reasoning = (str(reply or '').strip(), rsn[:4000]) if rsn else None

    def _with_reasoning_history(self, msgs):
        """v6.62：把上一轮 assistant 的 reasoning_content 补回历史（同内容匹配）"""
        try:
            last = getattr(self, '_last_turn_reasoning', None)
            if not last:
                return msgs
            reply, rsn = last
            for i in range(len(msgs) - 1, -1, -1):
                m = msgs[i]
                if m.get('role') == 'assistant' and str(m.get('content') or '').strip() == reply:
                    out = list(msgs)
                    out[i] = dict(m, reasoning_content=rsn)
                    return out
        except Exception as _exc:
            _silent_log('_with_reasoning_history', _exc)
        return msgs

    def _thinking_fields(self):
        """v6.62：思考相关的请求体字段（全项目唯一一处，测试护栏盯这里）

        修复背景：设置里的「思考模式」原先只驱动 UI，从未进过请求体，
        而官方默认 thinking=enabled、effort=high —— 所谓「关掉思考」根本没关。
        规则：关思考（或强度=none）→ 只发 thinking.disabled；
        开思考 → 同时带 reasoning_effort（none 与 enabled 自相矛盾，故归一成 disabled）。
        """
        effort = clamp_effort(getattr(self, 'reasoning_effort', DEFAULT_EFFORT))
        on = bool(getattr(self, 'reasoning_enabled', True)) and effort != 'none'
        if not on:
            return {'thinking': {'type': 'disabled'}}
        return {'thinking': {'type': 'enabled'}, 'reasoning_effort': effort}

    def _toggle_reasoning(self):
        """切换思考模式（写进当前角色的模型档案）"""
        is_en = getattr(self, 'language', 'zh') == 'en'
        want = not getattr(self, 'reasoning_enabled', True)
        if not self._save_profile_param('reasoning', want):
            return
        msg = ('思考模式已开启' if want else '思考模式已关闭') if not is_en else \
              ('Thinking on' if want else 'Thinking off')
        self._notify(msg + ('（已写入模型档案）' if not is_en else ' (saved to model profile)'))

    def _set_reasoning_effort(self, val):
        """设置思考强度（写进当前角色的模型档案；v6.62）"""
        is_en = getattr(self, 'language', 'zh') == 'en'
        if not self._save_profile_param('effort', val):
            return
        self._notify((f'思考强度：{val}' if not is_en else f'Reasoning effort: {val}')
                     + ('（已写入模型档案）' if not is_en else ' (saved to model profile)'))

    def _toggle_vision(self):
        """开关「图片直接交给模型看」（写进当前角色档案的 vision 字段；v6.62）"""
        is_en = getattr(self, 'language', 'zh') == 'en'
        prof = self._current_profile()
        if prof is None:
            return
        want = not bool(getattr(self, 'vision_enabled', False))
        if not MODEL_REGISTRY.set_field(prof.key, 'vision', want):
            return
        MODEL_REGISTRY.save()
        self._load_ai_config()
        self._notify(('图片已改为直接交给模型看' if want else '图片已改回本地文字识别（OCR）')
                     + ('（已写入模型档案）' if not is_en else ' (saved to model profile)'))

    def _toggle_cfg_flag(self, cfg_key, attr, on_msg, off_msg):
        """v6.62：翻转一个全局布尔配置并落盘（走 _save_cfg_value 的热加载）"""
        want = not bool(getattr(self, attr, False))
        if self._save_cfg_value(cfg_key, want):
            self._notify(on_msg if want else off_msg)

    def _toggle_pass_reasoning(self):
        """回传上轮思考内容（官方称带 tools 时应回传；略增 token）"""
        self._toggle_cfg_flag('pass_reasoning_history', 'pass_reasoning_history',
                              '已开启：多轮对话回传上一轮思考内容（官方推荐）',
                              '已关闭：不回传历史思考内容')

    def _toggle_strict_tools(self):
        """strict 严格工具参数校验（需走 /beta）"""
        self._toggle_cfg_flag('strict_tools', 'strict_tools',
                              '已开启严格工具参数（请求改走 /beta，参数写错更少）',
                              '已关闭严格工具参数校验')

    def _toggle_vision_files(self):
        """图片走 Files API 复用（同一张图只上传一次）"""
        self._toggle_cfg_flag('vision_files_api', 'vision_files_api',
                              '已开启：图片上传官方文件接口后复用（同图只传一次）',
                              '已关闭：图片按 base64 直发')

    # ---------- v6.63：语音朗读（只做输出，不做语音输入） ----------
    def _speak_reply(self, text):
        """朗读一段回复（v6.76：按「朗读内容」策略取要念的文本）

        voice_content_mode：
          summary（默认）→ 有 AI 摘要就念摘要；没有就“首段 + 末段”“未选中不自动念”
          full           → 全文（旧行为）
          manual         → 不自动念（只在你选中后右键朗读）
        """
        try:
            from voice_io import choose_speech_text, clean_for_speech
            mode = str(getattr(self, 'voice_content_mode', 'summary') or 'summary')
            picked, note = choose_speech_text(text, mode, summary=getattr(self, '_voice_summary', ''))
            if note:
                _silent_log('_speak_reply.policy', note)
            if picked:
                self._last_spoken_text = clean_for_speech(picked)   # 供「朗读上一条」手动使用
            if not picked:
                return False
            if not getattr(self, 'voice_enabled', False):
                return False
            v = getattr(self, 'voice', None)
            ok = bool(v and v.speak(picked))
            if ok:
                self._voice_note_actual()
                # 2026-10-26（评审-125）：记下「原 N 字 → 实际念 M 字」，下一轮告诉模型。
                #   只有明显少念时才留（见 _record_spoken_report 的阈值），否则是纯噪声。
                try:
                    self._record_spoken_report(
                        text, picked, clean_for_speech(picked, getattr(v, 'max_chars', 1200)))
                except Exception as _exc:
                    _silent_log('_speak_reply.spoken_report', _exc)
            return ok
        except Exception as _exc:
            _silent_log('_speak_reply', _exc)
            return False

    def _set_voice_content_mode(self, mode):
        """设置「朗读内容」策略（v6.76）：summary（默认）/ full / manual"""
        val = str(mode or '').strip().lower()
        if val not in ('summary', 'full', 'manual'):
            val = 'summary'
        self.voice_content_mode = val
        try:
            self._save_cfg_value('voice_content_mode', val)
        except Exception as e:
            _silent_log('_set_voice_content_mode', e)
        try:
            self._notify('朗读内容：%s' % {'summary': '要点优先', 'full': '全文',
                                          'manual': '只念我选中的'}[val])
        except Exception:
            pass
        return val

    def _tool_set_voice_summary(self, args):
        """AI 声明“这段该怎么念”（v6.76）——只影响朗读，不进正文

        约定：长回复时调用它给 1~2 句朗读摘要；短回复不用调。
        """
        txt = str((args or {}).get('text') or '').strip()
        if not txt:
            return '没收到要念的内容（text 为空）'
        self._voice_summary = txt[:600]
        mode = str(getattr(self, 'voice_content_mode', 'summary') or 'summary')
        if mode == 'manual':
            return '已记下朗读摘要，但当前设置为「只念我选中的」，不会自动念'
        if not getattr(self, 'voice_enabled', False):
            return '已记下朗读摘要（朗读开关关着，不会出声）'
        return '已记下朗读摘要：%s' % txt[:80]

    def _speak_last_reply(self):
        """手动朗读上一条回复（force：不受开关/夜间静音限制，用户主动要求就该出声）"""
        txt = getattr(self, '_last_spoken_text', '') or ''
        v = getattr(self, 'voice', None)
        if not txt or v is None:
            self._notify('还没有可朗读的回复')
            return
        if v.speak(txt, force=True):
            self._notify('🔊 正在朗读上一条回复')
            self._voice_note_actual()

    def _toggle_voice(self):
        """开关「朗读 AI 回复」（写 config.json，立即生效）"""
        want = not bool(getattr(self, 'voice_enabled', False))
        if not self._save_cfg_value('voice_enabled', want):
            return
        self.voice_enabled = want
        v = getattr(self, 'voice', None)
        if v is not None:
            v.set_config(enabled=want)
        if not want and v is not None:
            try:
                v.stop()
            except Exception:
                pass
        self._notify('🔊 已开启朗读回复（离线声线；23:00–08:00 自动静音）' if want
                     else '🔇 已关闭朗读回复')

    def _set_asr_backend(self, backend):
        """设置语音识别后端（v6.77）：auto / winh / whisper / http / deepseek"""
        val = str(backend or '').strip().lower()
        if val not in ('auto', 'winh', 'whisper', 'http', 'deepseek'):
            val = 'auto'
        self.asr_backend = val
        try:
            self._save_cfg_value('asr_backend', val)
        except Exception as e:
            _silent_log('_set_asr_backend', e)
        try:
            self.asr.backend_name = val
            self.asr._avail = None          # 换后端 → 能力缓存作废
        except Exception:
            pass
        self._notify('语音识别后端：%s' % {'auto': '系统（WinRT→SAPI）', 'winh': '系统 Win+H 应急',
                                          'whisper': '本地 whisper', 'http': '联网接口',
                                          'deepseek': 'DeepSeek 官方（准，按小时计费）'}[val])
        return val

    def _set_asr_extra(self, **kw):
        """改 whisper/http 后端的配置键（写 config + 同步到引擎）"""
        mp = {'whisper_exe': 'asr_whisper_exe', 'whisper_model': 'asr_whisper_model',
              'asr_http_url': 'asr_http_url', 'asr_http_key': 'asr_http_key',
              'winh_hotkey': 'asr_winh_hotkey'}
        for k, v in (kw or {}).items():
            val = str(v or '').strip()
            setattr(self, mp.get(k, k), val)
            try:
                self._save_cfg_value(mp.get(k, k), val)
            except Exception as e:
                _silent_log('_set_asr_extra', e)
            try:
                setattr(self.asr, k, val)
            except Exception:
                pass
        return True

    def _toggle_voice_night(self):
        """夜间静音开关（23:00–08:00 不出声）"""
        want = not bool(getattr(self, 'voice_night_quiet', True))
        if not self._save_cfg_value('voice_night_quiet', want):
            return
        self.voice_night_quiet = want
        v = getattr(self, 'voice', None)
        if v is not None:
            v.set_config(night_quiet=want)
        # 2026-10-30：提示按**实际配置的时段**说，不再写死 23:00–08:00
        try:
            from voice_io import describe_quiet_ranges as _dqr
            _desc = _dqr(getattr(self, 'voice_quiet_ranges', None))
        except Exception as _exc:
            _silent_log('_toggle_voice_night:describe', _exc)
            _desc = '23:00–08:00'
        self._notify('🌙 已开启夜间静音（%s 不出声）' % _desc if want else '已关闭夜间静音')

    def _set_voice_quiet_ranges(self, ranges):
        """设置静音时段（可多段）。ranges 接受 parse_quiet_ranges 认的任何写法。

        2026-10-30（Owner：「夜间静音设置成可调节时间，可以多时段」）。
        ⛔ 坏值不写进配置：先解析，解析不出就返回 None、什么都不改 ——
          免得用户点一下保存就把自己原来的时段清空了。
        """
        # ⛔ 用 to_minute_ranges 而不是 parse_quiet_ranges：界面传进来的是
        #   **内部**分钟格式，交给只认外部字符串的 parse 会全丢（2026-10-30 实测）
        from voice_io import (to_minute_ranges, format_quiet_ranges,
                             describe_quiet_ranges)
        parsed = to_minute_ranges(ranges)
        if not parsed:
            _silent_log('_set_voice_quiet_ranges',
                        ValueError('传入的时段解析不出任何有效值：%r' % (ranges,)))
            return None
        self.voice_quiet_ranges = parsed
        if not self._save_cfg_value('voice_quiet_ranges', format_quiet_ranges(parsed)):
            return None
        v = getattr(self, 'voice', None)
        if v is not None:
            try:
                v.set_config(quiet_ranges=parsed)
            except Exception as _exc:
                _silent_log('_set_voice_quiet_ranges.apply', _exc)
        try:
            self._notify('🌙 静音时段：%s' % describe_quiet_ranges(parsed))
        except Exception as _exc:
            _silent_log('_set_voice_quiet_ranges:notify', _exc)
        return parsed

    def _set_voice_rate(self, rate):
        """设置语速（v6.76）：写配置 + 立即生效（在线声线用百分比，离线换算成档位）"""
        from voice_io import normalize_rate
        val = normalize_rate(rate)
        self.voice_rate = val
        try:
            self._save_cfg_value('voice_rate', val)
        except Exception as e:
            _silent_log('_set_voice_rate.save', e)
        try:
            self.voice.set_config(rate=val)
        except Exception as e:
            _silent_log('_set_voice_rate.apply', e)
        try:
            self._notify('语速：%s' % (val or '默认'))
        except Exception:
            pass
        return val

    def _set_voice_max_chars(self, chars):
        """设置朗读字数上限（2026-10-26 新增）：写配置 + 立即生效

        为什么要有它：`voice_io` 截断时会提示「可在 config.json 改 voice_max_chars」，
        但那个键既不在 config 里、也没有任何界面入口 ⇒ 用户被指去改一个不存在的东西。
        念长文（如整篇《过秦论》1400+ 字）会被 1200 硬顶截断，且用户无从下手。
        """
        try:
            val = max(200, min(6000, int(chars)))
        except Exception as _exc:
            _silent_log('_set_voice_max_chars.parse', _exc)
            return int(getattr(self, 'voice_max_chars', _VOICE_MAX_CHARS_DEFAULT)
                       or _VOICE_MAX_CHARS_DEFAULT)
        self.voice_max_chars = val
        try:
            self._save_cfg_value('voice_max_chars', val)
        except Exception as e:
            _silent_log('_set_voice_max_chars.save', e)
        try:
            self.voice.set_config(max_chars=val)
        except Exception as e:
            _silent_log('_set_voice_max_chars.apply', e)
        return val

    def _record_spoken_report(self, source_text, picked, spoken_text):
        """记下「原 N 字 → 实际念 M 字」，供下一轮回灌给模型（2026-10-26，评审-125）

        起因（Owner 实测）：让它念《过秦论》，它写了 1419 字、最后说「念下来两千字出头，
        我这边读完确实费了点劲」，而**实际只念了开头的「好，那我开念」和结尾的
        「要不要再来一遍」共 70 字，正文五段一个字都没出声**。

        从模型的视角它没撒谎 —— 它的上下文里只有自己打的 1419 个字，
        语音层念了多少、截了多少，**从来没有信号回传**（`_speak_reply` 只返回 True/False）。
        ⇒ 策略会写错，反馈不会：把实况告诉它，它自己就会说「我只念了开头结尾」。

        ⚠ 只在**明显少念**（< 原文 80%）时记，否则每轮塞一句「你念全了」是噪声。
        """
        try:
            n_all = len(str(source_text or ''))
            n_spoken = len(str(spoken_text or ''))
            if n_all <= 0 or n_spoken >= n_all * 0.8:
                self._spoken_report = ''      # 念得够全 ⇒ 不留噪声
                return
            mode = str(getattr(self, 'voice_content_mode', 'summary') or 'summary')
            mode_lab = {'summary': '要点优先', 'full': '全文',
                        'manual': '只念选中'}.get(mode, mode)
            self._spoken_report = (
                '【朗读实况·系统自动记录，不是用户说的话】你上一轮回复共 %d 字，'
                '语音实际只念出了其中 %d 字（朗读内容策略＝%s，字数上限＝%d 字）。'
                '如果用户要求你朗读/背诵长文，**不要把这种「只念了一部分」说成念完了**。'
                '正确做法：**下一轮直接输出完整原文，让它念全文**（若条文很长，先说明「这段较长，我完整念一遍」'
                '然后一次给全），让朗读能念到全部。'
                '⛔ 绝不要用 set_voice_summary 把原文压成摘要来「完成」背诵要求 —— '
                '那等于没背，用户听不到原文。'
                '⛔ 也不要在原文前后加寒暄式过渡句（「深呼吸」「我开始背啦」会被一起念出来）。'
                % (n_all, n_spoken, mode_lab,
                   int(getattr(self, 'voice_max_chars', 1200) or 1200)))
            log.info('朗读实况：原 %d 字 → 实际念 %d 字（策略 %s）', n_all, n_spoken, mode_lab)
        except Exception as _exc:
            _silent_log('_record_spoken_report', _exc)

    def _take_spoken_report(self):
        """取出并清空「上一轮朗读实况」（只回灌一次，防每轮重复塞同一句）"""
        try:
            note = str(getattr(self, '_spoken_report', '') or '')
            self._spoken_report = ''
            return note
        except Exception as _exc:
            _silent_log('_take_spoken_report', _exc)
            return ''

    def _voice_note_actual(self):
        """朗读之后检查「实际用的声线」是否与设置一致；不一致就明确说一次。

        为什么需要它（2026-10-25 实测）：
          配置 edge:zh-CN-XiaoxiaoNeural（晓晓，在线），在线 403 后降级到系统离线声线，
          实际念的是 Microsoft Huihui。voice_io 记了 fell_back / last_error，
          但**主程序没有任何一处读它** ⇒ 使用者只能靠"听出来不一样"，
          于是就成了「莫名其妙蹦出其他声线」。

        防刷：同一句提示只出一次（按内容去重）。否则每条回复都弹一次，
              就从"静默"变成"噪音"，等于换个方式烦人。
        """
        v = getattr(self, 'voice', None)
        if v is None:
            return
        try:
            label, changed = v.describe_actual()
        except Exception as _exc:
            _silent_log('_voice_note_actual', _exc)
            return
        if not changed:
            self._voice_note_key = ''
            return
        msg = '🔉 实际用的是 %s（设置里选的是 %s）' % (
            label, str(getattr(self, 'voice_name', '') or '默认'))
        err = str(getattr(v, 'last_error', '') or '')
        if err:
            msg += ' —— %s' % err[:90]
        if getattr(self, '_voice_note_key', '') == msg:
            return                     # 同一情况不重复提示
        self._voice_note_key = msg
        try:
            self._notify(msg)
        except Exception as _exc:
            _silent_log('_voice_note_actual:notify', _exc)

    def _voice_test(self, text):
        """试听（v6.76）：用户主动点，忽略开关与夜间静音；先把当前语速推给引擎"""
        try:
            self.voice.set_config(rate=str(getattr(self, 'voice_rate', '') or ''))
            ok = self.voice.speak(str(text or '试听'), force=True)
            if ok:
                self._voice_note_actual()
            if not ok:
                try:
                    self._notify('试听没出声（看日志里的原因）')
                except Exception:
                    pass
            return ok
        except Exception as e:
            _silent_log('_voice_test', e)
            try:
                self._notify('试听失败：%s' % e)
            except Exception:
                pass
            return False

    def _set_voice_name(self, name):
        """选声线（值形如 'edge:zh-CN-XiaoxiaoNeural' / 'offline:Huihui'）

        v6.64：不再靠“字符串猜引擎”，而是把引擎+声线一起存进配置，默认在线声线。
        """
        from voice_io import parse_voice_spec, DEFAULT_VOICE
        raw = str(name or '').strip()
        if not raw or raw.startswith('自动'):
            val = DEFAULT_VOICE
        else:
            eng, vname = parse_voice_spec(raw)
            val = '%s:%s' % (eng, vname) if vname else DEFAULT_VOICE
        if not self._save_cfg_value('voice_name', val):
            return
        self.voice_name = val
        v = getattr(self, 'voice', None)
        if v is not None:
            v.set_config(voice=val)
        label = dict((k, lab) for k, lab, _e in _VOICE_CHOICES).get(val, val)
        self._notify('朗读声线：%s' % label)

    def _set_voice_local(self, url=None, ref=None, prompt=None):
        """设置本地自建 TTS 服务（v6.64）：地址 / 参考音频 / 参考文本"""
        changed = []
        for key, val in (('voice_local_url', url), ('voice_local_ref', ref),
                         ('voice_local_prompt', prompt)):
            if val is None:
                continue
            if self._save_cfg_value(key, str(val).strip()):
                changed.append(key)
        if url is not None:
            self.voice_local_url = str(url).strip()
        if ref is not None:
            self.voice_local_ref = str(ref).strip()
        if prompt is not None:
            self.voice_local_prompt = str(prompt).strip()
        v = getattr(self, 'voice', None)
        if v is not None:
            v.set_config(local_url=self.voice_local_url or '',
                         local_ref=self.voice_local_ref or '',
                         local_prompt=self.voice_local_prompt or '')
        if changed:
            self._notify('本地语音服务已保存；用「🔌 测试连接」确认它是否在跑')

    # ---------- v6.66：语音输入（离线识别，结果只填入不发送） ----------
    def _set_mic_button(self, listening):
        try:
            self.mic_btn.setText('⏺' if listening else '🎤')
            self.mic_btn.setToolTip('正在听…（再点一次取消）' if listening else '语音输入（离线识别；再点一次取消）')
        except Exception:
            pass

    def _toggle_listen(self):
        """点 🎤：开始/取消语音输入（v6.77：按当前后端分发；winh 走“把系统拉起来”那条）"""
        if getattr(self, '_listening', False):
            try:
                self.asr.cancel()
            except Exception:
                pass
            self._listening = False
            self._set_mic_button(False)
            self._notify('🎤 已取消语音输入')
            return
        # winh 后端：不是我们自己识别，而是唤起系统 Win+H（结果由系统直接打进当前输入框）
        if str(getattr(self.asr, 'backend_name', 'auto') or 'auto').lower() == 'winh':
            try:
                self.chat_input.setFocus()          # 焦点必须在输入框上，系统才会把字写进来
            except Exception:
                pass
            _t, _c, _err = self.asr.trigger_win_h()
            self._set_mic_button(False)
            self._notify('🎤 %s' % str(_err or '已唤起 Win+H'))
            return
        ok, info = self.asr.available()
        if not ok:
            # 没能力时明确说原因，并给出替代方案（不静默失败）
            self._notify('本机暂时不能语音识别（%s）；可用系统自带的 Win+H 语音输入' % str(info)[:40])
            return
        self._listening = True
        self._set_mic_button(True)
        self._notify('🎤 正在听…（说完停顿会自动结束；再点一次 🎤 可取消）')

        def work():
            try:
                text, conf, err = self.asr.listen()
            except Exception as e:
                text, conf, err = '', '', '%s: %s' % (type(e).__name__, str(e)[:60])

            def done():
                self._listening = False
                self._set_mic_button(False)
                if err:
                    self._notify('😶 没听清（%s）' % str(err)[:70])
                    return
                _txt = (text or '').strip()   # 别叫 text：与闭包变量同名会被当成局部变量
                if not _txt:
                    self._notify('😶 没听到内容，再试一次？')
                    return
                # 置信度低的猜测要点明：本机 SAPI 常在 0.1~0.3 之间瞎猜，
                # 不说清楚，使用者只会觉得"时灵时不灵"
                _conf_txt = ''
                try:
                    _cv = float(conf)
                    if _cv < getattr(self.asr, 'LOW_CONF', 0.35):
                        _conf_txt = '（识别可信度低 %.0f%%，请核对该句）' % (_cv * 100)
                except (TypeError, ValueError) as _exc:
                    # 落痕：静默护栏要求 handler 里不能只放过（conf 可能是 'Rejected' 之类）
                    _silent_log('_toggle_listen:conf', _exc)
                try:
                    # 注意：聊天输入框是 QTextEdit 子类（_DropChatEdit）—— 没有 text()/setText()
                    if hasattr(self.chat_input, 'toPlainText'):
                        cur = self.chat_input.toPlainText().strip()
                        self.chat_input.setPlainText((cur + ' ' + _txt) if cur else _txt)
                    else:
                        cur = self.chat_input.text().strip()
                        self.chat_input.setText((cur + ' ' + _txt) if cur else _txt)
                    self.chat_input.setFocus()
                except Exception as _exc:
                    _silent_log('_toggle_listen:fill', _exc)
                self._notify('🎤 已填入输入框（确认后按回车发送）%s' % _conf_txt)
            self._run_on_ui(done)
        threading.Thread(target=work, daemon=True).start()

    def _show_model_help(self):
        """“怎么接入自己的模型 / 自己的声音”说明（v6.64，给其他使用者看的）"""
        from PySide6.QtWidgets import QMessageBox
        txt = (
            "【接入你自己的模型】\n"
            "  设置 → 🎯 模型管理 → 新增档案，填：模型 ID、接口地址、API Key 所在配置项、价格。\n"
            "  · 计价方式选“自动”：官方地址按峰谷算，第三方/中转按固定价（不会被误加倍）。\n"
            "  · 非官方地址不支持余额查询；没填价格时费用记 0 并不计入（不会编数字）。\n"
            "  · 官方改价时可用「💰 核对官方价格」一键比对（只提示，确认后才写入）。\n\n"
            "【用你自己的声音】\n"
            "  三种做法，从简单到折腾：\n"
            "  1) 系统自带：设置 → 朗读声线 → 「📃 列出系统声线」，或填 offline:<声线名>\n"
            "     （在 Windows 里装好语音包就会出现）。\n"
            "  2) 在线神经声线：填 edge:<声线名>（如 edge:zh-CN-XiaoyiNeural），\n"
            "     「🌐 列出在线声线」可挑；不需要 Key、不计费，但要联网。\n"
            "  3) 你自己的模型（训练/克隆好的）：在本机把它跑成一个 HTTP 服务，\n"
            "     在「本地服务地址」填 http://127.0.0.1:端口 → 「🔌 测试连接」，\n"
            "     再把声线设为 local:<那个地址>。\n"
            "     约定：POST {地址}/tts 返回音频（兼容 GPT-SoVITS 的 api_v2 / CosyVoice / ChatTTS）；\n"
            "     想用自己的音色，填「参考音频」+「参考文本」即可做零样本克隆。\n\n"
            "【降级顺序】本地服务 → 在线 → 离线，任一级不可用自动往下走，不会没声音。\n"
            "详细说明见项目 README 的「接入你自己的模型 / 自己的声音」一节。")
        QMessageBox.information(self, '接入说明', txt)

    def _test_local_tts(self):
        """测试本地自建 TTS 服务是否在线（后台线程，不卡界面）"""
        import threading
        url = (getattr(self, 'voice_local_url', '') or '').strip()
        if not url:
            self._notify('先填「本地服务地址」，例如 http://127.0.0.1:9880')
            return
        self._notify('正在测试本地语音服务…')

        def work():
            from voice_io import probe_local_service
            ok, info = probe_local_service(url)
            msg = ('✅ 本地语音服务在跑（%s）—— 把声线设成 local:%s 就能用它念' % (info, url)
                   if ok else '❌ 连不上：%s' % info)
            self._run_on_ui(lambda: self._notify(msg))
        threading.Thread(target=work, daemon=True).start()

    def _voice_choices(self):
        """声线清单（给设置窗口用；值为 '引擎:声线'）"""
        return tuple(_VOICE_CHOICES)

    def _voice_edit_apply(self, text):
        """应用“自定义声线”输入框的内容（v6.64）

        允许两种写法（顺序不敏感）：
        - `offline:<声线名>`（如用户自己装的 Windows 语音包）
        - `edge:<微软声线名>`（任意语言都行，如 zh-CN-XiaoyiNeural / en-US-AriaNeural）
        只写声线名时：包含 `-Neural` / 以语言码开头 → 当在线；否则当离线。
        """
        from voice_io import parse_voice_spec
        raw = str(text or '').strip()
        if not raw:
            self._notify('请先填一个声线名，或从「列出…声线」里选')
            return
        eng, name = parse_voice_spec(raw)
        if not name:
            self._notify('认不出这个声线名：%s' % raw[:40])
            return
        self._set_voice_name('%s:%s' % (eng, name))

    def _list_voices_dialog(self, kind, parent=None):
        """列举可选声线（后台线程，不卡界面）：kind = 'system' | 'edge'"""
        import threading
        from PySide6.QtWidgets import QInputDialog
        self._notify('正在获取声线列表…')

        def work():
            items = []
            try:
                from voice_io import list_system_voices, list_edge_voices
                if kind == 'system':
                    items = list_system_voices(getattr(self.voice, 'ps1', ''))
                else:
                    items = list_edge_voices()
            except Exception as _exc:
                _silent_log('_list_voices_dialog', _exc)

            def show():
                if not items:
                    self._notify('没取到声线（离线列表读不到；在线需联网）' if kind == 'system'
                                 else '没取到在线声线（需联网，或未打包 edge_tts）')
                    return
                labels = [lab for _spec, lab in items]
                pick, ok = QInputDialog.getItem(parent or self, '选择朗读声线',
                                                '挑一个（选中后会自动填入声线条）：',
                                                labels, 0, False)
                if ok and pick:
                    for spec, lab in items:
                        if lab == pick:
                            self._set_voice_name(spec)
                            break
            self._run_on_ui(show)
        threading.Thread(target=work, daemon=True).start()

    def _test_voice(self):
        """试听一句（force：不受开关限制，方便选声线）"""
        v = getattr(self, 'voice', None)
        if v is None:
            return
        sample = '你好呀，我是%s，这是当前的朗读声线。' % CHARACTERS.get(
            getattr(self, 'current', 'flash'), {}).get('name', '桌宠')
        if v.speak(sample, force=True):
            self._notify('🔊 正在试听…')
        else:
            self._notify('试听失败：%s' % (getattr(v, 'last_error', '') or '未知原因'))

    # ---- v6.62：节假日表（峰谷计价用；不消耗搜索额度） ----
    HOLIDAYS_CACHE = os.path.join(BASE_DIR, 'holidays_cache.json')

    def _maybe_update_holidays(self):
        """当年没表时静默拉一次（一年最多一次；失败就用内置表，不打扰用户）"""
        try:
            import cn_holidays as ch
            year = datetime.datetime.now().year
            if ch.has_year(year, self.HOLIDAYS_CACHE) or not getattr(self, 'holidays_auto_update', True):
                return
            threading.Thread(target=lambda: ch.update_from_remote([year], self.HOLIDAYS_CACHE),
                             daemon=True).start()
        except Exception as _exc:
            _silent_log('_maybe_update_holidays', _exc)

    def _update_holidays_now(self):
        """手动更新节假日表（主跨年/发现算错时用；公共静态 JSON，无 key 无额度）"""
        import threading
        is_en = getattr(self, 'language', 'zh') == 'en'
        self._notify('正在更新节假日表…' if not is_en else 'Updating holiday table…')

        def work():
            import cn_holidays as ch
            year = datetime.datetime.now().year
            years = [y for y in (year - 1, year, year + 1)]
            ok, errs = ch.update_from_remote(years, self.HOLIDAYS_CACHE)
            msg = ('节假日表已更新：%s' % '、'.join('%d 年' % y for y in ok))
            if errs:
                msg += '；未取到：' + '；'.join(errs)
            self._run_on_ui(lambda: self._notify(msg))
        threading.Thread(target=work, daemon=True).start()

    def _set_temperature(self, val):
        """设置采样温度（写进当前角色的模型档案）"""
        is_en = getattr(self, 'language', 'zh') == 'en'
        if not self._save_profile_param('temperature', val):
            return
        self._notify((f'采样温度：{val}' if not is_en else f'Temperature: {val}')
                          + ('（已写入模型档案）' if not is_en else ' (saved to model profile)'))

    def _set_temperature_dialog(self):
        """自定义采样温度"""
        from PySide6.QtWidgets import QInputDialog
        is_en = getattr(self, 'language', 'zh') == 'en'
        text, ok = QInputDialog.getText(self, self._t('temperature'),
            ('输入 0.0 ~ 2.0（越小越稳，越大越发散）：' if not is_en
             else 'Enter 0.0 ~ 2.0 (lower = steadier):'),
            text=str(getattr(self, 'temperature', 1.0)))
        if ok and text.strip():
            try:
                self._set_temperature(max(0.0, min(float(text.strip()), 2.0)))
            except ValueError:
                self._notify('请输入数字。' if not is_en else 'Please enter a number.')

    def _on_models_saved(self):
        """模型档案落盘后热加载：刷新角色表 / 模型 ID / 参数"""
        self._load_ai_config()

    def _open_model_manager(self):
        """打开模型管理对话框：增删档案 / 改显示名与模型 ID / 拉官方列表 / 连通性自检"""
        dlg = ModelManagerDialog(MODEL_REGISTRY,
                                 key_resolver=self._api_key_for_field,
                                 parent=self)
        dlg.saved.connect(self._on_models_saved)
        dlg.exec()
        self._load_ai_config()      # 关闭后再刷一次（覆盖新增/删除档案的情况）

    def _set_personality_dialog(self):
        """弹窗自定义性格"""
        from PySide6.QtWidgets import QInputDialog
        is_en = getattr(self, 'language', 'zh') == 'en'
        text, ok = QInputDialog.getText(self, self._t('dlg_personality'),
            '输入性格描述（如：傲娇毒舌的学姐）：' if not is_en else 'Enter personality description (e.g. sarcastic senior):', text=self.personality)
        if ok and text.strip():
            if self._save_cfg_value('personality', text.strip()):
                self._notify(f'性格设置为：{text.strip()}' if not is_en else f'Personality set to: {text.strip()}')

    def _set_personality(self, p):
        """切换性格（预设，写入配置持久保存）"""
        p = p.strip()
        if p in ['温柔', '傲娇', '吐槽', '元气', '高冷']:
            self._save_cfg_value('personality', p)
            self._notify(f'性格切换为：{p}（已保存）')
        else:
            self._notify('可选性格：温柔/傲娇/吐槽/元气/高冷')

    def switch_char(self, key):
        """切换角色（每个角色独立的对话历史 + 独立模型）"""
        if key not in CHARACTERS or key == self.current:
            return
        # 保存当前角色的对话历史
        self._save_chat_memory()
        self.load_character(key)
        self.ai_model = self._current_model()
        # 加载新角色的独立历史，刷新面板
        self.chat_history_msgs = []
        self._clear_chat_history()
        self._load_chat_memory()
        self._notify(f'已切换到 {CHARACTERS[key]["name"]}（模型：{self.ai_model}）——这是 {CHARACTERS[key]["name"]} 的独立对话')

    def toggle_edge_mode(self):
        """切换贴边模式：扒边 ↔ 完全消失"""
        self._edge_mode = 'hidden' if self._edge_mode == 'peek' else 'peek'
        mode_name = '完全消失' if self._edge_mode == 'hidden' else '扒边'
        self._notify(f'贴边模式切换为：{mode_name}')
        if self._edge_side is not None:
            self._edge_popped = False
            self._enter_dock(self._edge_side, self._popup_y)

    # ---------- 音效 ----------
    def _play_sound(self, kind):
        """播放提示音（v6.73 批次3：收口到平台抽象层）"""
        pl.beep(kind)

    # ---------- 贴边交互（双模式） ----------
    def _edge_dock_check(self):
        """贴边：扒边模式=显示扒边立绘双击弹出；完全消失模式=鼠标靠近边缘弹出"""
        screen = QApplication.primaryScreen()
        if not screen:
            return
        geo = screen.geometry()
        w, h = self.width(), self.height()

        # 拖拽时不贴边
        if self.dragging:
            if self._edge_side is not None:
                self._edge_side = None
                self._edge_popped = False
            return

        x, y = self.x(), self.y()
        mouse_x, mouse_y = QCursor.pos().x(), QCursor.pos().y()
        y_near = (y - 120) <= mouse_y <= (y + h + 120)

        if self._edge_side is None:
            # ===== 自由态：按人物（pet_label）位置判断吸附，而非整个窗口 =====
            # pet_label 在布局中水平居中、垂直顶部
            pet_left = x + (self.width() - self.pet_size) // 2
            pet_right = pet_left + self.pet_size
            pet_bottom = y + self.pet_size
            # 注：顶部贴边已按用户要求移除；只保留左/右/下
            if pet_bottom >= geo.bottom() - 18:
                self._enter_dock('bottom', y)
            elif pet_left <= 18:
                self._enter_dock('left', y)
            elif pet_right >= geo.right() - 18:
                self._enter_dock('right', y)
        else:
            side = self._edge_side
            if self._edge_mode == 'hidden':
                self._hidden_mode_logic(side, x, y, w, h, mouse_x, mouse_y, y_near, geo)
            else:
                self._peek_mode_logic(side, x, y, w, h, mouse_x, mouse_y, geo)

    def _exit_dock_to_free(self):
        """解除贴边，恢复正常待机（拖出/右键时用；v6.19d 窗口跟随面板+屏幕钳制，防截断）"""
        self._edge_side = None
        self._edge_popped = False
        if self._chat_hidden_for_dock:
            self.chat_panel.show()
            self._chat_hidden_for_dock = False
            try:
                # 2026-10-26 修：原先是 setFixedHeight(34) —— 把输入框**硬压回单行**。
                #   而 _auto_resize_input 只挂在 document().contentsChanged 上，
                #   内容没变就不会重算 ⇒ 贴边→拖出后，明明里面还有 5 行字，
                #   框却塌成一行；用户再敲一个字才「自己变回来」。
                #   改法：恢复下限后**按当前内容重算**，而不是写死单行高度。
                self.chat_input.setMinimumHeight(34)
                self._auto_resize_input()
            except Exception:
                pass
        self._sync_window_to_panel()
        self.pet_label.setFixedSize(self.pet_size, self.pet_size)
        self._restore_display_state()

    def _popup_from_dock(self):
        """从贴边弹出完整窗口（双击/右键用；v6.19d 窗口跟随面板+屏幕钳制）"""
        screen = QApplication.primaryScreen()
        if not screen:
            return
        geo = screen.geometry()
        side = self._edge_side
        if self._chat_hidden_for_dock and not self.chat_panel.isVisible():
            self.chat_panel.show()
            self._chat_hidden_for_dock = False
            try:
                # 2026-10-26 修：原先是 setFixedHeight(34) —— 把输入框**硬压回单行**。
                #   而 _auto_resize_input 只挂在 document().contentsChanged 上，
                #   内容没变就不会重算 ⇒ 贴边→拖出后，明明里面还有 5 行字，
                #   框却塌成一行；用户再敲一个字才「自己变回来」。
                #   改法：恢复下限后**按当前内容重算**，而不是写死单行高度。
                self.chat_input.setMinimumHeight(34)
                self._auto_resize_input()
            except Exception:
                pass
        self._sync_window_to_panel()
        if side in ('left', 'right'):
            pop_x = 0 if side == 'left' else geo.right() - self.width()
            pop_y = max(geo.top(), min(self._popup_y, geo.bottom() - self.height()))
            self.move(pop_x, pop_y)
        else:
            pop_y = 0 if side == 'top' else geo.bottom() - self.height()
            pop_x = max(geo.left(), min(self._popup_x, geo.right() - self.width()))
            self.move(pop_x, pop_y)
        self._edge_popped = True
        self._restore_display_state()

    def _enter_dock(self, side, y):
        """进入贴边（立即收缩）"""
        self._edge_side = side
        self._popup_y = y
        self._popup_x = self.x()
        self._edge_popped = False
        screen = QApplication.primaryScreen()
        if not screen:
            return
        geo = screen.geometry()
        if self.chat_panel.isVisible():
            self._chat_hidden_for_dock = True
            self.chat_panel.hide()
        # v6.51：扒边后窗口只剩立绘宽，气泡显示出来也是被裁的残句，直接收起来
        if getattr(self, 'bubble', None) is not None and self.bubble.isVisible():
            self.bubble.hide()
        if self._edge_mode == 'peek':
            # 扒边模式：窗口贴边缘，显示对应方向的扒边立绘（坐标保护：窗口完全在屏幕内）
            if side in ('left', 'right'):
                # 竖构图：窗口缩到立绘宽度，贴左/右缘
                dock_w = self.pet_size
                self.setFixedSize(dock_w, 340)
                dock_x = 0 if side == 'left' else geo.right() - dock_w
                dock_y = max(0, min(y, geo.bottom() - 340))
                self.move(dock_x, dock_y)
            else:
                # 横构图：窗口贴底缘
                self.setFixedSize(440, 300)
                dock_x = max(0, min(self._popup_x, geo.right() - 440))
                self.move(dock_x, geo.bottom() - 300)
            # 显示扒边立绘（带方向）
            self._show_peek()
        else:
            # 完全消失模式：移出屏幕只露 1px（窗口主体在屏幕外，仅边缘可触发弹出）
            self.setFixedSize(440, 340)
            if side == 'left':
                self.move(-440 + 1, max(0, min(y, geo.bottom() - 340)))
            elif side == 'right':
                self.move(geo.right() - 1, max(0, min(y, geo.bottom() - 340)))
            else:
                self.move(max(0, min(self._popup_x, geo.right() - 440)), geo.bottom() - 1)

    def _restore_window_size(self):
        """恢复完整窗口大小（v6.19d 窗口跟随面板+屏幕钳制，防截断）"""
        self._sync_window_to_panel()

    def _peek_mode_logic(self, side, x, y, w, h, mouse_x, mouse_y, geo):
        """扒边模式：双击弹出（mouseDoubleClickEvent 处理），此处只保持贴边"""
        # 保持贴边位置 + 强制显示扒边立绘（防止被眨眼/动画覆盖）
        if not self._edge_popped:
            if side in ('left', 'right'):
                dock_w = self.width()
                dock_x = 0 if side == 'left' else geo.right() - dock_w
                dock_y = max(0, min(self._popup_y, geo.bottom() - self.height()))
                self.move(dock_x, dock_y)
            else:
                dock_h = self.height()
                dock_x = max(0, min(self._popup_x, geo.right() - self.width()))
                self.move(dock_x, geo.bottom() - dock_h)
            self._show_peek()

    def _hidden_mode_logic(self, side, x, y, w, h, mouse_x, mouse_y, y_near, geo):
        """完全消失模式：鼠标靠近边缘弹出；移开后不立即收回（允许选中/点击）"""
        dock_margin = 40
        leave_margin = 90
        if side == 'left':
            mouse_near = mouse_x <= leave_margin
            pop_x, pop_y = 0, self._popup_y
            dock_x, dock_y = -w + 1, self._popup_y
        elif side == 'right':
            mouse_near = mouse_x >= geo.right() - leave_margin
            pop_x, pop_y = geo.right() - w, self._popup_y
            dock_x, dock_y = geo.right() - 1, self._popup_y
        elif side == 'top':
            mouse_near = mouse_y <= leave_margin
            pop_x, pop_y = self._popup_x, 0
            dock_x, dock_y = self._popup_x, -h + 1
        else:  # bottom
            mouse_near = mouse_y >= geo.bottom() - leave_margin
            pop_x, pop_y = self._popup_x, geo.bottom() - h
            dock_x, dock_y = self._popup_x, geo.bottom() - 1

        if self._edge_popped:
            # ===== 已弹出：鼠标在窗口上或靠近边缘 → 保持；否则收回 =====
            mouse_in_win = (pop_x - 30 <= mouse_x <= pop_x + w + 30
                            and pop_y - 40 <= mouse_y <= pop_y + h + 40)
            if mouse_near or mouse_in_win:
                self.move(pop_x, pop_y)
            else:
                # 收回
                if self.chat_panel.isVisible():
                    self._chat_hidden_for_dock = True
                    self.chat_panel.hide()
                    self.setFixedSize(440, 340)
                self.move(dock_x, dock_y)
                self._edge_popped = False
        else:
            # ===== 未弹出：靠近边缘弹出 =====
            if mouse_near and y_near:
                target_y = max(0, min(mouse_y - h // 2, geo.bottom() - h))
                target_x = max(0, min(mouse_x - w // 2, geo.right() - w))
                if side in ('left', 'right'):
                    self._popup_y = target_y
                    self.move(pop_x, target_y)
                else:
                    self._popup_x = target_x
                    self.move(target_x, pop_y)
                self._edge_popped = True
                if self._chat_hidden_for_dock and not self.chat_panel.isVisible():
                    self.chat_panel.show()
                    self.setFixedSize(440, 560)
                    self._chat_hidden_for_dock = False
            # 彻底离开（远离边缘且鼠标不在附近）→ 退出贴边
            if side == 'left':
                left_edge = not (mouse_x <= dock_margin)
            elif side == 'right':
                left_edge = not (mouse_x >= geo.right() - dock_margin)
            elif side == 'top':
                left_edge = not (mouse_y <= dock_margin)
            else:
                left_edge = not (mouse_y >= geo.bottom() - dock_margin)
            if left_edge and not y_near:
                self._edge_side = None
                self._edge_popped = False

    # ---------- 动画 ----------
    def animate(self):
        # 贴边检查（非拖拽时）
        self._edge_dock_check()
        # v6.30 fix：贴边未弹出时完全静止（不做摆头移动，避免与贴边定位冲突导致左右抽动）
        if self._edge_side is not None and not self._edge_popped:
            return
        # 待机/拖拽/睡眠/场景动作：完全静止，不重绘不移动（杜绝闪烁）
        #
        # ⚠ 2026-10-31 修（Owner 实测：随机动作冒了气泡但立绘不变）：
        #   'scene' 原先不在这里 ⇒ 走到下面 `_render_frame(_get_state_img(self.state))`
        #   而 `_get_state_img('scene')` 经 asset() 兜底拿到的其实是 **idle 图**
        #   ⇒ 动作图在几十毫秒内被重绘回待机。
        #   场景动作是静态定格 6 秒，本就不该摆头；早退是对的，不是绕过。
        if self.state in ('idle', 'scene') or self.sleeping or self.dragging:
            return
        # 思考/开心/饥饿等：轻微左右摆头
        # ⭐ D11-5（2026-10-11 修）：原来这里是 `self.move(base_x + dx, base_y)` ✗
        #   —— 搬的是**整个窗口** ⇒ `chat_panel` 是其子控件 ⇒ **对话面板跟着一起晃** ✗
        #      （Owner 实测：饥饿状态下面板左右晃，「看得我头都晕了」✓）
        #   现改为**只偏移立绘像素** ✓ ⇒ 窗口位置不动 ⇒ 面板/状态栏/输入框全部稳定 ✓
        #   附带：原先靠 move 实现还会让**窗口真实位置**漂移（base_x 记账 ✗），本改一并消除 ✓
        self.phase += 1
        dx = int(3 * math.sin(self.phase * 0.25))
        # 2026-10-31 护栏：`_get_state_img` 对没有专属素材的状态会兜底到 idle 图，
        #   拿它重绘等于把当前立绘换回待机。宁可不动，也别覆盖。
        _img = self._get_state_img(self.state)
        _idle = getattr(self, 'full_idle', None)
        if _img is None or (_idle is not None and _img.cacheKey() == _idle.cacheKey()):
            return
        self._render_frame(_img, dx=dx)

    # ---------- 睡眠 ----------
    def toggle_sleep(self):
        """睡眠切换（实现已搬至 pet_anim.toggle_sleep）"""
        return anim.toggle_sleep(self)
    # ---------- 连击 ----------
    def _on_click(self):
        import time
        now = time.time()
        self.click_times.append(now)
        self.click_times = [t for t in self.click_times if now - t < 0.8]
        if len(self.click_times) >= 3:
            self.click_times = []
            self._special_reaction()

    def _special_reaction(self):
        if self.current == 'pro':
            # v6.51：补上 state——原先只换立绘不设状态，若此刻有眨眼在途，
            # _blend_end 会按 state=='idle' 把立绘提前刷回待机（与普通角色分支行为不一致）
            self.state = 'scared'
            self.phase = 0
            self._show_state_image('scared')
            lines = self._char_lines('scared_lines')
            self.say_plain(random.choice(lines) if lines else 'Ah!')
            QTimer.singleShot(2500, lambda: self._end_state('scared'))
        else:
            self.state = 'happy'
            self.phase = 0
            self._show_state_image('happy')
            lines = self._char_lines('happy_lines')
            self.say_plain(random.choice(lines) if lines else 'Yay!')
            QTimer.singleShot(2500, lambda: self._end_state('happy'))

    def _end_state(self, st):
        """临时状态收尾（v6.79）：仅当仍处该状态时收尾（否则空转 —— 不打断已接管的状态）；
        落点：仍低饱食 → 饥饿态；否则交回 pet_anim 原语回待机"""
        if self.sleeping or self.state != st:
            return
        self._rest_idle_or_hungry(lambda: anim.end_state(self, st))

    def _still_hungry(self):
        """是否仍处低饱食（<30）—— 收尾落点的判据（v6.79）"""
        try:
            return float(self.affection.satiety(self.current)) < 30
        except Exception:
            return False

    def _rest_idle_or_hungry(self, fallback):
        """临时状态收尾的统一落点（v6.79）：仍低饱食 → 回饥饿态（持续状态）；
        否则交回 pet_anim 的收尾原语回待机（fallback = anim.end_state / end_scene /
        restore_after_emotion 之一 —— 原语仍被复用，不留 0 调用点的死代码）。

        Owner 2026-09-23 追加裁定：饥饿期间被情绪/小游戏/惊吓接管时，收尾后仍回饥饿状态
        （优先级：睡眠 > scared > 情绪 > 小游戏 > hungry > 待机）。
        """
        if self.sleeping:
            return
        if self._still_hungry():
            self._enter_hungry()
            return
        fallback()
    # ---------- 鼠标 ----------
    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            # 扒边贴边状态：按下即解除贴边，恢复正常待机，允许拖出
            if self._edge_side is not None and self._edge_mode == 'peek' and not self._edge_popped:
                self._exit_dock_to_free()
                self._drag_from_dock = True
            else:
                self._drag_from_dock = False
            self.dragging = True
            self.drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event):
        if self.dragging and (event.buttons() & Qt.LeftButton):
            # ⛔ 2026-11-01 修（Owner 报「拖快了拖到屏幕上方之外就彻底失联」）：
            #   原先是裸 `self.move(globalPos - offset)` —— 没有任何屏幕钳制。
            #   鼠标快速移动时一次采样就能跳到很远，窗口直接被扔出屏幕外；
            #   而窗口是 Qt.Tool（不在任务栏/Alt+Tab）且平时没有托盘图标，
            #   用户就彻底摸不到它了。现在先钳再移。
            _tp = event.globalPosition().toPoint() - self.drag_offset
            _nx, _ny = self._clamp_visible(_tp.x(), _tp.y())
            self.move(_nx, _ny)
            event.accept()

    def mouseReleaseEvent(self, event):
        if self.dragging:
            self.dragging = False
            # 兜底：钳制理论上已经保证可见，但旧版遗留位置 / 拖拽中途拔掉副屏
            # 都可能让窗口落在屏幕外 ⇒ 松手时再查一次，丢就拉回。
            self._rescue_if_lost('drag-release')
            self.base_x, self.base_y = self.x(), self.y()
            self._save_position()
            if self._drag_from_dock:
                # 从贴边拖出：不触发单击说话
                self._drag_from_dock = False
            else:
                self._on_click()
        event.accept()

    def paintEvent(self, event):
        """显式填充透明背景（不调用 super，避免 QWidget 默认绘制 palette 背景色覆盖透明）"""
        p = QPainter(self)
        p.fillRect(self.rect(), Qt.transparent)
        p.end()

    def mouseDoubleClickEvent(self, event):
        # 扒边贴边时双击 → 弹出
        if self._edge_side is not None and self._edge_mode == 'peek' and not self._edge_popped:
            if QApplication.primaryScreen():
                self._popup_from_dock()
                return
        self.say_random()

    # ---------- 托盘 ----------
    def hide_to_tray(self):
        self.hide()
        self._ensure_tray()
        if self.tray:
            msg = f'{CHARACTERS[self.current]["name"]} 已最小化到托盘，双击图标回来。' if getattr(self, 'language', 'zh') != 'en' else f'{CHARACTERS[self.current]["name"]} minimized to tray. Double-click the icon to return.'
            self.tray.showMessage(
                'DeepSeek 桌宠',
                msg,
                QSystemTrayIcon.Information, 2000
            )

    def _ensure_tray(self):
        # 2026-11-01：离屏/显式关闭时不建托盘（见 _tray_allowed 的理由）
        if not self._tray_allowed():
            return None
        if hasattr(self, 'tray') and self.tray is not None:
            return self.tray
        # ⚠ 2026-11-01：构造早期 `self.full_idle` 可能还没准备好。
        #   原写法直接 `self.full_idle.scaled(...)` ⇒ AttributeError 被上层吞掉
        #   ⇒ **托盘根本没建起来** ⇒ 窗口跑到屏幕外就没有任何入口（实测过）。
        #   图标源缺失时用空图标兜底 —— 托盘存在比图标好看重要得多。
        icon = QIcon()
        try:
            _fi = getattr(self, 'full_idle', None)
            if _fi is not None and not _fi.isNull():
                icon = QIcon(_fi.scaled(64, 64, Qt.KeepAspectRatio,
                                        Qt.SmoothTransformation))
        except Exception as _exc:
            _silent_log('_ensure_tray:icon', _exc)
        self.tray = QSystemTrayIcon(icon, self)
        self.tray.setToolTip('DeepSeek 桌宠助手')
        tray_menu = QMenu()
        _is_en = getattr(self, 'language', 'zh') == 'en'
        # 2026-11-01（Owner 报「拖出屏幕后关都没法关」）：托盘是最后的救命入口，
        #   「拉回屏幕」必须单列一项 —— 窗口在屏幕外时，点「显示」也看不到它。
        rescue_act = tray_menu.addAction(
            '🎯 把桌宠拉回屏幕' if not _is_en else '🎯 Bring pet back to screen')
        rescue_act.triggered.connect(lambda *_: self.rescue_pet())
        show_act = tray_menu.addAction('🏠 显示桌宠' if not _is_en else '🏠 Show pet')
        # 角色项由模型档案生成（新增档案即出现，无需改代码）
        for _pk in MODEL_REGISTRY.keys():
            _prof = MODEL_REGISTRY.get(_pk)
            _act = tray_menu.addAction(_prof.display_name if _prof else _pk)
            _act.triggered.connect(lambda checked=False, k=_pk: self.switch_char(k))
        tray_menu.addSeparator()
        quit_act = tray_menu.addAction('✕ 退出' if getattr(self, 'language', 'zh') != 'en' else '✕ Exit')
        show_act.triggered.connect(self.show_pet)
        quit_act.triggered.connect(self.quit_app)
        self.tray.setContextMenu(tray_menu)
        self.tray.activated.connect(self._tray_activated)
        self.tray.show()
        return self.tray

    def _tray_activated(self, reason):
        if reason == QSystemTrayIcon.DoubleClick:
            self.show_pet()

    def rescue_pet(self):
        """把桌宠拉回主屏并显示（托盘菜单 / 全局热键 / 设置按钮都走这里）

        为什么单独做一个对外方法：`_rescue_if_lost` 有「可见率 ≥35% 就不动」的短路，
        而用户**主动**点「拉回屏幕」时应该无条件回主屏中央 —— 他要的就是归位。
        """
        try:
            g = QApplication.primaryScreen().availableGeometry()
            nx = g.left() + (g.width() - self.width()) // 2
            ny = g.top() + (g.height() - self.height()) // 2
            self.move(nx, ny)
            self.base_x, self.base_y = nx, ny
            self._exit_dock_to_free_if_needed()
            self.show()
            self.raise_()
            self.activateWindow()
            self._save_position()
            _silent_log('rescue_pet', RuntimeError('已拉回主屏中央 %s' % ((nx, ny),)))
            return True
        except Exception as _exc:
            _silent_log('rescue_pet', _exc)
            return False

    def _exit_dock_to_free_if_needed(self):
        """若正在贴边，先解除（否则 move 之后 _edge_dock_check 又会把它吸回去）"""
        try:
            if getattr(self, '_edge_side', None) is not None:
                self._exit_dock_to_free()
        except Exception as _exc:
            _silent_log('_exit_dock_to_free_if_needed', _exc)

    def show_pet(self):
        """显示桌宠（托盘/热键入口都会走这里）—— 先确保它在屏幕内再显示"""
        self._rescue_if_lost('show_pet')
        self.show()
        self.raise_()
        self.activateWindow()

    def quit_app(self):
        self._save_position()
        # 2026-11-04：退出前把节流中的加权强制落盘（否则最近几次 bump 丢失）
        try:
            self._maybe_flush_bumps(force=True)
        except Exception as _exc:
            _silent_log('quit_app:flush_bumps', _exc)
        # 2026-11-01：退出前把热键 1/2/3 全部注销，避免残留占用
        for _hid in (1, 2, 3):
            try:
                pl.unregister_hotkey(_hid)
            except Exception as _exc:
                _silent_log('quit_app:unregister_hotkey', _exc)
        QApplication.quit()

    def closeEvent(self, event):
        self.hide_to_tray()
        event.ignore()

    # ---------- 开机自启 ----------
    # ---------- 开机自启（v6.72 批次2：实现收编到 platform_layer）----------
    def is_autostart_enabled(self):
        """启动文件夹里有没有自启快捷方式"""
        return pl.autostart_enabled()

    def toggle_autostart(self):
        """开关开机自启：实现交给平台抽象层，UI 提示留在宿主

        历史 bug：旧实现删完文件后写 `if True: … else: …`，恒真 → 只会关不会开
        （打开自启的代码是死代码）。现在用显式 set(on)，返回新状态。
        """
        on, ok, msg = pl.autostart_toggle()
        if not ok:
            self._notify(f'自启设置失败：{msg}')
            self.say_plain(f'自启设置失败: {msg}', immediate=True)
            return on
        if on:
            self._notify('✅ 开机自启已开启（启动文件夹快捷方式）')
            self.say_plain('已开启开机自启', immediate=True)
        else:
            self._notify('❌ 开机自启已关闭（下次开机需手动启动桌宠）')
            self.say_plain('已关闭开机自启', immediate=True)
        return on

    # ---------- 随机动作 ----------
    # ============ 主动关心系统（v6.18 链式+回访） ============
    @staticmethod
    def _user_idle_minutes():
        """用户空闲分钟数（拆至 care_engine.user_idle_minutes）"""
        return user_idle_minutes()

    def _ai_wakeup_judge(self):
        """链式唤醒判断（网络/解析拆至 care_engine.judge_wakeup，此处组装状态+注入用量记录）"""
        try:
            import datetime as _dt
            now = _dt.datetime.now()
            last_chat = ''
            if self.chat_history_msgs:
                last_chat = (self.chat_history_msgs[-1].get('content') or '')[:80]
            idle = self._user_idle_minutes()
            week = '一二三四五六日'[now.weekday()]
            state = f'现在是{now.strftime("%H:%M")}（周{week}），电脑空闲 {idle:.0f} 分钟'
            if last_chat:
                state += f'，最近对话：{last_chat}'
            # v6.60 批 4：把最近两条「我主动说过的话」也给模型，避免反复说同类内容
            try:
                _cares = [m for m in self.memories.all(self.current)
                          if str(m.get('title', '')).startswith(('主动关心', '提醒', '问候'))]
                if _cares:
                    _recent = '；'.join(str(m.get('detail') or m.get('title'))[:28] for m in _cares[-2:])
                    state += f'，最近我主动说过：{_recent}（换个角度，不要重复）'
            except Exception:
                pass
            return judge_wakeup(
                self._current_api_key(), self._current_model(), state,
                CHARACTERS[self.current]['name'],
                record_cb=self._record_api_usage,
                endpoint=self._current_endpoint(),
                # v6.59：仅在用户显式开启「前台程序感知」时才附带信号（默认 None 不影响原逻辑）
                busy_hint=(pl.busy_hint() if getattr(self, 'foreground_aware', False) else None),
            )
        except Exception:
            return None

    def _wakeup_worker(self):
        """唤醒判断线程：结果决定是否冒泡 + 更新下次唤醒间隔（链式）"""
        interval = None
        try:
            j = self._ai_wakeup_judge()
            if j:
                try:
                    interval = max(10, min(int(j.get('next_minutes', 60)), 360)) * 60
                except Exception:
                    interval = None
                if j.get('act') == 'yes' and j.get('message'):
                    # 2026-10-31：把模型给的情绪带上（白名单校验在包装函数里）。
                    #   不带的话 _display_wakeup 解析出 None ⇒ 回忆里 emotion 恒空。
                    self.wakeup_signal.emit(self._wrap_wakeup_with_emotion(
                        j['message'].strip(), j.get('emotion')))
        finally:
            if interval is None:
                interval = random.uniform(480, 1200)
            self._active_chat_next = time.time() + interval

    def _wrap_wakeup_with_emotion(self, message, emotion):
        """把唤醒消息和情绪拼成 `[emotion:xxx] 正文`（2026-10-31）

        为什么用拼标签而不是改信号签名：`_display_wakeup` 本来就会
        `_strip_emotion_tag()` 把标签剥掉并解析，复用现成路径最省改动，
        也不会影响 wakeup_signal 的其他连接方。

        ⛔ 白名单：只接受 EMOTION_STATE_MAP 里的词。模型给了别的词就丢弃 ——
           不能让「开心的」「joyful」这种写进回忆，那会让 emotion 字段变成垃圾场。
        """
        emo = str(emotion or '').strip().lower()
        body = str(message or '')
        if not emo or emo not in self.EMOTION_STATE_MAP:
            if emo:
                _silent_log('_wrap_wakeup:bad_emotion',
                            ValueError('非法情绪词 %r（已丢弃）' % emo))
            return body
        return '[emotion:%s] %s' % (emo, body)

    def _display_wakeup(self, msg):
        """主线程槽：主动关心以浮动气泡显示，不写入对话历史（v6.19 不再污染聊天记录）"""
        if not msg:
            return
        display, emotion = self._strip_emotion_tag(msg)
        if emotion:
            self._apply_emotion(emotion)
        # v6.60 批 3：主动关心走独立「关心气泡」（左侧色条 + 可点开接话 + 入回忆日志）
        # v3.2（2026-10-31，评审-155 §4.3 指出）：这里**已经把 emotion 解析出来了**，
        #   原先只把 display 传给 say_care ⇒ 回忆里 emotion 永远是空串，
        #   而真实库实测 200 条 event 全部 emotion='' 正是这个原因。
        #   say_care 的文本里没有 [emotion:] 标签时，用这个解析结果兜底。
        self.say_care(display, kind='care', emotion_hint=emotion)
        self._care_mark()   # v6.60 批 4：计入冷却与每日上限

    def _ai_followup(self, topic):
        """回访机制（消息生成拆至 care_engine.followup_message，此处组装状态+发信号）"""
        def work():
            try:
                import datetime as _dt
                now = _dt.datetime.now()
                idle = self._user_idle_minutes()
                last_chat = ''
                if self.chat_history_msgs:
                    last_chat = (self.chat_history_msgs[-1].get('content') or '')[:60]
                week = '一二三四五六日'[now.weekday()]
                state = f'现在是{now.strftime("%H:%M")}（周{week}），用户已空闲 {idle:.0f} 分钟'
                if last_chat:
                    state += f'，最近对话：{last_chat}'
                msg = followup_message(
                    self._current_api_key(), self._current_model(), state, topic,
                    CHARACTERS[self.current]['name'],
                    record_cb=self._record_api_usage,
                    endpoint=self._current_endpoint(),
                )
                if msg:
                    self.wakeup_signal.emit(msg)
            except Exception:
                pass
        import threading
        threading.Thread(target=work, daemon=True).start()

    # ---- v6.60 批 4：关心的节流 / 场景触发 / 措辞多样化 ----
    CARE_COOLDOWN_MIN = 20           # 两次主动关心最短间隔（分钟）
    CARE_DAILY_MAX = 8               # 每日上限（次）
    CARE_SCENE_WINDOW = (30, 300)    # 「休息间隙」判定窗口（秒）

    def _is_night(self, hour=None):
        """深夜静默（23:00–8:00）——与链式判断提示词里的规则一致，改为硬约束"""
        h = datetime.datetime.now().hour if hour is None else int(hour)
        return h >= 23 or h < 8

    def _care_allowed(self):
        """三重节流：深夜静默 / 冷却 / 每日上限。返回 (是否允许, 原因)"""
        if self._is_night():
            return False, '深夜静默'
        if time.time() - getattr(self, '_care_last_at', 0) < self.CARE_COOLDOWN_MIN * 60:
            return False, '冷却中（%d 分钟内已关心过）' % self.CARE_COOLDOWN_MIN
        day = datetime.datetime.now().strftime('%Y-%m-%d')
        st = getattr(self, '_care_today', None)
        if not st or st.get('date') != day:
            st = {'date': day, 'n': 0}
            self._care_today = st
        if int(st.get('n', 0)) >= self.CARE_DAILY_MAX:
            return False, '已达当日上限 %d 次' % self.CARE_DAILY_MAX
        return True, ''

    def _care_mark(self):
        """记一次关心（冷却与每日上限用）。注：内存计数，重启会重置（不写用户 config）"""
        self._care_last_at = time.time()
        day = datetime.datetime.now().strftime('%Y-%m-%d')
        st = getattr(self, '_care_today', None)
        if not st or st.get('date') != day:
            st = {'date': day, 'n': 0}
        st['n'] = int(st.get('n', 0)) + 1
        self._care_today = st

    def _note_foreground(self, proc):
        """采样前台程序类别（仅前台感知开启时调用）——用于「休息间隙」场景触发"""
        try:
            cat = pl.foreground_categorize(proc) or 'other'
        except Exception:
            return
        prev = getattr(self, '_fg_cat', '')
        if cat == prev:
            return
        self._fg_cat = cat
        if prev in ('code', 'office', 'meeting', 'game', 'video') and cat in ('browser', 'terminal', 'other'):
            self._fg_break_at = time.time()   # 从专注切到不表态 → 视为休息间隙
            self._scene_used = False

    def _scene_ready(self):
        """休息间隙是否可用于提前关心（窗口 30–300 秒内、本次间隙未用过）"""
        if not getattr(self, 'foreground_aware', False):
            return False
        if getattr(self, '_scene_used', True):
            return False
        lo, hi = self.CARE_SCENE_WINDOW
        return lo <= (time.time() - getattr(self, '_fg_break_at', 0)) <= hi

    def _pick_care_line(self, kind='care'):
        """兜底关心措辞：从措辞库取一句，且与上一条不重复（v6.60 批 4）"""
        lang = 'en' if getattr(self, 'language', 'zh') == 'en' else 'zh'
        line = care_engine.pick_fallback(lang, kind, getattr(self, '_last_care_line', ''))
        if line:
            self._last_care_line = line
        return line

    # ---- v6.61：扒边探头（可选开关 + 看门狗兜底） ----
    # 背景：v6.60 批 3 把「探头」写在 _check_active_chat 开头，导致节流不通过的轮次
    #      也先把窗口弹出来、随后直接 return —— 没有气泡就永远不会走收回路径，
    #      桌宠停在全尺寸弹出态（用户反馈「缩回一会儿又自己弹出来」）。
    # 现在：① 探头挪到「确认要说话」之后；② 探头只在本开关开启时发生；
    #      ③ 探头即挂看门狗，超时未说话强制收回。
    PROBE_WATCHDOG_MS = 60000        # 探头后若这么久还没说出话 → 强制收回

    def set_dock_probe(self, on):
        """设置「扒边时弹出来说」开关（落盘 + 热加载）"""
        self.dock_probe = bool(on)
        self._save_cfg_value('dock_probe', self.dock_probe)
        self._notify('扒边探头：%s' % ('已开启（说关心时整个人弹出）' if self.dock_probe
                                       else '已关闭（只冒气泡，不弹人）'))

    def toggle_dock_probe(self):
        self.set_dock_probe(not bool(getattr(self, 'dock_probe', False)))

    def _probe_from_dock(self):
        """扒边探头（v6.61）：仅「扒边 + 未弹出 + 开关开启」时把窗口弹出来。

        返回是否已探头。开关关闭时不弹人 —— 关心气泡照旧显示在扒边窗口里
        （_place_bubble 按窗口实际宽度夹过，长句不会被硬裁）。
        """
        docked = (self._edge_side is not None and self._edge_mode == 'peek'
                  and not self._edge_popped)
        if not docked or not bool(getattr(self, 'dock_probe', False)):
            return False
        try:
            self._popup_from_dock()
            self._dock_rehide = True
            self._probe_timer.start(self.PROBE_WATCHDOG_MS)
            log.info('扒边探头：弹出说话（%d 秒内无消息将自动收回）', self.PROBE_WATCHDOG_MS // 1000)
            return True
        except Exception as e:
            log.debug('扒边探头失败，本轮改为只冒气泡：%s', e)
            return False

    def _rehide_after_probe(self):
        """探头后收回扒边（v6.61：收回路径收敛，_hide_bubble 与看门狗共用）"""
        self._dock_rehide = False
        try:
            self._probe_timer.stop()
        except Exception:
            pass
        if self._edge_side is None:
            return
        try:
            self._enter_dock(self._edge_side, self._popup_y)
            log.info('扒边探头：已缩回扒边')
        except Exception as e:
            log.debug('探头收回失败：%s', e)

    def _probe_watchdog(self):
        """探头看门狗（v6.61）：到点仍没说出话（收回标记还在）→ 强制收回

        覆盖「AI 判定这次不说话 / 线程异常 / 文本为空」等拿不到气泡的分支。
        """
        if not getattr(self, '_dock_rehide', False):
            return
        log.info('扒边探头：超时未说话，自动收回')
        self._rehide_after_probe()

    def _check_active_chat(self):
        """主动关心检查（v6.60 批 4；v6.61 修正探头顺序并加看门狗）

        触发：① 到点（链式唤醒给的间隔）；② 场景触发——前台程序从「专注」切到浏览器/桌面，
              在 30–300 秒窗口内视为休息间隙（仅开启前台感知时生效）。
        节流：深夜静默 / 冷却 20 分钟 / 每日上限 8 次；未通过则顺延并记 debug 日志。
        扒边：v6.61 起「先判断要不要说话，再决定探头」——节流不通过的轮次不再碰窗口几何；
              探头只在「扒边探头」开关开启时发生，关闭时只在边上冒气泡（见 _probe_from_dock）。
        """
        if not self.active_chat_enabled or self.sleeping:
            return
        now = time.time()
        if getattr(self, 'foreground_aware', False):
            self._note_foreground(pl.foreground_process())
        scene = self._scene_ready()
        if now < self._active_chat_next and not scene:
            return
        ok, why = self._care_allowed()
        if not ok:
            log.debug('本次关心跳过：%s', why)
            if now >= self._active_chat_next:
                self._active_chat_next = now + 300   # 节流中：5 分钟后再看
            return
        if scene:
            self._scene_used = True
            log.info('场景触发：检测到休息间隙（前台类别 %s）', getattr(self, '_fg_cat', '?'))
        # v6.61：到这里才确认「这一轮真的要说话」→ 此刻才考虑探头
        # （原先探头写在函数开头：节流不通过时弹出了却无话可说，且永远不会收回）
        self._probe_from_dock()
        if self.ai_enabled:
            import threading
            threading.Thread(target=self._wakeup_worker, daemon=True).start()
        else:
            # AI 不可用：兜底措辞（v6.60 批 4：从措辞库取，且不与上一条重复）
            line = self._pick_care_line('rest')
            if line:
                self.say_care(line, kind='care')
                self._care_mark()
            self._active_chat_next = now + random.uniform(480, 1200)

    def toggle_active_chat(self):
        """开关主动关心（链式+回访，AI 自主调度唤醒）"""
        self.active_chat_enabled = not self.active_chat_enabled
        self._save_cfg_value('active_chat', self.active_chat_enabled)
        state = '已开启' if self.active_chat_enabled else '已关闭'
        mode = 'AI 智能判断（链式唤醒+回访）' if self.active_chat_enabled else ''
        self._notify(f'主动关心{state}{mode}')
        self.say_plain(f'主动关心{state}', immediate=True)

    def _run_plugin_menu(self, command):
        """执行 menu 类插件的菜单命令（v6.22，结果用气泡提示不污染对话）"""
        result = self.plugin_mgr.handle_menu(command)
        if result:
            self.say_plain(str(result), immediate=True)

    def _chat_with_ai(self):
        """聚焦聊天输入框"""
        if not self.ai_enabled:
            self._append_chat('桌宠', '还没配置 AI 呢！在 config.json 里加 deepseek_api_key 就能和我聊天了')
            return
        self.chat_input.setFocus()

    # ---------- 随机动作定时器（2026-10-31，评审-237 Owner 需求） ----------
    #: 演动作的时机（Owner 2026-10-31：「给他做成一个可选项吧，就选择什么时候随机演动作」）
    #:   always  一直在演（**默认**）—— 面板开着也演
    #:   hidden  只在聊天面板收起时演（上一版的行为）
    #:   off     关闭
    #:
    #: 为什么默认改成 always（实测依据，不是口味）：
    #:   面板展开 → 窗口 440x560，立绘区 (90,0,260,320)，聊天面板 (10,320,420,240)
    #:   面板收起 → 窗口 440x340，立绘区 (90,0,260,340)
    #:   气泡     → y=6，高约 35
    #:   ⇒ 立绘、气泡、聊天面板**三者互不重叠**，面板开着时演动作完全看得见。
    #:   Owner 的原话场景：随机动作冒气泡 → 他去展开面板 → 结果只剩待机图。
    RANDOM_ACTION_MODES = ('always', 'hidden', 'off')
    #: 档位的中文说明（设置界面与聊天提示共用，避免两处文案漂移）
    _MODE_LABELS = {
        'always': '一直演（面板开着也演）',
        'hidden': '只在聊天面板收起时演',
        'off': '关闭',
    }
    RANDOM_ACTION_DEFAULT = 'always'

    @staticmethod
    def _normalize_random_action_mode(value):
        """把配置值规整成合法档位；不认识的值回落默认（不抛、不静默变成别的档）。

        ⚠ 不做旧 bool 字段 random_action_when_hidden 的兼容：
          那个键 2026-10-31 21:20 引入、22:30 改名，只活约 1 小时；
          实测 config.json 里从未出现，也没有默认配置模板会写它
          ⇒ 没有真实配置需要迁移。
          为它保留分支的代价是：一条死配置 ＋ 一段零调用代码
          （见 评审-298 §4.6 对「写了却零调用」的定性）。
        """
        s = str(value or '').strip().lower()
        return s if s in PetWidget.RANDOM_ACTION_MODES else PetWidget.RANDOM_ACTION_DEFAULT

    #: 触发间隔区间（毫秒）。下限 40s：太密会显得抽筋；
    #: 上限 150s：太长的话一天看不到几次，Owner 就体会不到。
    RANDOM_ACTION_MIN_MS = 40_000
    RANDOM_ACTION_MAX_MS = 150_000

    # ---------- 运行中追加消息（「引导」）----------
    #: 口径照 AutoClaw 实测（评审-309）：设置里叫「运行中追加消息」，两档
    #:   queue = 等这一轮结束后再处理
    #:   guide = 立即并入当前任务（⛔ 不中断正在进行的模型请求）
    FOLLOW_UP_MODES = ('queue', 'guide')
    FOLLOW_UP_DEFAULT = 'queue'

    #: 档位说明（设置界面与聊天提示共用，避免两处文案漂移）
    _FOLLOW_UP_LABELS = {
        'queue': '排队（等这一轮结束后再处理）',
        'guide': '引导（立即并入当前任务，不打断模型）',
    }

    @staticmethod
    def _normalize_follow_up_mode(value):
        """把配置值规整成合法档位；不认识的值回落默认（不抛、不悄悄变成别的档）"""
        s = str(value or '').strip().lower()
        return s if s in PetWidget.FOLLOW_UP_MODES else PetWidget.FOLLOW_UP_DEFAULT

    def _next_random_action_ms(self):
        """下一个触发间隔（随机）—— 用固定节拍看着像机器，必须随机"""
        import random as _r
        return _r.randint(self.RANDOM_ACTION_MIN_MS, self.RANDOM_ACTION_MAX_MS)

    def _start_random_action_timer(self):
        """启动（或重启）随机动作定时器。重复调用不会叠加 —— QTimer 是单实例"""
        try:
            if getattr(self, 'random_action_when', self.RANDOM_ACTION_DEFAULT) == 'off':
                # ⛔ 只 return 不够：之前排好的那一枪还在跑，会照常触发一次。
                #   关掉就得真停 —— 这也是「把开关做成 bool 但只在启动时判一次」的通病。
                self._random_action_timer.stop()
                return
            self._random_action_timer.start(self._next_random_action_ms())
        except Exception as _exc:
            _silent_log('_start_random_action_timer', _exc)

    def _random_action_tick(self):
        """到点判定：该不该演一个动作。不该就静默等下轮。

        不该演的情形（每条都有理由，不是拍脑袋）：
            档位是 off          —— 主人在设置里关了
            档位是 hidden 且面板开着 —— 这是「仅收起时演」的定义
            sleep(睡眠)         —— 睡着还翻身不自然
            _edge_side 非空     —— 贴边时立绘已换成 peek 图，演动作会打架；
                                   而且用户只看到气泡没看到动作，体验更差
            _ai_busy            —— AI 正在说话，别抢它的表情
            气泡可见            —— 动作图会被气泡压住/换走

        ⚠ 2026-10-31 口径变更：原先「面板开着就不演」是硬约束，
          Owner 追加需求后它只是 hidden 档的定义。默认档 always 下
          面板开着照演（实测立绘/气泡/聊天面板三者互不重叠，看得见）。
        然后无论演没演，都排下一次（否则一次被挡就永远停摆）。
        """
        try:
            mode = getattr(self, 'random_action_when', self.RANDOM_ACTION_DEFAULT)
            if mode == 'off':
                return
            ok = True
            try:
                # ⚠ 用 isHidden() 不用 isVisible()：isVisible() 在父窗口未显示时
                #   恒为 False（Qt 语义），会把「面板开着」误判成「已隐藏」。
                # hidden 档才要求面板收起；always 档不关心面板状态。
                if mode == 'hidden' and not self.chat_panel.isHidden():
                    ok = False
            except Exception as _exc:
                # 读不到面板状态时：hidden 档按「在显示」处理（宁可不演，别在正聊天时抢动作）；
                # always 档本来就无所谓，照演。
                _silent_log('_random_action_tick:panel_state', _exc)
                if mode == 'hidden':
                    ok = False
            if getattr(self, 'sleeping', False):
                ok = False
            # ⛔ 2026-11-01 修：这里原先判 `_edge_docked`，但那个属性全仓
            #   只有初始化，**没有任何代码把它设成 True** ⇒ 判断永远不生效，
            #   贴边时照样演动作（Owner 实测：「贴边还弹气泡，拖出来却是待机图」）。
            #   贴边的真实标志是 `_edge_side`（由 _enter_dock 设置）。
            #   贴边时立绘已换成 peek 图，演动作会打架，而且用户只看到气泡没看到动作 —— 干脆不演。
            if getattr(self, '_edge_side', None) is not None:
                ok = False
            if getattr(self, '_ai_busy', False):
                ok = False
            try:
                if self.bubble is not None and not self.bubble.isHidden():
                    ok = False
            except Exception as _exc:
                # 气泡状态读不到不致命：继续按其他条件判断
                _silent_log('_random_action_tick:bubble_state', _exc)
            if ok:
                self.random_action()        # 复用现有实现，不另写一套
        except Exception as _exc:
            _silent_log('_random_action_tick', _exc)
        finally:
            self._start_random_action_timer()

    def random_action(self):
        """随机做一个动作（说话/思考/场景动作），保证与上次不重复"""
        import random as rnd
        candidates = ['say', 'think'] + list(SCENE_ACTIONS.keys())
        last = getattr(self, '_last_random', None)
        if last in candidates and len(candidates) > 1:
            candidates.remove(last)
        pick = rnd.choice(candidates)
        self._last_random = pick
        if pick == 'say':
            self.say_random()
        elif pick == 'think':
            self.do_thinking()
        else:
            self.play_scene(pick)

    # ---------- 好感度关系面板（v6.30） ----------
    def _open_relation(self):
        if getattr(self, '_relation_dialog', None) is not None:
            try:
                self._relation_dialog.close()
            except Exception:
                pass
        self._relation_dialog = RelationDialog(
            self.affection, self.current, CHARACTERS[self.current]['name'])
        self._relation_dialog.show()

    # ---------- 好感度 Phase2 交互（v6.30） ----------
    def _handle_affection(self, result, role=None):
        """好感度事件结果统一处理：里程碑自动记录回忆 + 头顶提示"""
        if not result or result.get('blocked'):
            return
        role = role or self.current
        notes = []
        if result.get('leveled_up'):
            notes.append(f'等级提升到 Lv.{result["new_level"]}')
        if result.get('stage_changed'):
            notes.append(f'关系进入「{result["new_stage"]}」阶段')
        for t in result.get('unlocked_titles') or []:
            notes.append(f'获得称号「{t}」')
        if notes:
            try:
                self.memories.add(role, 'milestone', '；'.join(notes),
                                  affection_at=self.affection.snapshot(role)['affection'])
            except Exception:
                pass
            self._show_pet_bubble('、'.join(notes) + '！', 4)

    def _show_pet_bubble(self, text, secs=3):
        """角色头顶提示气泡（复用 CostBubble 动画）

        v6.61：① 说话/关心气泡也贴在窗口顶部 y≈6，若它正在显示，把本气泡下移，
        不再叠在一起；② 先静止再渐隐（hold），否则渐变全程扫过、根本读不清。
        """
        try:
            b = CostBubble(self, text, self._tk('ui_green'))
            x = max(8, self.width() // 2 - len(text) * 6)
            y = 8
            try:
                speaking = bool(getattr(self, '_speak_busy', False)) or self.bubble.isVisible()
                if speaking and self.bubble.height() > 0:
                    y = min(max(8, self.height() - 44),
                            self.bubble.y() + self.bubble.height() + 6)
            except Exception:
                pass
            b.show_bubble(x, y, duration=secs * 1000, hold_ms=max(1200, int(secs * 500)))
        except Exception:
            pass

    def _on_cost_bubble(self, cost):
        """API 费用提示（v6.30 浮动气泡 → v6.61 底部状态条）

        使用者反馈（2026-09-19）：浮动气泡固定在窗口顶部 y=8，**与说话气泡重叠**；
        且 1.4 秒全程渐隐，金额看不清。现改走底部状态条通道（系统提示通道）：
        位置不冲突、停留 6 秒、并带上今日累计，信息更完整。
        """
        try:
            today = getattr(self.api_stats, 'today', {}) or {}
            bal = ''
            try:
                bal = self.api_stats.balance_text()   # v6.61：有缓存则附上余额
            except Exception:
                bal = ''
            msg = '本次 −¥%.4f · 今日 ¥%.4f / %d 次%s' % (
                float(cost or 0), float(today.get('cost') or 0), int(today.get('count') or 0),
                (' · 余额 ' + bal) if bal else '')
            self._notify(msg, ms=self.COST_NOTIFY_MS)
        except Exception as e:
            log.debug('费用提示失败：%s', e)

    # ---- v6.61：余额查询（手动 / 对话后静默刷新 / 低余额提醒） ----
    BALANCE_LOW_DEFAULT = 5.0        # 低余额提醒阈值（元），可在设置里手改
    BALANCE_NOTIFY_MS = 8000         # 余额类提示停留时长
    # v3.1：余额盯梢（别处花费）
    BALANCE_WATCH_START_MS = 180000   # 启动后 3 分钟才首次盯梢（不和开机动作抢）
    BALANCE_WATCH_MIN = 0.01          # 别处花费低于 1 分钱不报（采样噪声）
    # ⚠ 2026-10-24 实测修正：原为 300，与查询间隔（5 分钟 = 300 秒）**相等**
    #   ⇒ 两次盯梢间隔恰好 299~300 秒，`elapsed < 300` 随机成立
    #   ⇒ 约一半的「别处花费」被自己的防刷屏间隔吃掉（18:27:05 丢了一次 ¥0.08）
    #   降到 120：远小于查询间隔（正常轮询不再被挡），仍能挡住「手动查询 + 定时器撞车」
    BALANCE_WATCH_GAP = 120           # 两条「别处花费」气泡最小间隔（秒）
    BALANCE_WATCH_MAX_WINDOW = 3600   # 快照超过 1 小时 → 不归因（窗口太长，报了也没意义）

    def set_balance_low(self, value):
        """设置低余额提醒阈值（元）；0 表示关闭提醒"""
        try:
            val = max(0.0, min(float(value), 100000.0))
        except Exception:
            return False
        self.balance_low_threshold = val
        self._save_cfg_value('balance_low_threshold', val)
        self._notify('低余额提醒：%s' % ('已关闭' if val <= 0 else '低于 ¥%.2f 时提醒' % val))
        return True

    BALANCE_BASE = 'https://api.deepseek.com'

    def _balance_target(self):
        """余额该查哪个账户（D11-4，2026-10-21）

        不再跟随当前模型档案：余额是 DeepSeek 账户的属性，与当前用
        flash / pro / kimi / 中转 无关。原先跟随档案会导致切到中转时
        查到「中转站自己的余额」，数字与后台对不上（Owner 实测）。

        返回 (key, base, note)：note 为空表示当前档案本来就是 DeepSeek。
        config.balance_base_url 可覆盖 base（中转用户自己填官方地址）。
        """
        try:
            key = self._api_key_for_field('deepseek_api_key')
        except Exception as _exc:
            _silent_log('_balance_target:key', _exc)
            key = getattr(self, 'ai_key', '') or ''
        base = self.BALANCE_BASE
        try:
            override = str((getattr(self, '_cfg', None) or {}).get('balance_base_url') or '').strip()
            if override:
                base = override
        except Exception as _exc:
            # 配置读不出来就退回官方地址；这一条必须落痕（静默护栏的判据：不许 except-pass）
            _silent_log('_balance_target:override', _exc)
        note = ''
        try:
            cur_base = str(self._current_endpoint() or '')
            if cur_base and 'api.deepseek.com' not in cur_base:
                host = cur_base.split('//')[-1].split('/')[0]
                note = '当前模型走的是 %s，余额查的是 DeepSeek 账户' % host
        except Exception as _exc:
            _silent_log('_balance_target:note', _exc)
            note = ''
        return key, base, note

    def _query_balance_async(self, manual=True):
        """后台查询余额（不阻塞 UI）；结果经 balance_signal 回主线程

        manual=False（对话后自动）时全程静默：不弹状态条，失败也不打扰。
        D11-4：改用 _balance_target()，固定查 DeepSeek 账户（见该函数注释）。
        """
        if getattr(self, '_balance_busy', False):
            return False
        try:
            key, base, note = self._balance_target()
        except Exception as _exc:
            _silent_log('_query_balance_async:target', _exc)
            key, base, note = getattr(self, 'ai_key', ''), self.BALANCE_BASE, ''
        if not key:
            if manual:
                self._notify('余额：未配置 API Key', ms=self.COST_NOTIFY_MS)
            return False
        self._balance_target_note = note
        self._balance_busy = True

        def work():
            try:
                info = ApiStats.query_balance(key, base)
            except Exception as e:
                info = {'ok': False, 'error': str(e)[:120]}
            info = dict(info)
            info['_manual'] = bool(manual)
            try:
                self.balance_signal.emit(info)
            except Exception:
                pass
        import threading
        threading.Thread(target=work, daemon=True).start()
        return True

    def _on_balance_result(self, info):
        """余额查询结果回主线程（v6.61）：缓存 + 提示 + 低余额提醒"""
        info = dict(info or {})
        manual = bool(info.pop('_manual', False))
        self._balance_busy = False
        # v3.1：**覆盖前**先存旧快照（盯梢要算「这期间余额掉了多少」）
        prev = None
        try:
            prev = dict(self.api_stats.balance or {})
        except Exception as _exc:
            _silent_log('_on_balance_result:prev', _exc)
        try:
            self.api_stats.set_balance(info if info.get('ok') else None)
        except Exception as e:
            log.debug('余额缓存写入失败：%s', e)
        if info.get('ok'):
            txt = ''
            try:
                txt = self.api_stats.balance_text(True)
            except Exception:
                txt = ''
            log.info('余额查询成功：%s', txt)
            if manual:
                _note = str(getattr(self, '_balance_target_note', '') or '')
                self._notify('💰 余额 %s%s' % (txt or '—', ('；' + _note) if _note else ''),
                             ms=self.BALANCE_NOTIFY_MS)
            self._report_other_spend(prev, info)   # v3.1：别处花费（不进对话历史）
            self._maybe_low_balance_alert(info)
        else:
            log.debug('余额查询失败：%s', info.get('error'))
            if manual:
                self._notify('余额查询失败：%s' % (info.get('error') or '未知错误'),
                             ms=self.COST_NOTIFY_MS)

    # ---- v3.1：余额盯梢（别处花费） ----

    def _set_balance_watch_minutes(self, minutes):
        """设置余额盯梢间隔（分钟，夹 1~60）并立即重排定时器

        2026-10-28（Owner「给它加个设置项吧」）：
        这个键原本是**死配置** —— `_load_ai_config` 读它（夹 1~60、默认 5），
        但 `settings_ui.py` 零命中、`config.json` 无此键 ⇒ 用户改不了。
        而日志那句「每 %d 分钟查一次（balance_watch=false 可关）」只提开关不提间隔，
        更容易让人以为间隔也能调。
        """
        try:
            val = max(1, min(60, int(minutes)))
        except Exception as _exc:
            _silent_log('_set_balance_watch_minutes.parse', _exc)
            return int(getattr(self, 'balance_watch_minutes', 5) or 5)
        self.balance_watch_minutes = val
        try:
            self._save_cfg_value('balance_watch_minutes', val)
        except Exception as _exc:
            _silent_log('_set_balance_watch_minutes.save', _exc)
        # 立即生效：把已有的周期定时器按新间隔重设（未启动时 timer 未 start，无副作用）
        try:
            tmr = getattr(self, 'balance_watch_timer', None)
            if tmr is not None and tmr.isActive():
                tmr.start(max(60000, val * 60000))
        except Exception as _exc:
            _silent_log('_set_balance_watch_minutes.apply', _exc)
        return val

    def _balance_watch_arm(self):
        """启动盯梢（间隔取自 config；加载时已夹到 1~60 分钟）"""
        try:
            mins = int(getattr(self, 'balance_watch_minutes', 5) or 5)
            self.balance_watch_timer.start(max(60000, mins * 60000))
            log.info('余额盯梢已启动：每 %d 分钟查一次'
                     '（间隔可在 设置→用量与计费 调；balance_watch=false 可关）', mins)
        except Exception as e:
            log.debug('余额盯梢启动失败：%s', e)

    def _balance_watch_tick(self):
        """定时查余额（**不看自己有没有调用过**）→ 别处花钱也能被发现

        旧机制只在「自己调用完 + 缓存过期」时才查 → 别的程序花钱时永远发现不了。
        """
        if not getattr(self, 'balance_watch', False):
            return
        if getattr(self, '_balance_busy', False):
            return
        self._query_balance_async(manual=False)

    def toggle_balance_watch(self):
        """开关「别处花费提醒」（右键 📈 API 用量 → 别处花费提醒）"""
        self.balance_watch = not getattr(self, 'balance_watch', False)
        try:
            self._save_cfg_value('balance_watch', self.balance_watch)
        except Exception as e:
            log.debug('余额盯梢开关保存失败：%s', e)
        if self.balance_watch:
            self._notify('别处花费提醒：已开启（每 %d 分钟查一次余额）'
                         % int(getattr(self, 'balance_watch_minutes', 5) or 5),
                         ms=self.BALANCE_NOTIFY_MS)
        else:
            self._notify('别处花费提醒：已关闭', ms=self.BALANCE_NOTIFY_MS)

    def _own_cost_since(self, since_at):
        """本机（桌宠自己）从 since_at 到现在的花费；None = 无法归因（不编数字）"""
        try:
            import datetime as _dt
            since = _dt.datetime.strptime(str(since_at), '%Y-%m-%d %H:%M:%S')
        except Exception as _exc:
            _silent_log('_own_cost_since:since', _exc)
            return None
        try:
            with self.api_stats.lock:
                calls = list(self.api_stats.calls)
        except Exception as _exc:
            _silent_log('_own_cost_since:calls', _exc)
            return None
        total = 0.0
        for c in calls:
            try:
                t = _dt.datetime.strptime(str(c.get('time')), '%Y-%m-%d %H:%M:%S')
            except Exception as _exc:
                _silent_log('_own_cost_since:entry', _exc)
                continue
            if t >= since:
                total += float(c.get('cost') or 0)
        return total

    def _report_other_spend(self, prev, info):
        """余额盯梢：**别处**用同一个账户花了钱 → 冒一个关心气泡（不进对话历史）

        口径：别处花费 ≈ 余额差 − 本机这段时间的记录花费
        - 差额 ≤ 0（充值 / 没变化）→ 不报
        - 扣掉本机后 < BALANCE_WATCH_MIN（1 分）→ 不报（采样噪声）
        - 旧快照超过 BALANCE_WATCH_MAX_WINDOW → 不归因
        局限（接口层面，改不了）：只有账户总额，**没有按应用分项**
        → 只能说「别处用了约 ¥X」，说不出「是哪个软件」。
        """
        try:
            if not getattr(self, 'balance_watch', False):
                return
            new_total = info.get('total')
            if new_total is None:
                return
            import datetime as _dt
            # v3.1c（评审-107 §2）：基线 = **上次已结清**的点，与显示缓存解耦。
            #   旧实现直接拿 prev（上一次查询）当基线，而 _on_balance_result 已经
            #   先 set_balance 推进了缓存 ⇒ 任何 early-return 都让这段差额**永久丢失**
            #   （小额高频：每次 ¥0.004，一小时 ¥0.048 永远不报）。
            #   现在被挡下时不推进基线 → 差额自然累计到下一次。
            base_at = getattr(self, '_bw_base_at', None)
            base_total = getattr(self, '_bw_base_total', None)
            if base_at is None or base_total is None:
                # 首次：用调用方给的旧快照当基线（测试与真机同一入口）
                if not isinstance(prev, dict) or not prev.get('at') or prev.get('total') is None:
                    return
                try:
                    base_at = _dt.datetime.strptime(str(prev.get('at')), '%Y-%m-%d %H:%M:%S')
                except Exception as _exc:
                    _silent_log('_report_other_spend:prev_at', _exc)
                    return
                base_total = float(prev.get('total'))
            now = _dt.datetime.now()
            # 余额上升（充值 / 回冲）→ 重置基线，不报
            # ⚠（评审-108 §3.1）接口只给余额快照、不给交易流水，
            #   **同窗口内既有充值又有消费时无法分离** —— 这段消费会被吞。
            #   无解，但必须留痕：与「窗口超限」那条对齐（同为放弃归因，
            #   不能一条留 log、一条静默，自己内部就不一致）。
            if float(new_total) > float(base_total):
                log.info('余额盯梢：检测到余额上升（¥%.4f → ¥%.4f），重置基线；'
                         '若该窗口内同时有消费，此段不归因（接口无流水，无法分离）',
                         float(base_total), float(new_total))
                self._bw_settle(now, new_total)
                return
            # 窗口过长 → 重置（说不清是谁花的，宁可不说，也不编）
            if (now - base_at).total_seconds() > self.BALANCE_WATCH_MAX_WINDOW:
                log.info('余额盯梢：窗口已超 %d 秒，重置基线（这段不归因）',
                         int(self.BALANCE_WATCH_MAX_WINDOW))
                self._bw_settle(now, new_total)
                return
            diff = float(base_total) - float(new_total)
            if diff <= 0:
                return                       # 没变化：**不推进基线**
            own = self._own_cost_since(base_at.strftime('%Y-%m-%d %H:%M:%S'))
            if own is None:
                return                       # 无法归因 → 不编数字，也不推进（下次再试）
            other = diff - own
            if other < self.BALANCE_WATCH_MIN:
                return                       # 不足 1 分：**不推进基线** → 累计
            if (time.time() - float(getattr(self, '_balance_watch_last', 0) or 0)) < self.BALANCE_WATCH_GAP:
                return                       # 防刷屏：**不推进基线** → 累计
            # —— 到这里才真正上报并结清 ——
            self._balance_watch_last = time.time()
            self._bw_settle(now, new_total)
            log.info('余额盯梢：别处花费约 ¥%.4f（余额差 ¥%.4f − 本机 ¥%.4f，%s → %s）',
                     other, diff, own, base_at.strftime('%H:%M'), now.strftime('%H:%M'))
            # 余额一并带上：否则「报了花费、余额一位没动」会让人以为没生效
            # （余额接口只有 2 位小数 —— 实测 /user/balance 返回 "11.97"，
            #   所以这里按源精度显示 2 位，不做假的 3 位精度）
            _bal = ''
            try:
                _bal = self.api_stats.balance_text()
            except Exception as _exc:
                _silent_log('_report_other_spend:balance_text', _exc)
            # 金额保持 4 位（Owner 2026-10-24 明确要求「小数只有两位」要改）；
            # 余额按接口源精度 2 位（实测 /user/balance 返回 "11.97"）
            self.say_care('别处用了约 ¥%.4f（%s → %s）%s'
                          % (other, base_at.strftime('%H:%M'), now.strftime('%H:%M'),
                             ('，余额 ' + _bal) if _bal else ''),
                          kind='care', mark_purpose=False)
        except Exception as _exc:
            _silent_log('_report_other_spend', _exc)

    def _bw_settle(self, at, total):
        """结清基线：只有「已上报」或「必须重置」时才调（v3.1c）"""
        self._bw_base_at = at
        self._bw_base_total = float(total)

    def _maybe_low_balance_alert(self, info):
        """余额低于阈值提醒一次（每天最多一次）；阈值可在设置里手改"""
        try:
            thr = float(getattr(self, 'balance_low_threshold', self.BALANCE_LOW_DEFAULT) or 0)
            total = info.get('total')
            if thr <= 0 or total is None or float(total) >= thr:
                return
            today = datetime.datetime.now().strftime('%Y-%m-%d')
            if getattr(self, '_balance_alerted', '') == today:
                return
            self._balance_alerted = today
            self._notify('⚠️ 余额偏低：¥%.2f（阈值 ¥%.2f）— 建议充值' % (float(total), thr),
                         ms=self.BALANCE_NOTIFY_MS)
        except Exception as e:
            log.debug('低余额提醒失败：%s', e)

    def _feed_pet(self, food_key=None, reaction='kiss', quiet=False):
        """喂食：恢复饱食度 + 好感（冷却 30 分钟）

        food_key：FOODS 里的键。不传 / 传未知值 → 用 FOOD_DEFAULT。
        不同食物的差异只有「饱食恢复量」与「台词」，好感统一走 feed 事件。

        reaction：喂完的立绘反应。
            'kiss'   右键喂食（默认，原行为）
            'eating' 拖文件来「吃」（Owner 要的是看见**吃**的动作，不是亲亲）
        quiet：True 时不弹自己的气泡（拖文件那条由调用方统一给一条完整消息，
               否则多行会挤在一个气泡里溢出 —— 实测截图可见）。
        """
        food = self.FOODS.get(str(food_key or ''), None) or self.FOODS[self.FOOD_DEFAULT]
        # 饱食恢复量按食物区分 —— 先于 feed() 把差值记下来，喂完只补差额
        r = self.affection.feed(self.current, restore=int(food['restore']))
        if r.get('blocked'):
            self._show_pet_bubble('刚喂过啦，过会儿再喂～')
            return
        self._handle_affection(r)
        _sat = float(r.get('satiety', 100) or 0)
        try:
            # v6.79 缺陷 74①：补「设 state → 渲染 → 排收尾」三件套。
            # 原先只渲染不设 state → end_state 的 state==st 门槛永远进不去 → 亲亲图回不到待机。
            _react = 'eating' if reaction == 'eating' else 'kiss'
            if _react == 'eating':
                # 2026-11-01：按**食物**取专属动作图（不再是统一一张 eating）
                _pm = self._feeding_image(food_key)
                if _pm is not None:
                    # 用 'scene' 状态：animate() 对 scene 早退，
                    # 否则高频动画会把这张图重绘成通用图（老 bug 的复发点）
                    self.state = 'scene'
                    self.phase = 0
                    QTimer.singleShot(6000, self._end_scene)
                    self._render_frame(_pm)
            else:
                self.state = 'kiss'
                self.phase = 0
                self._show_state_image('kiss')  # v6.30 喂食成功：撒娇亲亲
                QTimer.singleShot(2500, lambda s=_sat: self._end_feed_reaction(s))
        except Exception:
            pass
        if not quiet:
            self._show_pet_bubble('%s %s 饱食度 %.0f%%'
                                  % (food['emoji'], food['line'], _sat))
        # 让调用方也能拿到结果（quiet 时它需要自己拼消息）
        r['food'] = food
        r['satiety_after'] = _sat
        return r

    def _hook_pet_area_drops(self):
        """让立绘区接受拖放（2026-10-31）

        ⚠ QLabel 自己**不处理** dropEvent —— 光 setAcceptDrops(True) 收不到事件。
          必须挂 eventFilter，在 PetWidget.eventFilter 里按 obj is pet_label 分流。
        """
        try:
            self.pet_label.setAcceptDrops(True)
            self.pet_label.installEventFilter(self)
            self._pet_area_drop_hooked = True
        except Exception as _exc:
            _silent_log('_hook_pet_area_drops', _exc)
            self._pet_area_drop_hooked = False

    def _set_drag_to_bin(self, on):
        """开关「拖文件真的送回收站」（2026-11-01，Owner 需求第 3 条）

        ⛔ 破坏性功能：开启时给一次明确提示（不是弹窗恐吓，是讲清后果与恢复方式）。
        """
        self.drag_to_bin = bool(on)
        self._save_cfg_value('drag_to_bin', self.drag_to_bin)
        if self.drag_to_bin:
            self._show_pet_bubble('好，以后拖文件给我就送回收站\n（还能从回收站恢复）')
        else:
            self._show_pet_bubble('好，拖文件只假装吃掉\n文件不动')
        try:
            self._append_chat('桌宠', '拖文件的处理方式：%s'
                              % ('真的送进回收站' if on else '假装吃掉（文件不动）'))
        except Exception as _exc:
            _silent_log('_set_drag_to_bin:chat', _exc)
        return True

    def _feeding_image(self, food_key):
        """取某种食物的喂食动作图。取不到 → 退回通用 eating（**不是 idle**）。

        ⚠ 为什么不用 `_get_state_img()`：那个走 asset() 的兜底链，
          找不到就静默降级到 `{role}_idle.png`。
          拿 idle 图当动作图重绘正是「场景动作被覆盖」那个老 bug 的成因
          （2026-10-31 修过一次）。这里显式检查文件存在，找不到就往 eating 退，
          eating 再找不到才返回 None（调用方据此不演，而不是演错）。
        """
        try:
            state = self.FOOD_STATE.get(str(food_key or '')) or 'eating'
            for st in (state, 'eating'):
                p = asset(self.current, st)
                if os.path.exists(p):
                    pm = QPixmap(p)
                    if not pm.isNull():
                        return pm
            _silent_log('_feeding_image:not_found',
                        FileNotFoundError('食物 %r 与 eating 都没有素材' % food_key))
        except Exception as _exc:
            _silent_log('_feeding_image', _exc)
        return None

    def _audit_recycle(self, ok, err):
        """把一次回收操作写进审计（2026-11-01）

        单独抽出来是为了**可测**：直接 `import governance` 写日志的话，
        测试既拦不到也断言不了「到底有没有写」。
        破坏性操作必须可追溯 —— 谁、哪个文件、成功还是被拒、原因是什么。
        """
        try:
            import governance as _gov
            for _p, _m in ok:
                _gov.log_event('recycle', 'ui.feed', '送回收站',
                               str(_p)[:300], allowed=True)
            for _p, _why in err:
                _gov.log_event('recycle', 'ui.feed', '送回收站',
                               ('%s → %s' % (_p, _why))[:300], allowed=False)
        except Exception as _exc:
            _silent_log('_audit_recycle', _exc)

    def _confirm_recycle(self, paths):
        """送回收站前的二次确认。返回 True = 同意。

        ⛔ 确认框必须写清三件事：
           ① 完整路径（看到具体是哪个文件，不能只写「有 3 个文件」）
           ② 大小（知道要动多大）
           ③ 还能从回收站恢复（不要吓人，回收站本来就是可撤销的）
        默认按钮是「取消」—— 手滑回车不该删掉东西。
        """
        try:
            _n = len(list(paths))
            _z = ('要把这 %d 个文件送进回收站吗？' % _n) if _n > 1 else '要把这个文件送进回收站吗？'
            lines = []
            total = 0
            for p in list(paths)[:6]:
                try:
                    sz = os.path.getsize(p)
                except Exception as _exc:
                    # 取不到大小不影响「要不要删」的判断，但确认框会少显示一个数 —— 要留痕
                    _silent_log('_confirm_recycle:size', _exc)
                    sz = 0
                total += sz
                lines.append('· %s  (%s)' % (p, _human_size(sz)))
            more = len(list(paths)) - 6
            if more > 0:
                lines.append('· …还有 %d 个' % more)
            body = ('\n'.join(lines)
                    + '\n\n合计 %s' % _human_size(total)
                    + '\n\n这些会移入系统回收站，之后可以在回收站里还原。')
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Warning)
            box.setWindowTitle('送进回收站？')
            box.setText(_z)
            box.setInformativeText(body)
            _ok = box.addButton('送进回收站', QMessageBox.DestructiveRole)
            _cancel = box.addButton('取消', QMessageBox.RejectRole)
            box.setDefaultButton(_cancel)      # ⛔ 默认是取消
            box.exec()
            agree = box.clickedButton() is _ok
            try:
                __import__('governance').log_event(
                    'confirm', 'ui.feed', '送回收站',
                    ('同意' if agree else '取消') + '：' + '; '.join(str(x) for x in list(paths)[:6]),
                    allowed=agree)
            except Exception as _exc:
                _silent_log('_confirm_recycle:audit', _exc)
            return agree
        except Exception as _exc:
            _silent_log('_confirm_recycle', _exc)
            return False          # 出任何问题都按「不删」处理

    def _pet_area_drag_enter(self, e):
        """拖到立绘区：只接文件 URL，其他放行（2026-10-31）"""
        try:
            if e.mimeData().hasUrls():
                e.acceptProposedAction()
                return
        except Exception as _exc:
            _silent_log('_pet_area_drag_enter', _exc)
        e.ignore()

    def _pet_area_drop(self, e):
        """立绘区的 drop：喂食。

        ⚠ 这与主窗口的 dropEvent（把路径插进输入框）**是两条路**：
          拖到立绘区 = 喂；拖到聊天区 = 插路径（原行为不动）。
        """
        try:
            urls = e.mimeData().urls()
            paths = []
            for u in urls:
                try:
                    p = u.toLocalFile() if u.isLocalFile() else ''
                except Exception as _exc:
                    _silent_log('_pet_area_drop:url', _exc)
                    p = ''
                if p:
                    paths.append(p)
            if paths:
                self._feed_by_drop(paths)
                e.accept()
                return
        except Exception as _exc:
            _silent_log('_pet_area_drop', _exc)
        e.ignore()

    def _feed_by_drop(self, paths):
        """拖文件到立绘区 → 喂食（2026-10-31，Owner：「拖一个文件然后他假装把它吃掉了」）

        ⛔ **绝不改动文件**：本方法只读路径做展示，不 open / 不删 / 不移。
           有测试对文件取 (size, mtime, sha256) 三元指纹，前后必须完全一致。

        只吃文件，不吃文件夹（Owner 需求记录里的待确认项之一，
        这里取保守解释：文件夹体积/语义都不适合「吃掉」）。
        """
        try:
            paths = [str(x) for x in (paths or []) if x]
            if not paths:
                return
            if getattr(self, 'drag_to_bin', False):
                # 2026-11-01：开关打开 ⇒ 真的送回收站（先二次确认）
                _files = [x for x in paths
                          if os.path.isfile(x) and not _recycle_reason(x)]
                if _files:
                    _ok, _err = _recycle_paths(_files, confirm_all=self._confirm_recycle)
                    self._audit_recycle(_ok, _err)
                    if _ok:
                        _names = '、'.join(os.path.basename(p) for p, _m in _ok)
                        self._feed_pet(self.FOOD_DEFAULT, reaction='eating', quiet=True)
                        self._show_pet_bubble('啊呜——把「%s」吃掉了\n'
                                              '（已送进回收站，可以从那里还原）'
                                              % _names[:20])
                    if _err:
                        _why = '；'.join('%s：%s' % (os.path.basename(p), w) for p, w in _err[:2])
                        if not _ok:
                            self._show_pet_bubble('没有吃：%s' % _why[:60])
                    return

            fed = 0
            skipped = []
            for pth in paths[:3]:          # 一次最多吃 3 个，多了没意义
                try:
                    if not os.path.exists(pth):
                        skipped.append(os.path.basename(pth) or pth)
                        continue
                    if os.path.isdir(pth):
                        skipped.append(os.path.basename(pth) + '（文件夹）')
                        continue
                    fed += 1
                except Exception as _exc:
                    _silent_log('_feed_by_drop:check', _exc)
                    skipped.append(os.path.basename(pth) or pth)

            if not fed:
                if skipped:
                    self._show_pet_bubble('我只吃文件哦，文件夹啃不动～（%s）'
                                          % '、'.join(skipped[:2]))
                return

            names = '、'.join(os.path.basename(x) for x in paths[:fed])
            # 走正常喂食（饱食 + 好感，受 30 分钟冷却约束），
            # 反应动作传 'eating' —— 不能让它被 kiss 顶掉（实测过会顶掉）；
            # quiet=True：气泡由下面统一给一条，避免多行挤在一起溢出
            _r = self._feed_pet(self.FOOD_DEFAULT, reaction='eating', quiet=True)
            if _r and _r.get('blocked'):
                return          # 冷却中：_feed_pet 已经提示过「刚喂过啦」
            # ⛔ 这句必须留：不能让用户以为文件真被吃了
            _sat2 = float((_r or {}).get('satiety_after') or 0)
            _msg = '啊呜——吃掉「%s」（假装）' % names[:16]
            _tail = '文件没动 · 饱食 %.0f%%' % _sat2 if _sat2 else '文件没动'
            self._show_pet_bubble(_msg + chr(10) + _tail)
        except Exception as _exc:
            _silent_log('_feed_by_drop', _exc)

    def _end_feed_reaction(self, satiety):
        """喂食撒娇收尾（v6.79 缺陷 74①）：重判饱食度 ——
        ≥30 → 回待机；仍 <30 → 回饥饿态（Owner 2026-09-23 79 号裁定：饿了常显）"""
        if self.sleeping or self.state != 'kiss':
            return                      # 期间被更高优先级状态接管 → 不抢
        if float(satiety) < 30:
            try:
                self._enter_hungry()
            except Exception:
                self._end_state('kiss')
        else:
            self._end_state('kiss')

    def _enter_hungry(self):
        """进入饥饿态（v6.79 缺陷 74③）：持续状态 —— 只设 state + 渲染，
        不排时间收尾；退出条件是「饱食度回升到 ≥30」（由巡检或喂食收尾判定）"""
        self.state = 'hungry'
        self.phase = 0
        self._show_state_image('hungry')

    HUNGRY_BLOCKING_STATES = ('sleep', 'scared')   # 优先级高于 hungry 的**硬**状态 ✓

    def _hungry_entry_allowed(self):
        """缺陷 1（Owner 2026-09-25 22:58 裁定）：进入条件从「仅 idle」→**优先级允许即进入** ✓

        - ⛔ 硬阻挡（优先级高于 hungry ✓）：睡觉 / 惊吓
        - ✅ 原本就允许：`idle`
        - ⭐ **贴边不算抢占** ✓：贴边时即使 state 被临时表现（气泡/思考）占用，**也允许进入饥饿态** ✓
          （贴边只是窗口形态，不是优先级状态 ✗）
        - 退出仍靠「饱食度 ≥30」✓（不排时间收尾 ✓）
        """
        if getattr(self, 'sleeping', False) or getattr(self, 'state', '') in self.HUNGRY_BLOCKING_STATES:
            return False
        if getattr(self, 'state', '') == 'idle':
            return True
        docked = (getattr(self, '_edge_side', None) is not None
                  and getattr(self, '_edge_mode', '') == 'peek')
        return bool(docked)

    def _open_games(self):
        """打开小游戏窗口"""
        if getattr(self, '_game_window', None) is not None:
            try:
                self._game_window.close()
            except Exception:
                pass
        self._publish_theme()   # v6.58 先发布主题再开窗口
        self._game_window = GameWindow(self._on_game_result, self)
        self._game_window.show()

    def _on_game_result(self, win, score=0, game=None):
        """小游戏结果 → 好感度事件 + 高分里程碑 + 动作状态图"""
        try:
            r = self.affection.trigger(self.current, 'game_win' if win else 'game_play')
            self._handle_affection(r)
            # 高分里程碑（v6.30）：破纪录 → 庆祝 + 回忆 + 额外好感
            if game and score:
                try:
                    rec = self.affection.record_best(self.current, game, score)
                    if rec['is_record']:
                        self.memories.add(
                            self.current, 'milestone', f'「{game}」新纪录 {score} 分',
                            f'打破了之前 {rec["prev"]} 分的纪录',
                            affection_at=self.affection.snapshot(self.current)['affection'])
                        self._show_pet_bubble(f'🏆 「{game}」新纪录 {score} 分！', 4)
                        self.affection.trigger(self.current, 'chat')  # 破纪录额外好感
                except Exception as _exc:
                    _silent_log('_on_game_result:5867', _exc)   # v6.54
            _st = 'victory' if win else 'defeat'
            try:
                # v6.79 缺陷 74②：补「设 state → 渲染 → 排收尾」。原先只渲染 ——
                # "赢"分支被 play_scene('happy') 接过 state，但"输"分支无后续 → 永久卡在 defeat。
                self.state = _st
                self.phase = 0
                self._show_state_image(_st)
                QTimer.singleShot(2000, lambda s=_st: self._end_state(s))
            except Exception as _exc:
                _silent_log('_on_game_result:5871', _exc)   # v6.54
            if win:
                # 保持原样：play_scene 会把 state 改成 'scene' → 2s 后的 _end_state('victory')
                # 因 state 不匹配而空转，不打断庆祝动作。
                self.play_scene('happy')
        except Exception as _exc:
            _silent_log('_on_game_result:5875', _exc)   # v6.54

    def _remote_emit(self, ev):
        """⭐ B-乙 约定（2026-09-26 修复 `emit` 真错 ✗）：消费器 `emit` 传的是 **dict** ✓

        原实现直接接 `ui_call_signal.emit` ✗ —— 而 host 端 `connect(lambda fn: fn())`
        把参数当**可调用** ✗ → `TypeError: 'dict' object is not callable` ✗（外部评审真机联测实测 ✓）
        → 此处桥接：先包成可调用，再经 `ui_call_signal` 回主线程 ✓（约定**两侧对齐** ✓）
        """
        try:
            self.ui_call_signal.emit(lambda: self._remote_on_result(ev))
        except Exception as exc:
            _silent_log('remote_emit', exc)

    def _remote_on_result(self, ev):
        """消费结果落地（⭐ v1：**只留一行日志** ✓ 不改既有 UI 行为 ✗）"""
        try:
            import pet_log
            pet_log.get_logger('remote').info('消费结果：%r', ev)
        except Exception:
            pass

    def _remote_poll_tick(self):
        """B-乙 遥控消费（⭐ **仅在开关开启时**才有定时器 ✓；异常不拖垮主程序 ✗）

        ⚠️ 盘内小文件读取（inbox 自带 mtime/size 重载 ✓）；结果经 `ui_call_signal` 回主线程 ✓
        """
        try:
            if self.remote_consumer is not None:
                self.remote_consumer.poll_once()
        except Exception as exc:
            _silent_log('remote_poll', exc)

    def _check_satiety(self):
        """饱食度巡检：低饱食切饥饿状态图 + 提示（零惩罚，不扣好感；每小时最多提示一次）

        v6.79 缺陷 74③（Owner 2026-09-23 79 号裁定「饿了常显」）：
        饥饿是**持续状态**而非一次性动作 —— 进入后不排时间收尾，靠「饱食度回升 ≥30」退出；
        且只在 idle 时进入，不与更高优先级状态相撞
        （优先级：睡眠 > scared > 情绪 > 小游戏 > hungry > 待机）。
        """
        try:
            self._resume_active_care_if_new_day()   # 缺陷 2：跨天自动恢复被挂起的主动关心 ✓
            s = self.affection.satiety(self.current)
            if s < 30:
                if self._hungry_entry_allowed():   # 缺陷 1：优先级允许即进入 ✓（贴边不算抢占 ✓）
                    # v6.30 饥饿状态图（素材已应用后生效）
                    try:
                        self._enter_hungry()
                    except Exception:
                        pass
                if time.time() - getattr(self, '_last_satiety_warn', 0) > 3600:
                    self._last_satiety_warn = time.time()
                    # 缺陷 1：文案后追加**食物类表情包**（池内随机 ✓ 不写死单个 ✗）
                    self._show_pet_bubble('肚子好饿…喂我吃点东西嘛 (｡•́︿•̀｡) '
                                          + random.choice(HUNGRY_EMOJI_POOL))
            elif self.state == 'hungry':
                self._end_state('hungry')   # 饱食度已回到阈值以上 → 退出饥饿态回待机
        except Exception:
            pass

    # ---------- 情感选项（galgame 选择支，v6.30 Phase3b） ----------
    def _render_choices(self):
        """把待展示的选项按钮追加到 AI 回复的同一气泡（打字机完成后调用）"""
        choices = getattr(self, '_pending_choices', None) or []
        if not choices:
            return
        self._pending_choices = None
        if self.chat_type_timer.isActive():
            # 打字机还在渲染正文：等完成回调（_chat_type_tick）再追加，避免按钮插在文本中间
            return
        content = getattr(self, '_chat_type_content', None)
        if content is None:
            import datetime as _dt
            ts = _dt.datetime.now().strftime('%m-%d %H:%M')
            _, content = self._new_bubble('桌宠', ts, is_user=False, text='')
        self._add_choice_buttons(content, choices)
        self._chat_scroll_bottom()

    def _add_choice_buttons(self, content, choices):
        """在指定气泡内容区添加选项按钮（A/B/C，带情感标签 ❤️+n）"""
        letters = ['A', 'B', 'C']
        for i, c in enumerate(choices):
            if isinstance(c, dict):
                label = c.get('text', '')
                aff = c.get('affect')
                tag = f'  ❤️+{aff}' if aff else ''
            else:
                label = str(c)
                tag = ''
            btn = QPushButton(f'{letters[i]}. {label}{tag}')
            self._set_themed_qss(btn, lambda: (          # v6.58 主题化
                'QPushButton { background:%s; color:%s; border:1px solid %s;'
                ' border-radius:8px; padding:8px 12px; text-align:left; font-size:13px; }'
                'QPushButton:hover { background:%s; border-color:%s; }'
                'QPushButton:disabled { background:%s; color:%s; border-color:%s; }'
                % (self._tk('ui_btn_bg'), self._tk('ui_text'), self._tk('ui_border'),
                   self._tk('ui_btn_hover'), self._tk('ui_accent'),
                   self._tk('ui_btn_disabled'), self._tk('ui_text_muted'), self._tk('ui_btn_alt'))))
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(lambda checked, c=c, b=btn: self._send_choice(c, b))
            content.addWidget(btn)

    def _send_choice(self, choice, btn=None):
        """用户点击选项：禁用整组按钮防止重复选择，作为用户消息发送 + 好感度 +1(+affect)"""
        if isinstance(choice, dict):
            text = choice.get('text', '')
            aff = choice.get('affect')
        else:
            text = str(choice)
            aff = None
        if btn is not None:
            try:
                parent = btn.parentWidget()
                if parent is not None:
                    for b in parent.findChildren(QPushButton):
                        b.setEnabled(False)
            except Exception:
                pass
        try:
            if aff:
                # 情感增量：额外触发对应好感度（affect 次 chat 事件近似，或直接按数值加成）
                for _ in range(min(3, int(aff))):
                    self.affection.trigger(self.current, 'chat')
            else:
                self.affection.trigger(self.current, 'chat')
        except Exception:
            pass
        self._append_chat('我', text)
        # 不在此处入历史：ask_ai 内部会 append（v3.6 fix，原先两处都 append ⇒ ctx 里重复 3 次）
        self.ask_ai(text)

    # ---------- 回忆相册（v6.30 Phase3） ----------
    def _open_memories(self):
        dlg = MemoriesDialog(self.memories, self.current, CHARACTERS[self.current]['name'], self,
                             searcher=self._search_memories)   # v6.63：相册里可搜共同经历
        dlg.exec()

    def _open_diary(self):
        """📔 日记（2026-11-27 P2）

        日记只由当天真实素材拼成、**不调模型** —— 所以这里没有异步、没有「正在生成」。
        `extra_materials` 目前留空：待办/失败这两类素材还没接，
        宁可少写两条，也不去猜「今天大概完成了什么」。
        """
        role = self.current
        dlg = DiaryDialog(self.affection, BASE_DIR, self.memories, role,
                          CHARACTERS[role]['name'], self)
        dlg.exec()

    def _search_memories(self, query, top_k=8):
        """v6.63：本地检索「记住的事 + 共同经历」（不调 LLM、不花 API）"""
        from memory_search import search_memories
        return search_memories(self.memory_facts, self.memories.all(self.current),
                               query, top_k=top_k)

    def _recall_text(self, query):
        """v6.63：把搜索结果整理成一段话（供 /回忆 与相册共用）"""
        from memory_search import format_hits
        is_en = getattr(self, 'language', 'zh') == 'en'
        try:
            res = self._search_memories(query)
            return format_hits(res, is_en=is_en)
        except Exception as e:
            return ('回忆检索失败：%s' % str(e)[:80]) if not is_en else ('Recall search failed: %s' % str(e)[:80])

    def _open_settings(self, page=0):
        """打开统一设置窗口（page 指定初始分类）"""
        # v3.1e（评审-108 §6.2）：设置页里「统计悬浮窗」按钮应把 dlg 传进来
        #   （显式传参优先于 activeModalWidget 探测；设置页自己知道在模态中）
        dlg = SettingsDialog(self, MODEL_REGISTRY, parent=self)
        try:
            if 0 <= int(page) < dlg.nav.count():
                dlg.nav.setCurrentRow(int(page))
        except Exception:
            pass
        dlg.exec()
        self._load_ai_config()      # 关掉后再热加载一次，菜单/角色表立即反映改动

    def _build_context_menu(self):
        """构建右键菜单，返回 (menu, acts)。
        拆成独立方法是为了能单独校验菜单内容（menu.exec 会阻塞，无法直接测）。

        Phase 5 重构：一级从 10 项压到 6 项——「动作」留在互动、「配置」收进设置窗口、
        角色/性格/立绘合并为「形象」、关系与用量合并为「状态」。
        功能一个不删，设置窗口里都能找到。"""
        T = self._t
        menu = QMenu(self)
        menu.setStyleSheet("QMenu { font-size: 13px; }")
        acts = {}

        # 1. 和 AI 聊天（最高频，置顶）
        acts['chat'] = menu.addAction(T('menu_chat'))

        # 2. 互动：只放「做一件事」（动作 / 玩法 / 开关）
        imenu = menu.addMenu(T('menu_interact'))
        imenu.addAction(T('say')).triggered.connect(lambda: self.say_random(into_history=True))
        imenu.addAction(T('think')).triggered.connect(lambda: self.do_thinking())
        imenu.addAction(T('random')).triggered.connect(lambda: self.random_action())
        imenu.addSeparator()
        # 2026-10-31（Owner：「可以选择一些更多样性的食物」）：喂食改成子菜单
        fmenu = imenu.addMenu('🍖 喂食')
        for _k, _v in self.FOODS.items():
            fmenu.addAction('%s %s' % (_v['emoji'], _v['name'])).triggered.connect(
                lambda _=False, k=_k: self._feed_pet(k))
        imenu.addAction('🎮 小游戏').triggered.connect(self._open_games)
        imenu.addSeparator()
        imenu.addAction(T('sleep')).triggered.connect(lambda: self.toggle_sleep())
        imenu.addAction(T('toggle_chat')).triggered.connect(lambda: self.toggle_chat_panel())
        imenu.addSeparator()
        # v6.63：语音朗读（P0）
        act_voice = imenu.addAction('🔊 朗读开关' + (T('on') if getattr(self, 'voice_enabled', False) else T('off')))
        act_voice.setCheckable(True)
        act_voice.setChecked(bool(getattr(self, 'voice_enabled', False)))
        act_voice.triggered.connect(lambda *_: self._toggle_voice())
        imenu.addAction('🗣️ 朗读上一条回复').triggered.connect(self._speak_last_reply)
        imenu.addAction('🎤 语音输入').triggered.connect(self._toggle_listen)   # v6.66
        imenu.addSeparator()
        # 场景动作：原先「常用 5 个 + 更多动作 7 个」两级嵌套，合并成一层 12 项
        scene_menu = imenu.addMenu('🎬 场景动作')
        for sk, (label, _desc) in SCENE_ACTIONS.items():
            scene_menu.addAction(label).triggered.connect(lambda checked, k=sk: self.play_scene(k))
        imenu.addSeparator()
        act_active = imenu.addAction(
            T('active_care') + (T('on') if self.active_chat_enabled else T('off')))
        act_active.setCheckable(True)
        act_active.setChecked(bool(self.active_chat_enabled))
        act_active.triggered.connect(lambda: self.toggle_active_chat())
        # v6.61：扒边探头（默认关 —— 扒边时说关心只在边上冒气泡，不把整个人弹出来）
        act_probe = imenu.addAction(
            '🪟 扒边时弹出来说' + ('（已开启）' if getattr(self, 'dock_probe', False) else '（已关闭）'))
        act_probe.setCheckable(True)
        act_probe.setChecked(bool(getattr(self, 'dock_probe', False)))
        act_probe.triggered.connect(lambda: self.toggle_dock_probe())

        # 3. 形象：角色 / 立绘 / 性格（合并原「角色」「性格切换」与立绘模式）
        fmenu = menu.addMenu('🎭 形象')
        # 角色项由模型档案生成（新增档案即出现，无需改代码）
        for _pk in MODEL_REGISTRY.keys():
            _prof = MODEL_REGISTRY.get(_pk)
            _ra = fmenu.addAction(_prof.display_name if _prof else _pk)
            _ra.setCheckable(True)
            _ra.setChecked(_pk == self.current)
            _ra.triggered.connect(lambda checked=False, k=_pk: self.switch_char(k))
        fmenu.addSeparator()
        ma_static = fmenu.addAction(T('mode_static'))
        ma_static.setCheckable(True)
        ma_static.setChecked(getattr(self, 'display_mode', 'static') != 'live2d')
        ma_static.triggered.connect(lambda: self._set_display_mode('static'))
        ma_l2d = fmenu.addAction(T('mode_live2d'))
        ma_l2d.setCheckable(True)
        ma_l2d.setChecked(getattr(self, 'display_mode', 'static') == 'live2d')
        ma_l2d.triggered.connect(lambda: self._set_display_mode('live2d'))
        fmenu.addSeparator()
        pmenu = fmenu.addMenu(T('menu_personality'))
        for pk, pl in [('温柔', 'person_gentle'), ('傲娇', 'person_tsundere'),
                       ('吐槽', 'person_sarcastic'), ('元气', 'person_energetic'),
                       ('高冷', 'person_cold')]:
            pmenu.addAction(T(pl)).triggered.connect(lambda checked, pp=pk: self._set_personality(pp))
        fmenu.addSeparator()
        # v6.51：主题切换入口（此前只有 AI 工具 set_theme 能切，用户自己没有入口）
        thmenu = fmenu.addMenu('🎨 主题')
        _cur_theme = str(getattr(self, 'current_theme', 'default') or 'default')
        try:
            _theme_names = ['default'] + [str(x) for x in self.plugin_mgr.theme_names()]
        except Exception:
            _theme_names = ['default']
        for _tn in _theme_names:
            _ta = thmenu.addAction('默认（深色）' if _tn == 'default' else _tn)
            _ta.setCheckable(True)
            _ta.setChecked(_tn == _cur_theme)
            _ta.triggered.connect(lambda checked=False, t=_tn: self.apply_theme_named(t))
        fmenu.addSeparator()
        fmenu.addAction('🎯 更多形象设置…').triggered.connect(lambda: self._open_settings(2))

        # 4. 贴边模式（状态开关，留在一级）
        acts['edgemode'] = menu.addAction(
            T('edge_mode') + (T('edge_hidden') if self._edge_mode == 'peek' else T('edge_peek')))

        # 5. 状态：关系 + 用量统计（合并原「关系」与「工具」里的统计项）
        stmenu = menu.addMenu('📊 状态')
        stmenu.addAction('❤️ 与 %s 的关系' % CHARACTERS[self.current]['name']).triggered.connect(
            self._open_relation)
        stmenu.addAction('📖 回忆相册').triggered.connect(self._open_memories)
        stmenu.addAction('📔 日记').triggered.connect(self._open_diary)   # 2026-11-27 P2
        # L4-2：最近错误入口（设置「系统」页也有同款入口 ✓）
        stmenu.addAction('🧯 最近错误').triggered.connect(self.show_recent_errors)
        stmenu.addSeparator()
        umenu = stmenu.addMenu('📈 API 用量')
        umenu.addAction('📊 统计悬浮窗').triggered.connect(lambda: self._toggle_api_stats_window())
        umenu.addAction('📈 用量分析…').triggered.connect(lambda: self._open_usage_stats())
        umenu.addAction('💰 查询余额').triggered.connect(lambda: self._query_balance_async(True))
        _bw = umenu.addAction('🔔 别处花费提醒')
        _bw.setCheckable(True)
        _bw.setChecked(bool(getattr(self, 'balance_watch', True)))
        _bw.triggered.connect(self.toggle_balance_watch)
        umenu.addAction('📈 按模型统计').triggered.connect(self._show_model_stats)
        umenu.addAction('🔄 查看统计历史').triggered.connect(self._show_api_stats_history)

        # 6. 设置…（统一设置窗口，替代原来的 40+ 项设置子菜单）
        acts['settings'] = menu.addAction('⚙️ 设置…')
        acts['settings'].triggered.connect(self._open_settings)

        # 7. 插件（有 menu 类插件时才出现，避免空项占位）
        plugin_menu_items = self.plugin_mgr.menu_items()
        if plugin_menu_items:
            plmenu = menu.addMenu('🔌 插件')
            for label, cmd, _pname in plugin_menu_items:
                plmenu.addAction('%s' % label).triggered.connect(
                    lambda checked, c=cmd: self._run_plugin_menu(c))

        # 8. DSH 面板（3.0 · 载体）：只做宿主窗口，不解析它的前端；
        #    模块不可用/服务未起时安静地不显示或提示，绝不抛异常影响桌宠本体。
        try:
            from dsh_panel import open_panel as _dsh_open_panel
        except Exception:
            _dsh_open_panel = None
        if _dsh_open_panel is not None:
            # ⭐ 检测不到 DSH 时**标注出来**（外部评审 `评审-13` §4.2 ✓ 对下载的人友好 ✓）
            _dsh_label = T('dsh_panel')
            try:
                import dsh_adapter as _ad2
                # 2026-10-30 修：原判据是 `os.path.exists(_ad2.DSH_ROOT)` ——
                #   DSH_ROOT 是模块导入时定死的**静态常量**，用户把 DSH 装在别处并
                #   配好 dsh_config.json 后，这里仍去看默认目录 ⇒ 误报「未检测到」。
                #   改用 installed()：走发现值，且要求 DSH 标志文件（不只看目录在不在）。
                if not _ad2.installed():
                    _dsh_label = T('dsh_panel_missing')
            except Exception as _e:
                _silent_log('tray.dsh_label', _e)
            acts['dsh_panel'] = menu.addAction(_dsh_label)
            acts['dsh_panel'].triggered.connect(self._open_dsh_panel)

        # 8b. ⭐ 协作台（3.0）：Owner 2026-10-04 01:48「菜单/设置里没有入口」✓
        #     ⭐ 本机服务（127.0.0.1 ✓）⛔ 绝不上网 ✗；与 DSH 同款宿主窗口 ✓
        try:
            from collab_panel import open_collab as _collab_open
        except Exception as _e:
            _collab_open = None
            _silent_log('tray.collab_import', _e)
        if _collab_open is not None:
            _cport = 8792
            try:
                _cport = int((getattr(self, 'config', {}) or {}).get('collab_port') or 8792)
            except Exception as _e:
                _silent_log('tray.collab_port', _e)
            acts['collab_panel'] = menu.addAction(T('collab_panel') % {'port': _cport})
            acts['collab_panel'].triggered.connect(self._open_collab)

        menu.addSeparator()
        acts['hide'] = menu.addAction(T('hide_tray'))
        menu.addSeparator()
        acts['exit'] = menu.addAction(T('exit'))
        return menu, acts
    def _open_dsh_panel(self):
        """3.0（P0 **修**）：把 DSH 面板作为独立窗口打开 —— ⭐ **绝不在主线程等** ✗

        Owner 2026-10-04 01:53 实测"点 DSH → 程序未响应"✗；外部评审 `评审-14` 确诊：
        旧实现**同步**调用 `open_panel()`（内部 `sleep(2)` 轮询最长 45s ＋ 起 PowerShell
        冷启动 ＋ 必要时**重启 DSH 服务** ✓）→ 最坏 ≈60s ✗ → Windows 判"未响应" ✗。

        铁律不变：只做宿主 —— 不解析它的前端、不读凭据、不写它的文件 ✓。
        本函数**立刻返回** ✓，干活在后台线程 ✓，结果经 `ui_call_signal` 回主线程 ✓。
        """
        if getattr(self, '_dsh_busy', False):
            return False                                   # ⭐ 防连点堆叠 ✓
        self._dsh_busy = True
        try:
            self._notify(self._t('dsh_opening'))                 # ⭐ 先给非阻塞提示 ✓
        except Exception as _e:
            _silent_log('_open_dsh_panel.notify', _e)
        import threading as _th
        _th.Thread(target=self._dsh_open_worker, daemon=True).start()
        return True

    def _open_collab(self):
        """3.0：打开**协作台**（本机 http://127.0.0.1:<port>/）—— ⭐ 同样**不占主线程** ✗

        铁律：⛔ 只监听本机 ✗（绝不上网 ✗）；⛔ 不带 --enable-actions 起服务 ✗（只读面 ✓）；
        服务没跑 → ⭐ **先问用户**（⛔ 不擅自后台起进程 ✗）。
        """
        if getattr(self, '_collab_busy', False):
            return False
        self._collab_busy = True
        try:
            self._notify(self._t('collab_opening'))
        except Exception as _e:
            _silent_log('_open_collab.notify', _e)
        import threading as _th
        _th.Thread(target=self._collab_worker, daemon=True).start()
        return True

    def _collab_worker(self):
        """后台线程：探测 →（必要时**问用户**）→ 启动 → 开窗口 ✓（⛔ 不碰 UI ✗）"""
        ok, msg = False, ''
        try:
            base = os.path.dirname(os.path.abspath(__file__))
            port = 8792
            try:
                port = int((getattr(self, 'config', {}) or {}).get('collab_port') or 8792)
            except Exception as _e:
                _silent_log('_collab_worker.port', _e)
            from collab_panel import open_collab, _probe as _cp
            running = _cp(port)
            if not running:
                # ⭐ 同 DSH：**没跑就直接启动** ✓（本机只读面 ✓ 界面不冻 ✓）
                try:
                    self._notify(self._t('collab_starting'), ms=8000)
                except Exception as _e:
                    _silent_log('_collab_worker.notify', _e)
            ok, msg = open_collab(base, port=port, allow_start=(not running),
                                  start_budget=40, poll=0.3)
        except Exception as exc:
            _silent_log('_collab_worker.exc', exc)      # ⭐ 显式落痕（护栏要求 ✓）
            ok, msg = False, repr(exc)
        finally:
            try:
                self.ui_call_signal.emit(lambda: self._collab_done(ok, msg))
            except Exception as _e:
                _silent_log('_collab_worker.emit', _e)

    def _collab_done(self, ok, msg):
        """主线程收尾（解除 busy ＋ 明报 ✓ 不静默 ✗）"""
        self._collab_busy = False
        if not ok and msg:
            try:
                self._notify('%s%s' % (self._t('collab_fail'), msg), ms=10000)
            except Exception as _e:
                _silent_log('_collab_done.say', _e)
        return ok

    def _dsh_open_worker(self):
        """后台线程：探测 → （必要时**问用户**）→ 打开 ✓（⛔ 全程不碰 UI ✗）"""
        ok, msg = False, ''
        try:
            import dsh_adapter as _ad
            running = _ad.is_serving()
            if not running:
                # ⭐ Owner 02:29「DSH 还是启动不了」→ 根因：旧版"先问用户"的确认框
                #    在后台线程里**没弹出来** ✗ → 服务从未被拉起 ✗ → 窗口开在死地址上 ✗
                #    ⭐ 现改为：服务**没跑就直接启动** ✓（界面已不冻 ✓ 故无需先问 ✓）
                try:
                    self._notify(self._t('dsh_starting'), ms=8000)
                except Exception as _e:
                    _silent_log('_dsh_open_worker.notify', _e)
            from dsh_panel import open_panel
            # ⭐⭐ 实测（2026-10-04 03:2x ✓）：DSH 服务从冷启动到监听 3080 **需要约 19 秒** ✗ ——
            #    而我此前把超时压到 10 秒 ✗ → **不等它起完就放弃** ✗ → 用户看到"拉了没用" ✗。
            #    ⭐ 现改为**最多等 40 秒** ✓（0.3s 轮询 ✓ 一旦就绪立刻返回 ✓ 不会白等 ✓）
        #    ⚠ 2026-11-14 补：上面「约 19 秒」是 2026-10-04 的实测。**装 DSH 0.2.1 之后
        #      实测已涨到 34.8 秒**（CHANGELOG [3.0.2] 记录）⇒ 40 秒预算的余量只有约 5 秒，
        #      不是 21 秒。更慢的机器上可能误报「40 秒内没起来」。
        #      ⇒ 别按注释里的 19 秒估余量。
            ok, msg = open_panel(allow_start=(not running), start_budget=40, poll=0.3)
        except Exception as exc:
            _silent_log('_dsh_open_worker.exc', exc)    # ⭐ 显式落痕（护栏要求 ✓）
            ok, msg = False, repr(exc)
        finally:
            try:
                self.ui_call_signal.emit(lambda: self._dsh_open_done(ok, msg))
            except Exception as _e:
                _silent_log('_dsh_open_worker.emit', _e)

    def _dsh_open_done(self, ok, msg):
        """主线程：收尾（解除 busy ＋ 明报结果 ✓ 失败不静默 ✗）"""
        self._dsh_busy = False
        if not ok and msg:
            # ⭐ Owner 口径（02:29）：不弹气泡 ✗ → 走状态条（可回看＋不挡脸 ✓）；⭐ 失败仍**可见** ✗ 不静默 ✓
            try:
                self._notify('%s%s' % (self._t('dsh_panel_fail'), msg), ms=10000)
            except Exception as _e:
                _silent_log('_dsh_open_done.say', _e)
        return ok

    def contextMenuEvent(self, event):
        # 扒边贴边状态：右键 = 弹出（锁定其他功能）
        if self._edge_side is not None and self._edge_mode == 'peek' and not self._edge_popped:
            self._popup_from_dock()
            return
        menu, acts = self._build_context_menu()
        chosen = menu.exec(event.globalPos())
        if chosen == acts['chat']:
            self._chat_with_ai()
        elif chosen == acts['edgemode']:
            self.toggle_edge_mode()
        elif chosen == acts['hide']:
            self.hide_to_tray()
        elif chosen == acts['exit']:
            self.quit_app()

    def _set_language(self, lang):
        """切换界面语言（zh/en），保存并热加载"""
        if lang not in ('zh', 'en'):
            return
        if self._save_cfg_value('language', lang):
            # 更新输入框 placeholder
            self.chat_input.setPlaceholderText(self._t('chat_placeholder'))
            msg = '语言已切换为中文' if lang == 'zh' else 'Language switched to English'
            self._notify(msg)
            self.say_plain(msg, immediate=True)


def main():
    # 显式设置 DPI awareness（必须在 QApplication 创建之前！）
    # pythonw 默认 DPI UNAWARE，从 bat/explorer 启动时 Win11 会给无边框窗口
    # 画灰色边框 + 白色背景（老问题根因）。设为 PER_MONITOR_DPI_AWARE 后透明正常。
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # PER_MONITOR_DPI_AWARE
    except Exception:
        try:
            pl.enable_dpi_awareness()  # 回退：SYSTEM_DPI_AWARE
        except Exception:
            pass
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    pet = PetWidget()
    pet.show()
    sys.exit(app.exec())


if __name__ == '__main__':
    main()
