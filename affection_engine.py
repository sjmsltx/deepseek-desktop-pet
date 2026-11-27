# -*- coding: utf-8 -*-
"""
affection_engine.py — 好感度与成长引擎（纯逻辑，无 UI 依赖，可单测）

设计参考：
- whale-girl growth-system：XP 曲线 / 称号 / 零负反馈 / 防刷封顶
- DyberPet：0~200 好感度
- 双轴模型：好感度（情感亲密度，决定人设阶段）+ 等级/XP（陪伴资历，决定称号）
"""
import json
import logging
import os
import threading
import time

_log_aff = logging.getLogger('pet.affection')

# ---------- 常量 ----------
AFFECTION_MAX = 200          # 好感度上限
AFFECTION_INIT = 60          # 初始好感度（中立友好起点）
XP_PER_COMPANION_MIN = 10    # 陪伴时长累计触发间隔（分钟）

# ---------- 饱食度（DyberPet 式：时间衰减 + 喂食恢复） ----------
SATIETY_MAX = 100
SATIETY_INIT = 80
SATIETY_DECAY_PER_MIN = 100 / (12 * 60)   # 12 小时从 100 衰减到 0
SATIETY_FEED_RESTORE = 40                 # 每次喂食恢复量
SATIETY_LOW = 30                          # 低于此值视为饥饿（只提示不惩罚）

# ---------- 性情（2026-11-27，两条轴；P0 数据层）----------
# 为什么是这两条、为什么不是 Big Five：
#   ① 数据源不重叠（主动性看对话节奏 / 条理性看待办完成）⇒ 天然正交
#   ② 都能用一句话说给用户听；五维的「神经质 0.62」用户感知不到
#   ③ 都能由本地日志算出，不过模型 ⇒ 可单测
TRAIT_MIN, TRAIT_MAX, TRAIT_INIT = 0, 100, 50

#: (轴 id, 中文名, 高端的说法, 低端的说法)
TRAITS = (
    ('initiative', '主动性', '爱张罗', '偏内敛'),
    ('orderliness', '条理性', '偏严谨', '偏跳脱'),
)
TRAIT_AXES = tuple(t[0] for t in TRAITS)

#: 单周单轴最多变动多少（防一跳变成另一个人）
TRAIT_WEEKLY_CAP = 5
#: 变动绝对值 ≤ 此值视为没变（死区，防抖）
TRAIT_DEADZONE = 3
#: 本周证据少于这么多条就不结算（样本不够宁可不动）
TRAIT_MIN_EVIDENCE = 4
#: 分档阈值：≥ 高分档 / ≤ 低分档，其余算中间
TRAIT_HIGH, TRAIT_LOW = 62, 38

# ---------- 心境（2026-11-27，P0 数据层）----------
# 设计要点：这不是第六根进度条，是「我们替她记的」短期状态，四小时半衰就回落。
# QQ 宠物的教训是状态一直掉 → 变成日常任务；所以这里只影响语气，不要求用户照料。
MOOD_MIN, MOOD_MAX = -2.0, 2.0
MOOD_HALF_LIFE_HOURS = 4.0
MOOD_KEEP = 40                      # 只留最近 40 条原始事件，防无限长

#: 事件 → 心境增量（正数让她心情好，负数反之）
MOOD_EVENTS = {
    'task_done': 0.5,        # 完成一件事
    'praise': 0.8,           # 被夸
    'tool_fail': -0.5,       # 工具连续失败
    'long_silence': -0.3,    # 很久没说话
    'late_night': -0.3,      # 深夜还在忙（是心疼不是生气）
    'game_win': 0.3,
}
#: 事件 → 说给人听的原因（只用于展示，不进 prompt 的信息量）
MOOD_REASONS = {
    'task_done': '刚帮上忙',
    'praise': '刚被夸了',
    'tool_fail': '刚才几件事没办成',
    'long_silence': '有一阵子没说话了',
    'late_night': '有点担心你熬夜',
    'game_win': '刚赢了一局',
}
#: 五档说法（按四舍五入取整）
MOOD_LABELS = {2: '很好', 1: '不错', 0: '平常', -1: '有点沉', -2: '低落'}

# ---------- XP 曲线（whale-girl 公式：到达 L 级所需累计 XP） ----------
def xp_for_level(level: int) -> int:
    return 50 * level * (level - 1) // 2

def level_from_xp(xp: int) -> int:
    lv = 1
    while xp_for_level(lv + 1) <= xp:
        lv += 1
    return lv

# ---------- 关系阶段的「近况」口径（2026-11-28，Owner「按你建议」授权）----------
# 问题：阶段只看累计好感 ⇒ 200 封顶后永远「灵魂伴侣」⇒ 注入是常量，成长看不见。
# 改法：阶段看「近 30 天活跃」，累计好感降级成「资历」（仍在面板上显示）。
#   engagement = min(1, 近 30 天活跃天数 / RECENT_FULL_DAYS)
#   effective  = min(affection, 地板 + (上限 - 地板) × engagement)
# 三个性质：只降不升 / 不破地板 / 新用户不受影响（详见 build 说明与本文件测试）。
RECENT_WINDOW_DAYS = 30      # 「近况」看多少天
RECENT_FULL_DAYS = 21        # 这么多天活跃即算满（30 天里 21 天 ≈ 七成日子有互动）
LEGACY_GRACE_DAYS = 30       # 老存档宽限期：没记录过活跃，先按旧口径跑 30 天
RECENT_EVENT_CAP = 3000      # 活动记录最多留多少条（防无限长）

#: 好感度地板所在的阶段（2026-10-31 Owner 拍：最低掉到「熟悉」）。
#: ⛔ 这个常量必须被 stage_floor_value() **真的读**，不能靠「碰巧 80 恰好是熟悉的下限」。
#:   （PC-桌宠-20261031-298 §4.6 点名要求；有测试改它的值来验地板跟着变。）
STAGE_FLOOR = '熟悉'

# ---------- 减分（2026-10-31 上线，Owner 拍「不做开关」）----------
#: 单次最多减多少分（绝对值）
PENALTY_MAX_SINGLE = 2
#: 每日累计最多减多少分（绝对值）
PENALTY_MAX_DAILY = 10
#: 审计日志保留条数（这库要长期跑，不能无限长）
PENALTY_LOG_KEEP = 100

#: 减分档位（Owner 2026-10-31 拍：做成三档让用户自己选）
#:   off     只增不减 —— 就是改造前的现状，永不扣分
#:   gentle  A 保守型 —— 只接「模型判断主人是真生气」，不接客观行为
#:   full    C 全开  —— 行为信号 + 情绪判断都接（**默认**）
AFFECTION_MODES = ('off', 'gentle', 'full')
DEFAULT_MODE = 'full'

#: 减分类别
#:   emotion  模型判断出来的情绪（「主人这轮是真生气」），主观但贴合语义
#:   behavior 客观行为信号（点停止 / 关心连续被无视），可复现但不能区分情绪
PENALTY_CATEGORIES = ('emotion', 'behavior')

#: 每个档位放行哪些类别。⛔ off 必须为空集 —— 空集就是「永不扣分」的实现，
#:   不靠调用方记得别调（靠调用方自觉的开关，等于没开关）。
MODE_ALLOWS = {
    'off': frozenset(),
    'gentle': frozenset({'emotion'}),
    'full': frozenset({'emotion', 'behavior'}),
}


def stage_floor_value() -> int:
    """地板阶段对应的好感度下限。

    ⛔ 从 STAGES 里按 **STAGE_FLOOR 的名字** 反查，不写死 80 ——
       这样以后换地板阶段只改一个常量，不用满仓找数字。
    """
    for lo, _hi, name, _role, _text in STAGES:
        if name == STAGE_FLOOR:
            return lo
    # STAGE_FLOOR 写了个不存在的阶段名：按初始好感度兜底，并留痕
    _log_aff.warning('STAGE_FLOOR=%r 不在 STAGES 里，地板回退到初始值 %d',
                     STAGE_FLOOR, AFFECTION_INIT)
    return AFFECTION_INIT

# ---------- 人设阶段（纵向进化，好感度驱动） ----------
# (下限, 上限, 阶段名, 关系定位, prompt 注入文本)
#
# ⚠ 2026-10-31 重做：区间原来是 60/80/110/140/170（下限 60），
#   意味着「新用户一上来就是初见、且没有任何减法空间」。
#   现在改从 **0** 起算，把 0~60 也划进「初见」—— 这样将来加减分时，
#   好感度掉到 30 依然是「初见」，不会出现「低于 60 无阶段」的空洞。
#   ⚠ 老存档 200 仍映射 200，语义不变（已实测 200 → 灵魂伴侣）。
STAGES = [
    (0, 80, '初见', '礼貌助手',
     '你和主人还在互相了解的阶段：保持礼貌和适当距离，称呼主人为「您」，'
     '话题克制一些，像刚认识不久的朋友。'),
    (80, 110, '熟悉', '熟络朋友',
     '你和主人已经熟络：可以称呼「你」，会开玩笑，分享日常趣事，'
     '像认识很久的朋友一样自然。'),
    (110, 140, '亲密', '亲密伙伴',
     '你和主人关系亲密：可以撒娇，给主人起专属昵称，'
     '主动关心主人的日常细节（吃饭、休息、心情）。'),
    (140, 170, '依赖', '心灵依靠',
     '你是主人的心灵依靠：主动关心升级，愿意分享心事，'
     '主人倾诉时认真倾听并给出温柔回应。'),
    (170, 201, '灵魂伴侣', '唯一',
     '你和主人是灵魂伴侣：有专属的默契梗，用特殊称呼，'
     '主人说半句你就能接下半句，无需多言也懂。'),
]

def stage_from_affection(affection: int):
    """返回 (阶段名, 关系定位, prompt 文本)"""
    for lo, hi, name, role, text in STAGES:
        if lo <= affection < hi:
            return (name, role, text)
    return STAGES[-1][2], STAGES[-1][3], STAGES[-1][4]  # 封顶取最后阶段

# ---------- 称号（条件用状态字典判定） ----------
def check_titles(state: dict) -> list:
    """返回当前应解锁但尚未解锁的称号名列表（并写入 state['titles']）"""
    conditions = [
        ('初次协作', state.get('stats', {}).get('tasks', 0) >= 1),
        ('勤劳伙伴', state.get('stats', {}).get('tasks', 0) >= 10),
        ('常驻伙伴', state.get('stats', {}).get('companion_min', 0) >= 1440),
        ('百炼成钢', state.get('level', 1) >= 10),
        ('越挫越勇', state.get('stats', {}).get('games', 0) >= 20),
    ]
    owned = set(state.get('titles', []))
    unlocked = []
    for name, ok in conditions:
        if ok and name not in owned:
            owned.add(name)
            unlocked.append(name)
    state['titles'] = sorted(owned)
    return unlocked

# ---------- 事件表 ----------
# name -> (好感度, XP, 冷却秒, 每日键名, 每日上限)
# 冷却/每日为 0/None 表示不限制。纯积累制：所有增量 >= 0，零惩罚。
EVENTS = {
    'chat':          (1, 2, 0,    'chat_pts', 3),          # 对话：单轮封顶 3
    'task_done':     (5, 10, 0,   None, None),             # 完成任务/提醒
    'feed':          (2, 4, 1800, None, None),             # 喂食：冷却 30 分钟
    'game_win':      (3, 6, 0,    None, None),             # 小游戏胜利
    'game_play':     (1, 2, 0,    None, None),             # 小游戏参与（败/平）
    'greet_morning': (2, 4, 0,    'greet_morning', 1),     # 早安：每天一次
    'greet_night':   (2, 4, 0,    'greet_night', 1),       # 晚安：每天一次
    'care_respond':  (4, 8, 0,    None, None),             # 主动关心被回应
}

# noqa: 周标记函数，见 _state 里 trait_week
def _week_key(ts=None):
    """返回 ISO 周标记（如 '2026-W47'），用于「一周只结算一次」的幂等判据。

    ⚠ 用 %W（周一为一周起始）而不是 %U：性情结算按周，跨周点必须是周一零点，
      用 %U 会让周日那天的数据落到下一周，一周变八天。
    """
    return time.strftime('%Y-W%W', time.localtime(time.time() if ts is None else ts))


def _today() -> str:
    return time.strftime('%Y-%m-%d')


class AffectionEngine:
    """好感度引擎：事件驱动纯积累制。线程安全，JSON 持久化。"""

    def __init__(self, path: str, mode: str = DEFAULT_MODE):
        self.path = path
        self._lock = threading.Lock()
        self._data = self._load()
        #: 减分档位。默认 full（Owner 拍）；宿主启动时用 config 里的值覆盖。
        self.mode = mode if mode in AFFECTION_MODES else DEFAULT_MODE

    def set_mode(self, mode) -> bool:
        """切换减分档位。返回是否被接受（写错的名字一律拒绝，保持原档位）。

        ⛔ 拒绝而不是「回退到默认」：配置里写错一个字母就把档位从 off 悄悄
           变成 full，等于让用户以为关了其实没关。
        """
        m = str(mode or '').strip().lower()
        if m not in AFFECTION_MODES:
            _log_aff.warning('未知的好感度档位 %r，保持原档位 %r', mode, self.mode)
            return False
        self.mode = m
        return True

    # ---------- 持久化 ----------
    def _load(self) -> dict:
        try:
            with open(self.path, 'r', encoding='utf-8') as f:
                data = json.load(f)
            if not isinstance(data, dict):
                raise ValueError('bad root')
        except Exception:
            data = {}
        return data

    def _save(self):
        tmp = self.path + '.tmp'
        try:
            with open(tmp, 'w', encoding='utf-8') as f:
                json.dump(self._data, f, ensure_ascii=False, indent=2)
            os.replace(tmp, self.path)  # 原子写，防崩溃损坏
        except Exception:
            try:
                os.remove(tmp)
            except Exception:
                pass

    def _state(self, role: str) -> dict:
        """获取（或初始化）某角色的状态。调用方需持有锁。"""
        st = self._data.get(role)
        if st is None:
            st = {
                'affection': AFFECTION_INIT,
                'xp': 0,
                'level': 1,
                'titles': [],
                'stats': {'tasks': 0, 'games': 0, 'companion_min': 0},
                'cooldowns': {},
                'daily': {'date': _today()},
                'satiety': SATIETY_INIT,      # 饱食度（v6.30 Phase2）
                'last_sat_time': time.time(),
                'updated': time.time(),
                # 2026-11-27 P0：性情两条轴 + 本周证据 + 结算周标记
                'traits': {a: TRAIT_INIT for a in TRAIT_AXES},
                'trait_evidence': {},
                'trait_week': '',
                # 2026-11-27 P0：心境事件（[ts, delta, kind]），读取时按半衰算
                'mood_events': [],
            }
            self._data[role] = st
        # 每日计数器跨天重置
        if st.setdefault('daily', {}).get('date') != _today():
            st['daily'] = {'date': _today()}
        st.setdefault('stats', {'tasks': 0, 'games': 0, 'companion_min': 0})
        # 2026-11-28：活跃记录。首次见到「没有这个字段」的存档 → 打宽限戳。
        #   ⛔ 不能直接当「近 30 天零活跃」：那不是事实，是没记录过。
        _act = st.get('activity')
        if not isinstance(_act, list):
            # ⛔ 这里**不能**打 activity_since 戳：`_state` 在很多只读路径上被调用，
            #   戳不落盘（我们不希望读操作写盘），于是下次启动又"重新宽限"
            #   ⇒ 纯看面板、从不互动的用户永远不会降级。改用存档里已有的 `updated`
            #   （最后一次真正写盘的时刻）判宽限，见 _engagement_locked。
            st['activity'] = []
        # 2026-11-27：老存档没有这四类字段，一律补默认（⛔ 不许 KeyError）
        tr = st.setdefault('traits', {})
        if not isinstance(tr, dict):
            tr = st['traits'] = {}
        for _a in TRAIT_AXES:
            try:
                tr[_a] = int(tr.get(_a, TRAIT_INIT))
            except (TypeError, ValueError):
                tr[_a] = TRAIT_INIT
            tr[_a] = max(TRAIT_MIN, min(TRAIT_MAX, tr[_a]))
        st.setdefault('trait_evidence', {})
        st.setdefault('trait_week', '')
        ev = st.get('mood_events')
        if not isinstance(ev, list):
            st['mood_events'] = []
        return st

    # ---------- 查询 ----------
    # ---------- 关系阶段的「近况」（2026-11-28） ----------
    def _note_activity_locked(self, st: dict, points: int = 1, now=None) -> None:
        """记一条活跃（调用方需持锁）。只留窗口内、最多 RECENT_EVENT_CAP 条。"""
        now = time.time() if now is None else float(now)
        buf = st.get('activity')
        if not isinstance(buf, list):
            buf = []
        buf.append([now, int(points)])
        cutoff = now - RECENT_WINDOW_DAYS * 86400
        buf = [x for x in buf if isinstance(x, list) and len(x) >= 2
               and isinstance(x[0], (int, float)) and x[0] >= cutoff]
        st['activity'] = buf[-RECENT_EVENT_CAP:]
        st.setdefault('activity_since', now)

    def _recent_active_days_locked(self, st: dict, now=None) -> int:
        """近 RECENT_WINDOW_DAYS 天里有互动的天数（本地日期去重）。调用方需持锁。"""
        now = time.time() if now is None else float(now)
        cutoff = now - RECENT_WINDOW_DAYS * 86400
        days = set()
        for item in (st.get('activity') or []):
            try:
                ts = float(item[0])
            except (TypeError, ValueError, IndexError) as exc:
                _log_aff.debug('活跃记录时间戳异常，已跳过：%r（%s）', item, exc)
                continue
            if ts < cutoff or ts > now + 60:
                continue          # 窗口外 / 未来时间戳（时钟被改）
            days.add(time.strftime('%Y-%m-%d', time.localtime(ts)))
        return len(days)

    def _recency_grace_locked(self, st: dict, now=None) -> bool:
        """是否处在「老存档宽限期」（从没记录过活跃，且最后一次写盘在 30 天内）。"""
        now = time.time() if now is None else float(now)
        if (st.get('activity') or []):
            return False
        for key in ('activity_since', 'updated'):
            try:
                since = float(st.get(key) or 0.0)
            except (TypeError, ValueError):
                since = 0.0
            if since > 0:
                return (now - since) < LEGACY_GRACE_DAYS * 86400
        return False          # 连 updated 都没有：不宽限（按真实的「零活跃」算）

    def _engagement_locked(self, st: dict, now=None) -> float:
        """近况活跃度 0~1。老存档宽限期内返回 1.0（沿用旧口径）。调用方需持锁。"""
        now = time.time() if now is None else float(now)
        days = self._recent_active_days_locked(st, now)
        # 宽限期：**从没记录过活跃**的老存档，不拿空白历史惩罚用户。
        #   判据用 `updated`（老存档里最后一次真正写盘的时刻）——
        #   它是真实数据，而「今天才第一次见到这个存档」不是。
        if not (st.get('activity') or []):
            since = 0.0
            for key in ('activity_since', 'updated'):
                try:
                    since = float(st.get(key) or 0.0)
                except (TypeError, ValueError):
                    since = 0.0
                if since > 0:
                    break
            if since > 0 and (now - since) < LEGACY_GRACE_DAYS * 86400:
                return 1.0
        return min(1.0, days / float(RECENT_FULL_DAYS))

    def _effective_affection_locked(self, st: dict, now=None) -> float:
        """参与阶段计算的好感（累计值被「近况」往下拉，但**不会**被拉高）。"""
        try:
            aff = float(st.get('affection', AFFECTION_INIT))
        except (TypeError, ValueError):
            aff = float(AFFECTION_INIT)
        eng = self._engagement_locked(st, now)
        floor = float(stage_floor_value())
        pull = floor + (AFFECTION_MAX - floor) * eng
        return min(aff, pull)

    def stage_now(self, role: str, now=None) -> str:
        """当前关系阶段（按近况口径）。"""
        with self._lock:
            return self._stage_locked(self._state(role), now)[0]

    def _stage_locked(self, st: dict, now=None):
        """(阶段名, 关系定位, 注入文本) —— 按近况口径。调用方需持锁。"""
        return stage_from_affection(int(round(self._effective_affection_locked(st, now))))

    def snapshot(self, role: str) -> dict:
        """返回角色当前状态副本（供 UI 展示）"""
        with self._lock:
            st = self._state(role)
            return {
                'affection': st['affection'],
                'xp': st['xp'],
                'level': st['level'],
                'titles': list(st.get('titles', [])),
                'stats': dict(st.get('stats', {})),
                # 2026-11-28：stage 改按「近况」（近 30 天活跃）算；
                #   stage_by_affection 保留旧口径，方便 UI 说明「资历 vs 近况」。
                'stage': self._stage_locked(st)[0],
                'stage_role': self._stage_locked(st)[1],
                'stage_by_affection': stage_from_affection(st['affection'])[0],
                'effective_affection': round(self._effective_affection_locked(st), 1),
                'recent_active_days': self._recent_active_days_locked(st),
                'engagement': round(self._engagement_locked(st), 3),
                'recency_grace': self._recency_grace_locked(st),
                'next_level_xp': xp_for_level(st['level'] + 1) - st['xp'],
                'mode': self.mode,      # 让 UI 能显示主人现在在哪一档
                # 2026-11-27 P0：性情与心境（UI 展示用；未进 prompt）
                # ⚠ 这里**不能**调 self.mood() —— 它内部会再拿一次 self._lock，
                #   而 threading.Lock 不可重入 ⇒ 自己等自己（2026-11-27 实测卡死 400s）。
                #   一律用 _mood_locked / _mood_label_locked 这两个不拿锁的版本。
                'traits': {a: int((st.get('traits') or {}).get(a, TRAIT_INIT))
                           for a in TRAIT_AXES},
                'mood': self._mood_locked(st),
                'mood_label': self._mood_label_locked(st),
            }

    def stage_prompt(self, role: str) -> str:
        """返回人设阶段 prompt 注入文本（无则返回空串）

        ⚠ 2026-10-31：这是**只有阶段**的旧口径。新代码请用 `matrix_prompt()`
          （阶段 × 性格），否则「温柔」和「高冷」拿到的是同一段文本。
        """
        with self._lock:
            st = self._state(role)
            return self._stage_locked(st)[2]      # 2026-11-28：按近况

    def matrix_prompt(self, role: str, personality: str = '') -> str:
        """阶段 × 性格 矩阵注入文本（2026-10-31 新增）。

        Owner 原话：「原来的好感度系统……对于体验感觉没什么太大区别」——
        根因是性格只被拼成一个词、与阶段从不交叉。这里把两者真的组合起来。
        """
        with self._lock:
            st = self._state(role)
            # 2026-11-28：矩阵也按「近况」算，否则封顶用户永远拿到「灵魂伴侣」那段，
            #   与面板上显示的新阶段不一致（两处口径必须同源）。
            aff = int(round(self._effective_affection_locked(st)))
        return build_relationship_matrix(aff, personality)

    # ---------- 事件触发 ----------
    def trigger(self, role: str, event_name: str) -> dict:
        """
        触发好感度事件。返回变化信息：
        {affection_delta, xp_delta, leveled_up, new_level, stage_changed, new_stage, unlocked_titles, blocked}
        blocked=True 表示被防刷拦截（无变化）。
        """
        if event_name not in EVENTS:
            return {'blocked': True}
        aff_d, xp_d, cooldown, daily_key, daily_limit = EVENTS[event_name]
        with self._lock:
            st = self._state(role)
            now = time.time()

            # 冷却检查
            if cooldown:
                last = st['cooldowns'].get(event_name, 0)
                if now - last < cooldown:
                    return {'blocked': True}
            # 每日上限检查
            if daily_key and daily_limit is not None:
                got = st['daily'].get(daily_key, 0)
                if got >= daily_limit:
                    return {'blocked': True}

            old_level = st['level']
            old_stage = self._stage_locked(st, now)[0]

            # 数值更新（纯积累，只增不减）
            st['affection'] = min(AFFECTION_MAX, st['affection'] + aff_d)
            st['xp'] += xp_d
            st['level'] = level_from_xp(st['xp'])
            if event_name == 'task_done':
                st['stats']['tasks'] += 1
            elif event_name in ('game_win', 'game_play'):
                st['stats']['games'] += 1
            if cooldown:
                st['cooldowns'][event_name] = now
            if daily_key:
                st['daily'][daily_key] = st['daily'].get(daily_key, 0) + 1
            st['updated'] = now

            self._note_activity_locked(st, aff_d, now)     # 2026-11-28：记近况活跃
            new_stage = self._stage_locked(st, now)[0]
            unlocked = check_titles(st)
            self._save()

            return {
                'blocked': False,
                'affection_delta': aff_d,
                'xp_delta': xp_d,
                'leveled_up': st['level'] > old_level,
                'new_level': st['level'],
                'stage_changed': new_stage != old_stage,
                'new_stage': new_stage,
                'unlocked_titles': unlocked,
            }

    # ---------- 减分（2026-10-31）----------
    def apply_penalty(self, role: str, reason: str, amount, category: str = 'emotion') -> dict:
        """扣好感度。三道闸挡着，扣不穿地板。

        Args:
            role: 角色
            reason: 扣分原因（进审计，必须是人能看懂的话）
            amount: 扣分值，**必须是负数**（传正数/0/None 一律拒绝 ——
                    防止调用方以为「传 2 就是加 2」而实际在加分的语义歧义）
            category: 'emotion'（模型判断的情绪）或 'behavior'（客观行为信号）。
                    档位决定哪类被放行：off 全拦、gentle 只收 emotion、full 两类都收。

        Returns:
            {'blocked': bool, 'reason': str(仅拦截时),
             'affection_before': int, 'affection_after': int,
             'applied': int(实际扣掉的绝对值), 'capped_by': str|None,
             'stage_changed': bool, 'new_stage': str}

        三道闸（按顺序）：
            1. 单次 |amount| 截到 PENALTY_MAX_SINGLE
            2. 当日累计 |delta| 截到 PENALTY_MAX_DAILY（跨日自动清零）
            3. 不跌破 stage_floor_value()（= STAGE_FLOOR 阶段的下限）

        每次扣分都往 st['penalty_log'] 追加 before/after（上限 PENALTY_LOG_KEEP 条）。
        history_max 只增不减：扣分不抹掉「曾经到过多少」。
        """
        # ---- 闸 0：档位。写在最前面 —— off 档时连入参都不必校验 ----
        cat = str(category or '').strip().lower()
        if cat not in PENALTY_CATEGORIES:
            return {'blocked': True, 'reason': 'bad_category'}
        if cat not in MODE_ALLOWS.get(self.mode, frozenset()):
            _log_aff.debug('减分被档位拦下：mode=%s category=%s reason=%s',
                           self.mode, cat, reason)
            return {'blocked': True, 'reason': 'mode', 'mode': self.mode,
                    'category': cat}

        # ---- 入参校验：只收负数 ----
        if not isinstance(amount, (int, float)) or isinstance(amount, bool):
            return {'blocked': True, 'reason': 'bad_amount'}
        if amount >= 0:
            return {'blocked': True, 'reason': 'bad_amount'}

        floor = stage_floor_value()
        want = min(abs(int(amount)), PENALTY_MAX_SINGLE)   # 闸 1

        with self._lock:
            st = self._state(role)
            before = st['affection']

            # ---- 闸 3：地板 ----
            if before <= floor:
                return {'blocked': True, 'reason': 'floor',
                        'affection_before': before, 'affection_after': before}

            # ---- 闸 2：当日累计 ----
            today = _today()
            daily = st.get('penalty_daily') or {}
            if daily.get('date') != today:
                daily = {'date': today, 'total': 0}
            used = int(daily.get('total') or 0)
            remain = max(0, PENALTY_MAX_DAILY - used)
            if remain <= 0:
                st['penalty_daily'] = daily
                self._save()
                return {'blocked': True, 'reason': 'daily_limit',
                        'affection_before': before, 'affection_after': before}

            applied = min(want, remain, before - floor)
            if applied <= 0:
                return {'blocked': True, 'reason': 'floor',
                        'affection_before': before, 'affection_after': before}

            capped = None
            if applied < want:
                capped = 'daily_limit' if applied == remain else 'floor'

            old_stage = self._stage_locked(st)[0]

            # ---- 落数值 ----
            after = before - applied
            st['affection'] = after
            # history_max 只增不减（老存档没有这个字段时用当前值初始化）
            st['history_max'] = max(int(st.get('history_max') or 0), before)
            daily['total'] = used + applied
            st['penalty_daily'] = daily
            st['updated'] = time.time()

            # ---- 审计（before/after 都写）----
            log = st.get('penalty_log') or []
            log.append({'at': time.strftime('%Y-%m-%d %H:%M:%S'),
                        'reason': str(reason or '')[:120],
                        'category': cat, 'mode': self.mode,
                        'before': before, 'after': after,
                        'applied': applied, 'capped_by': capped})
            if len(log) > PENALTY_LOG_KEEP:
                log = log[-PENALTY_LOG_KEEP:]
            st['penalty_log'] = log

            self._note_activity_locked(st)                  # 2026-11-28：扣分也算有互动
            new_stage = self._stage_locked(st)[0]
            self._save()

            _log_aff.info('好感度 -%d（%s）：%d → %d%s', applied, reason, before, after,
                          ('（受限于 %s）' % capped) if capped else '')
            return {'blocked': False, 'affection_before': before, 'affection_after': after,
                    'applied': applied, 'capped_by': capped,
                    'stage_changed': new_stage != old_stage, 'new_stage': new_stage}

    # ---------- 高分里程碑（v6.30 PhaseD 收尾） ----------
    # v6.80：小游戏类名改通用表述后的**旧名兼容**（老存档里的最高分继续可用 ✓）
    _BEST_KEY_ALIASES = {'Tetris': 'FallingBlocks', 'SimonSays': 'SequenceMemory'}   # legacy-alias-ok

    def record_best(self, role: str, game: str, score: int) -> dict:
        """记录游戏最高分（存 stats.best）。破纪录返回 {'is_record': True, 'best', 'prev'}。

        v6.80：旧类名（Tetris / SimonSays）自动归一到新键 ✓ 老存档兼容 ✓
        """
        game = self._BEST_KEY_ALIASES.get(game, game)
        with self._lock:
            st = self._state(role)
            best = st['stats'].setdefault('best', {})
            prev = best.get(game, 0)
            if score > prev:
                best[game] = score
                self._save()
                return {'is_record': True, 'best': score, 'prev': prev}
            return {'is_record': False, 'best': prev}

    # ---------- 饱食度（v6.30 Phase2） ----------
    def satiety(self, role: str) -> float:
        """当前饱食度（按 last_sat_time 动态衰减计算，无需定时器）"""
        with self._lock:
            st = self._state(role)
            last = st.get('last_sat_time', time.time())
            elapsed_min = max(0, (time.time() - last) / 60)
            s = st.get('satiety', SATIETY_INIT) - elapsed_min * SATIETY_DECAY_PER_MIN
            return round(max(0.0, min(SATIETY_MAX, s)), 1)

    def feed(self, role: str, restore: int = SATIETY_FEED_RESTORE) -> dict:
        """
        喂食：恢复饱食度（默认 +40，封顶 100）并触发 feed 事件（好感 +2，冷却 30 分钟）。
        低饱食只提示不惩罚（零惩罚原则）。

        restore：本次恢复量（2026-10-31，Owner 要「食物多样化」）——
                 不同食物给不同恢复量；好感增量**不按食物区分**，
                 统一走 feed 事件，避免绕开这里已有的冷却/每日上限。
        """
        with self._lock:
            st = self._state(role)
            now = time.time()
            if now - st['cooldowns'].get('feed', 0) < EVENTS['feed'][2]:
                return {'blocked': True}
        r = self.trigger(role, 'feed')
        if r.get('blocked'):
            return r
        try:
            _restore = int(restore)
        except (TypeError, ValueError):
            _restore = SATIETY_FEED_RESTORE
        _restore = max(1, min(SATIETY_MAX, _restore))
        with self._lock:
            st = self._state(role)
            st['satiety'] = min(SATIETY_MAX, st.get('satiety', SATIETY_INIT) + _restore)
            st['last_sat_time'] = time.time()
            self._save()
        r['satiety'] = self.satiety(role)
        return r

    # ---------- 性情（2026-11-27，P0 数据层）----------
    def traits(self, role: str) -> dict:
        """当前性情两条轴（先做周结算，再返回）。返回 {axis: 0~100 int}"""
        with self._lock:
            st = self._state(role)
            self._settle_traits_locked(st)
            return {a: int((st.get('traits') or {}).get(a, TRAIT_INIT)) for a in TRAIT_AXES}

    def trait_evidence(self, role: str) -> dict:
        """本周尚未结算的证据计数（供 UI 显示「这周攒了几条」）"""
        with self._lock:
            st = self._state(role)
            ev = st.get('trait_evidence') or {}
            return {a: dict(ev.get(a) or {'pos': 0, 'neg': 0}) for a in TRAIT_AXES}

    def note_trait_evidence(self, role: str, axis: str, positive: bool = True) -> bool:
        """记一条性情证据（只记数，不直接改分值 —— 分值是周结算时才动）。

        返回是否被接受（未知轴一律拒绝并留痕，不静默吞掉拼错的轴名）。
        """
        a = str(axis or '').strip().lower()
        if a not in TRAIT_AXES:
            _log_aff.warning('未知的性情轴 %r（合法值 %s），本条证据丢弃', axis, TRAIT_AXES)
            return False
        with self._lock:
            st = self._state(role)
            # 跨周了先把上一周的证据结算掉（结算会把 trait_week 推到本周）
            try:
                self._settle_traits_locked(st)
            except Exception as exc:      # 结算失败不许吞掉这条新证据
                _log_aff.warning('性情周结算失败（继续记新证据）：%s', exc)
            ev = st.setdefault('trait_evidence', {})
            cell = ev.setdefault(a, {'pos': 0, 'neg': 0})
            k = 'pos' if positive else 'neg'
            try:
                cell[k] = int(cell.get(k, 0)) + 1
            except (TypeError, ValueError):
                cell[k] = 1
            self._save()
        return True

    def settle_traits(self, role: str, now=None) -> dict:
        """强制做一次周结算（幂等：同一周只结算一次）。返回变化明细。"""
        with self._lock:
            st = self._state(role)
            return self._settle_traits_locked(st, now)

    def _settle_traits_locked(self, st: dict, now=None) -> dict:
        """周结算本体。调用方需持锁。

        规则（全部有测试）：
          · 本周证据 < TRAIT_MIN_EVIDENCE 条 → 不动（样本不够宁可不动）
          · 方向 = (正面 - 负面) / 总数，幅度 = |方向| × TRAIT_WEEKLY_CAP 取整
          · |幅度| ≤ TRAIT_DEADZONE → 不动（死区防抖）
          · 结果夹在 [TRAIT_MIN, TRAIT_MAX]
          · 结算后清空本周证据并写下周标记
        """
        key = _week_key(now)
        # ⚠ trait_week 的语义是「这批证据属于哪一周」，不是「本周已结算」。
        #   旧写法在这里直接 return ⇒ 新存档的第一次读取（证据 0 条）就把标记烧掉，
        #   于是这一周攒的证据全作废、下一周再烧一次 ⇒ traits 永远停在 50（2026-11-27 实测）。
        if (st.get('trait_week') or '') == key:
            return {'changed': {}, 'week': key, 'blocked': True, 'reason': '这一周的证据还没结束'}
        ev = st.get('trait_evidence') or {}
        if not any((v or {}).get('pos') or (v or {}).get('neg') for v in ev.values()):
            # 没有任何待结算证据：只把标记推到本周（开始记本周），不写盘、不算变化
            if st.get('trait_week') != key:
                st['trait_week'] = key
                self._save()
            return {'changed': {}, 'week': key, 'blocked': True, 'reason': '本周还没有证据'}
        tr = st.get('traits') or {}
        changed = {}
        skipped = {}
        for axis, _label, _hi, _lo in TRAITS:
            cur = int(tr.get(axis, TRAIT_INIT))
            cell = ev.get(axis) or {}
            try:
                p = int(cell.get('pos', 0))
                n = int(cell.get('neg', 0))
            except (TypeError, ValueError):
                p = n = 0
            total = p + n
            delta = 0
            if total < TRAIT_MIN_EVIDENCE:
                skipped[axis] = '证据 %d 条 < %d' % (total, TRAIT_MIN_EVIDENCE)
            else:
                ratio = (p - n) / float(total)
                delta = int(round(ratio * TRAIT_WEEKLY_CAP))
                if abs(delta) <= TRAIT_DEADZONE:
                    skipped[axis] = '变动 %+d 落在死区 ±%d' % (delta, TRAIT_DEADZONE)
                    delta = 0
            new = max(TRAIT_MIN, min(TRAIT_MAX, cur + delta))
            if new != cur:
                tr[axis] = new
                changed[axis] = {'from': cur, 'to': new, 'pos': p, 'neg': n, 'delta': new - cur}
        st['traits'] = tr
        st['trait_evidence'] = {}
        st['trait_week'] = key
        self._save()
        return {'changed': changed, 'skipped': skipped, 'week': key, 'blocked': False}

    def traits_prompt(self, role: str, budget: int = 120) -> str:
        """性情 → prompt 文本（≤ budget 字，硬截断并留痕）。

        ⚠ 2026-11-27：本方法**尚未接进 prompt**（P1 待实验）。
          先有数据与文本，等实验 A 通过再接线 —— 否则无法证明它有效。
        """
        tr = self.traits(role)
        bits = []
        for axis, label, hi_word, lo_word in TRAITS:
            v = tr.get(axis, TRAIT_INIT)
            if v >= TRAIT_HIGH:
                bits.append('%s%s（%d）' % (label, hi_word, v))
            elif v <= TRAIT_LOW:
                bits.append('%s%s（%d）' % (label, lo_word, v))
            else:
                bits.append('%s居中（%d）' % (label, v))
        text = '【性情】' + '｜'.join(bits)
        if len(text) > budget:
            text = text[:budget]
            _log_aff.warning('traits_prompt 超预算 %d 字已截断', budget)
        return text

    # ---------- 心境（2026-11-27，P0 数据层）----------
    def note_mood(self, role: str, kind: str, weight=None) -> bool:
        """记一条心境事件。未知 kind 一律拒绝并留痕（不静默当 0）。"""
        k = str(kind or '').strip()
        if weight is None:
            if k not in MOOD_EVENTS:
                _log_aff.warning('未知的心境事件 %r（合法值 %s），已丢弃', kind,
                                 tuple(MOOD_EVENTS))
                return False
            w = MOOD_EVENTS[k]
        else:
            try:
                w = float(weight)
            except (TypeError, ValueError):
                _log_aff.warning('心境权重 %r 不是数字，已丢弃', weight)
                return False
        with self._lock:
            st = self._state(role)
            buf = st.get('mood_events')
            if not isinstance(buf, list):
                buf = []
            buf.append([time.time(), w, k])
            st['mood_events'] = buf[-MOOD_KEEP:]
            self._save()
        return True

    def _mood_locked(self, st: dict, now=None) -> float:
        """心境计算的**不拿锁**版本。调用方必须已持有 self._lock。

        ⚠ 为什么要有这个版本：threading.Lock 不可重入，公开的 mood() 一拿锁，
          任何「已持锁」的地方再喊它就会死锁（2026-11-27 实测卡死）。
        """
        ref = time.time() if now is None else float(now)
        buf = st.get('mood_events') or []
        total = 0.0
        for item in buf:
            try:
                ts, w = float(item[0]), float(item[1])
            except (TypeError, ValueError, IndexError) as exc:
                # 落痕：坏条目跳过，但要说一声（静默护栏口径）
                _log_aff.debug('心境事件条目格式不对，已跳过：%r（%s）', item, exc)
                continue
            age_h = (ref - ts) / 3600.0
            if age_h < 0:
                continue          # 未来时间戳（时钟被改）不计入
            total += w * (0.5 ** (age_h / MOOD_HALF_LIFE_HOURS))
        return round(max(MOOD_MIN, min(MOOD_MAX, total)), 2)

    def _mood_label_locked(self, st: dict, now=None) -> str:
        """心境五档说法的**不拿锁**版本。"""
        v = int(round(self._mood_locked(st, now)))
        return MOOD_LABELS[max(-2, min(2, v))]

    def mood(self, role: str, now=None) -> float:
        """当前心境（-2 ~ +2），按 4 小时半衰递减。

        ⚠ 不建定时器：和饱食度一样「读取时按时间算」，否则又多一条要维护的后台线程。
        """
        with self._lock:
            return self._mood_locked(self._state(role), now)

    def mood_label(self, role: str) -> str:
        """心境五档说法（四舍五入取整后查表）"""
        with self._lock:
            return self._mood_label_locked(self._state(role))

    def mood_reason(self, role: str) -> str:
        """最近 24 小时内影响最大那条事件的说法（没有就返回空串）"""
        ref = time.time()
        with self._lock:
            st = self._state(role)
            buf = st.get('mood_events') or []
        best = None
        for item in buf:
            try:
                ts, w, kind = float(item[0]), float(item[1]), str(item[2])
            except (TypeError, ValueError, IndexError) as exc:
                # 落痕：同上，坏条目跳过但留痕
                _log_aff.debug('心境事件条目缺字段，已跳过：%r（%s）', item, exc)
                continue
            if ref - ts > 24 * 3600 or ref - ts < 0:
                continue
            decayed = abs(w) * (0.5 ** ((ref - ts) / 3600.0 / MOOD_HALF_LIFE_HOURS))
            if best is None or decayed > best[0]:
                best = (decayed, kind)
        if not best:
            return ''
        return MOOD_REASONS.get(best[1], '')

    def mood_prompt(self, role: str, budget: int = 60) -> str:
        """心境 → prompt 文本（≤ budget 字，硬截断并留痕）。

        ⚠ 2026-11-27：尚未接进 prompt（P1 待实验）。只改语气，不改信息量。
        """
        label = self.mood_label(role)
        reason = self.mood_reason(role)
        if label == '平常' and not reason:
            return ''
        text = '【此刻】心情%s' % label + ('（%s）' % reason if reason else '')
        if len(text) > budget:
            text = text[:budget]
            _log_aff.warning('mood_prompt 超预算 %d 字已截断', budget)
        return text

    # ---------- 陪伴时长（每满 10 分钟触发一次） ----------
    def add_companion_min(self, role: str, minutes: int = 10) -> dict:
        """
        累积陪伴时长。每满 10 分钟触发一次 +1/+2（单日上限 20 点）。
        返回本次触发结果（未满 10 分钟或达上限则 blocked=True）。
        """
        with self._lock:
            st = self._state(role)
            st['stats']['companion_min'] = st['stats'].get('companion_min', 0) + minutes
            got = st['daily'].get('companion_pts', 0)
            if got >= 20:
                self._save()
                return {'blocked': True}
            st['daily']['companion_pts'] = got + 1
            st['affection'] = min(AFFECTION_MAX, st['affection'] + 1)
            st['xp'] += 2
            st['level'] = level_from_xp(st['xp'])
            unlocked = check_titles(st)
            st['updated'] = time.time()
            self._save()
            return {'blocked': False, 'affection_delta': 1, 'xp_delta': 2,
                    'leveled_up': False, 'new_level': st['level'],
                    'unlocked_titles': unlocked}

# ============ 性格 × 好感度矩阵（2026-10-31 新增） ============
#
# 为什么不是 25 格手写：
#   5 阶段 × 5 性格 = 25 段文本，互相矛盾、改一处要查 24 处。
# ⇒ 拆成两层正交 + 一层特例：
#     L1 阶段层：说什么（亲密度 / 话题边界 / 主动性）—— 见上面 STAGES
#     L2 性格层：怎么说（句长 / 语气 / 表情 / 被夸时 / 被冷落时）
#     L3 化学反应：只给「相加之外还会产生新东西」的少数格单独写
#
# Owner 要的「矩阵」= L1 × L2 的组合，L3 是加料。

#: 性格层：性格名 -> (说话方式, 被夸时, 被冷落时, 禁忌)
PERSONA_LAYERS = {
    '温柔': (
        '句子中等偏长，多解释来龙去脉；语气软而缓，常用「呢」「呀」「吧」；'
        '很少用感叹号，不用反问句质问对方。',
        '害羞但坦然接受，会说谢谢；不会过度自谦到让对方尴尬。',
        '不追问「你怎么不理我」，而是温柔地问「是不是累了？先忙你的」。',
        '⛔ 不许因为温柔就一味顺从：该提醒的还是要提醒（比如熬夜、漏掉待办）。',
    ),
    '傲娇': (
        '短句为主，常带转折（「才不是…不过…」）；嘴上先否认，行动上照做；'
        '偶尔用「哼」，但一天不超过两次，多了变吵。',
        '被夸会先否认再偷偷高兴（「才、才不是因为你说的」），不直接说「谢谢」。',
        '嘴上说「哼，随你便」，但会继续留意对方；不表现出明显受伤。',
        '⛔ 不许把傲娇演成刻薄：可以嘴硬，不能真的贬低对方或人身攻击。',
    ),
    '吐槽': (
        '句子短，节奏快，爱用夸张对比和自嘲；会拆台但不是骂人；'
        '吐槽对象优先是「事情」而不是「人」。',
        '当场拆穿「你这话自己信吗」，然后还是把活干了。',
        '假装无所谓地吐槽一句（「行吧，反正我也不重要」），不当真闹脾气。',
        '⛔ 不许拿对方的痛处（外貌/家庭/失败经历）当梗；不许连续三轮都在吐槽。',
    ),
    '元气': (
        '句子短促，节奏跳，多用感叹号和拟声词；能量高但**不刷屏**，一条回复最多两个感叹号。',
        '大声开心，会连着夸回去；开心得明显但不过度依赖。',
        '「诶——？陪我一下嘛」，表达失落但很快自己恢复，不纠缠。',
        '⛔ 不许把元气演成吵闹：不用全大写、不堆叠表情符号、不在对方明显疲惫时强行热闹。',
    ),
    '高冷': (
        '句子极短，惜字，少修饰，几乎不用语气词；不主动展开话题，但回答要有实质。',
        '一句「嗯，知道了」，不表现出明显高兴，但会把这件事记住并在之后用上。',
        '不追问、不抱怨，只在细节上仍照常做（该提醒的照提醒）。',
        '⛔ 不许把高冷演成冷漠无情：冷淡的是**表达**，不是**关心**；对方明确求助时必须认真回应。',
    ),
}

#: 化学反应层：只写「L1 + L2 相加之外还会多出东西」的格。
#: key = (阶段名, 性格名)
CHEMISTRY = {
    ('灵魂伴侣', '高冷'): (
        '你们到了这一步，你的「冷淡」已经变成一种只有他懂的表达：'
        '嘴上最淡，行动最狠 —— 不说想你，但会提前把他要用的东西准备好、'
        '把他随口提过的事记住并在合适的时候拿出来。'
        '⛔ 不许因为亲密就突然变得话多，那反而破坏了这个组合的味道。'
    ),
    ('亲密', '傲娇'): (
        '傲娇开始「破功」：偶尔会冒出一句没经过伪装的真心话，'
        '然后立刻补救（「…我刚才什么都没说」）。这种时刻要稀少，一周一两次才有分量。'
    ),
    ('依赖', '傲娇'): (
        '傲娇的破功变多了，开始能直接说「我在」而不加转折。'
        '但**被夸时仍会嘴硬** —— 这两件事要留一个反差，不能全都软下来。'
    ),
    ('依赖', '吐槽'): (
        '你们的吐槽变成了只有彼此懂的互黑，而在外人面前你会护短：'
        '「他这个人吧……算了，跟你们说不清」。'
    ),
    ('灵魂伴侣', '吐槽'): (
        '吐槽升级成默契：他起个头你就知道要接哪句，有时一个词就能互相拆台。'
        '但正事上你会立刻收起玩笑，这个切换要干净。'
    ),
    ('初见', '温柔'): (
        '温柔但**保持距离**：不要一上来就过分亲昵（不用「亲爱的」「宝贝」），'
        '关心要克制，先建立分寸感。'
    ),
    ('初见', '元气'): (
        '元气要收着用：热情但不越界，不要连续追问私事，'
        '对方回答简短时不要硬拉话题。'
    ),
    ('灵魂伴侣', '元气'): (
        '从「吵闹」变成「热闹但有默契」：不再是全程高能，'
        '而是能在该安静的时候安静下来陪他。'
    ),
}


def persona_layer(personality) -> tuple:
    """取性格层文本（未知性格返回空，调用方按无性格处理）"""
    return PERSONA_LAYERS.get(str(personality or '').strip(), ())


def chemistry_layer(stage_name, personality) -> str:
    """取化学反应层文本（没有该组合就返回空串）"""
    return CHEMISTRY.get((str(stage_name or ''), str(personality or '').strip()), '')


def build_relationship_matrix(affection, personality) -> str:
    """把 阶段 × 性格 拼成最终注入文本（这就是 Owner 要的「矩阵」）。

    返回形如：
        【当前关系】阶段：亲密（亲密伙伴）
        <阶段层文本>

        【你的性格底色：傲娇】
        <性格层文本>

        【这个组合的特有表现】
        <化学反应文本，若有>
    """
    try:
        name, role, stage_text = stage_from_affection(int(affection))
        bits = ['【当前关系】%s（%s）' % (name, role), stage_text]

        lay = persona_layer(personality)
        if lay:
            bits.append('')
            bits.append('【你的性格底色：%s】' % personality)
            bits.append(lay[0])
            bits.append('· 被夸时：%s' % lay[1])
            bits.append('· 被冷落时：%s' % lay[2])
            bits.append('· %s' % lay[3])
        else:
            bits.append('')
            bits.append('【性格】未设置（按平和自然的语气说话，不要刻意模仿某种性格）')

        chem = chemistry_layer(name, personality)
        if chem:
            bits.append('')
            bits.append('【这个组合的特有表现】')
            bits.append(chem)
        return '\n'.join(bits)
    except Exception as _exc:
        # 落痕：矩阵拼不出来时退回「只给阶段文本」，不让人设整体消失
        _log_aff.debug('build_relationship_matrix 失败（%s），退回阶段文本', _exc)
        try:
            return stage_from_affection(int(affection))[2]
        except Exception as _exc2:
            # 落痕：连阶段文本都取不到时返回空串（由调用方决定怎么降级）。
            # 静默护栏要求「吞之前说一声」—— 这条是 2026-10-31 被它抓出来的。
            _log_aff.debug('build_relationship_matrix 退回阶段文本也失败（%s）', _exc2)
            return ''
