# -*- coding: utf-8 -*-
"""
affection_ui.py — 好感度关系面板（Phase 1：展示；动效 Phase 2）

「❤️ 关系」面板：好感度进度条 + 关系阶段 + 等级/XP + 称号 + 统计。
LiveGalGame 式可视化（变化动效 +N↑ 在 Phase 2 与余额气泡一起做）。
"""
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel,
                               QProgressBar, QPushButton, QScrollArea, QWidget, QFrame,
                               QGraphicsOpacityEffect, QListWidget, QListWidgetItem,
                               QLineEdit, QComboBox, QTextBrowser)   # v6.63 搜索框 / 2026-11-27 日记
from PySide6.QtCore import (Qt, QPropertyAnimation, QPoint, QEasingCurve,
                            QSequentialAnimationGroup, QParallelAnimationGroup)

import logging

import pet_diary
from affection_engine import (AFFECTION_MAX, AFFECTION_INIT, xp_for_level,
                               stage_from_affection, TRAITS, TRAIT_HIGH,
                               TRAIT_LOW)   # 2026-11-27 P0 性情/心境

_log = logging.getLogger('pet.affection_ui')


from pet_theme import color as T      # v6.58 主题化
import pet_theme as _pt               # v6.58 A2-2：订阅主题变化

_OPEN_DIALOGS = []                    # 已打开的关系面板/回忆相册


def memories_qss():
    """回忆相册样式（颜色取自主题 token）"""
    return ("QDialog { background:%s; }" % T('ui_bg')
            + "QLabel { color:%s; font-size:13px; }" % T('ui_text')
            + "QListWidget { background:%s; color:%s; border:1px solid %s;" % (T('ui_input_bg'), T('ui_text'), T('ui_border'))
            + " border-radius:8px; font-size:13px; }"
            + "QListWidget::item { padding:8px; border-bottom:1px solid %s; }" % T('ui_btn_alt')
            + "QListWidget::item:selected { background:%s; }" % T('ui_btn_hover'))


def relation_qss():
    """关系面板样式（颜色取自主题 token）"""
    return ("QDialog { background:%s; }" % T('ui_bg')
            + "QLabel { color:%s; font-size:13px; }" % T('ui_text')
            + "QProgressBar { border:1px solid %s; border-radius:6px; background:%s; height:16px; text-align:center; }"
              % (T('ui_border'), T('ui_input_bg'))
            + "QProgressBar::chunk { background:%s; border-radius:6px; }" % T('ui_red')
            + "QPushButton { background:%s; color:%s; border:none; border-radius:6px; padding:6px 14px; }"
              % (T('ui_btn_bg'), T('ui_text'))
            + "QPushButton:hover { background:%s; }" % T('ui_btn_hover')
            + "QFrame#card { background:%s; border-radius:10px; }" % T('ui_board_bg'))


def diary_qss():
    """日记窗口样式（复用主题 token，不新造颜色）"""
    return ("QDialog { background:%s; }" % T('ui_bg')
            + "QLabel { color:%s; font-size:13px; }" % T('ui_text')
            + "QComboBox, QTextBrowser { background:%s; color:%s; border:1px solid %s;"
              " border-radius:8px; font-size:13px; }"
              % (T('ui_input_bg'), T('ui_text'), T('ui_border'))
            + "QPushButton { background:%s; color:%s; border:none; border-radius:6px;"
              " padding:6px 14px; }" % (T('ui_btn_bg'), T('ui_text'))
            + "QPushButton:hover { background:%s; }" % T('ui_btn_hover'))


def _apply_relation_theme(dlg):
    """重刷关系面板（含内部几个内联样式的标签）"""
    try:
        dlg.setStyleSheet(relation_qss())
        dlg.lb_title.setStyleSheet('font-size:16px; font-weight:bold; color:%s;' % T('ui_text_strong'))
        dlg.lb_stage.setStyleSheet(
            'background:%s; color:%s; border-radius:9px; padding:2px 10px; font-size:12px;'
            % (T('ui_btn_hover'), T('ui_text_strong')))
        dlg.lb_stats.setStyleSheet('color:%s; font-size:12px;' % T('ui_text_dim'))
    except Exception:
        pass


def refresh_open():
    """v6.58：主题变化时重刷已打开的面板"""
    alive = []
    for w in list(_OPEN_DIALOGS):
        try:
            if not w.isVisible():
                continue
            fn = getattr(w, 'apply_theme', None)
            if callable(fn):
                fn()
            alive.append(w)
        except RuntimeError:
            continue
        except Exception:
            continue
    _OPEN_DIALOGS[:] = alive


_pt.subscribe(refresh_open)


class MemoriesDialog(QDialog):
    """回忆相册：按时间线浏览共同经历（v6.30 Phase3）"""

    _EMOJI = {'milestone': '🏆', 'event': '✨', 'user_mark': '📌', 'memory': '🧠'}

    def __init__(self, memories, role: str, role_name: str, parent=None, searcher=None):
        super().__init__(parent)
        self.memories = memories
        self.role = role
        self.searcher = searcher          # v6.63：传进来就能搜「共同经历 / 记住的事」
        self.setWindowTitle(f'📖 回忆相册 · {role_name}')
        self.resize(380, 480)
        self.setStyleSheet(memories_qss())                  # v6.58 主题化
        self.apply_theme = lambda: self.setStyleSheet(memories_qss())
        _OPEN_DIALOGS.append(self)
        lay = QVBoxLayout(self)
        self.lb_count = QLabel('')
        lay.addWidget(self.lb_count)
        # v6.63：搜索框（本地检索，即时；清空回到完整时间线）
        self.ed_search = QLineEdit()
        self.ed_search.setPlaceholderText('搜「共同经历 / 记住的事」…')
        self.ed_search.setClearButtonEnabled(True)
        self.ed_search.textChanged.connect(lambda *_: self._apply_search())
        self.ed_search.setEnabled(bool(searcher))
        if not searcher:
            self.ed_search.setPlaceholderText('（本版未接入检索）')
        lay.addWidget(self.ed_search)
        self.list = QListWidget()
        lay.addWidget(self.list)
        self._refresh()

    def _apply_search(self):
        """v6.63：有关键词就走检索（事实 + 共同经历分组展示），没有就回到时间线"""
        try:
            q = self.ed_search.text().strip()
        except Exception:
            q = ''
        if not q or not self.searcher:
            self._refresh()
            return
        try:
            res = self.searcher(q) or {}
        except Exception as e:
            self.lb_count.setText('检索失败：%s' % str(e)[:60])
            self.list.clear()
            return
        facts = res.get('facts') or []
        events = res.get('events') or []
        self.lb_count.setText('🔍 「%s」命中 %d 条（事实 %d · 经历 %d）'
                              % (q, len(facts) + len(events), len(facts), len(events)))
        self.list.clear()
        for f in facts:
            text = ('🧠 ★%s %s' % (f.get('importance', 3), f.get('text', '')))
            if f.get('time'):
                text += '\n    （%s）' % f['time']
            it = QListWidgetItem(text)
            it.setToolTip(text)
            self.list.addItem(it)
        for e in events:
            aff = ('  ·  当时好感 %s' % e['affection_at']) if e.get('affection_at') is not None else ''
            text = '%s [%s]%s\n%s' % (self._EMOJI.get(e.get('type', 'event'), '✨'),
                                      e.get('time', ''), aff, e.get('title', ''))
            if e.get('detail'):
                text += '\n    %s' % e['detail']
            it = QListWidgetItem(text)
            it.setToolTip(text)
            self.list.addItem(it)
        if not facts and not events:
            it = QListWidgetItem('（没找到相关回忆，换个关键词试试）')
            self.list.addItem(it)

    def _refresh(self):
        items = self.memories.all(self.role)
        self.lb_count.setText(f'共 {len(items)} 条回忆' + ('（还没回忆，多聊聊就会有了）' if not items else ''))
        self.list.clear()
        for m in items:
            emoji = self._EMOJI.get(m.get('type', 'event'), '✨')
            time_s = m.get('time', '')
            title = m.get('title', '')
            detail = m.get('detail', '')
            aff = m.get('affection_at')
            aff_s = f'  ·  当时好感 {aff}' if aff is not None else ''
            text = f'{emoji} [{time_s}]{aff_s}\n{title}'
            if detail:
                text += f'\n    {detail}'
            item = QListWidgetItem(text)
            item.setToolTip(text)
            self.list.addItem(item)


class DiaryDialog(QDialog):
    """📔 日记：按天浏览 + 写今天的（2026-11-27 P2）

    ⚠ 日记**不经模型**生成（全部由当天真实素材拼成），所以这里不出现任何
      「正在生成…」之类的异步等待 —— 没有网络调用。
    """

    def __init__(self, engine, base_dir: str, memories, role: str, role_name: str,
                 parent=None, extra_materials=None):
        super().__init__(parent)
        self.base_dir = base_dir
        self.memories = memories
        self.role = role
        self.role_name = role_name
        #: 可选：调用方传 {'todos_done': [...], 'todos_overdue': [...], 'failures': [...]}
        self.extra = dict(extra_materials or {})
        self.setWindowTitle(f'📔 日记 · {role_name}')
        self.resize(520, 520)
        self.setStyleSheet(diary_qss())
        self.apply_theme = lambda: self.setStyleSheet(diary_qss())
        _OPEN_DIALOGS.append(self)

        lay = QVBoxLayout(self)
        row = QHBoxLayout()
        self.cb_day = QComboBox()
        self.cb_day.setMinimumWidth(150)
        self.cb_day.currentTextChanged.connect(lambda *_: self._show_day())
        row.addWidget(self.cb_day, 1)
        self.btn_today = QPushButton('写今天的日记')
        self.btn_today.clicked.connect(lambda: self._write_today())
        row.addWidget(self.btn_today)
        lay.addLayout(row)

        self.lb_hint = QLabel('')
        self.lb_hint.setStyleSheet('color:%s; font-size:12px;' % T('ui_text_dim'))
        lay.addWidget(self.lb_hint)

        self.view = QTextBrowser()
        lay.addWidget(self.view, 1)

        self._reload_days()
        self._update_hint()

    # ---------- 内部 ----------
    def _days(self):
        try:
            return pet_diary.list_days(self.base_dir)
        except Exception as exc:
            _log.ui.warning('列日记失败：%s', exc)
            return []

    def _reload_days(self, keep=None):
        days = self._days()
        cur = keep or (self.cb_day.currentText() if self.cb_day.count() else '')
        self.cb_day.blockSignals(True)
        self.cb_day.clear()
        self.cb_day.addItems(days or [])
        self.cb_day.blockSignals(False)
        if days:
            self.cb_day.setCurrentText(cur if cur in days else days[0])
        self._show_day()

    def _show_day(self):
        day = self.cb_day.currentText().strip()
        if not day:
            self.view.setPlainText('还没有日记。点右上角「写今天的日记」试试。')
            return
        text = pet_diary.read_day(self.base_dir, day)
        if not text:
            self.view.setPlainText('（这一天没有日记）')
            return
        # 日记文件是 Markdown（# 标题 / --- 分隔 / `素材` 脚注）。
        # 2026-11-28 实测：用 setPlainText 会把 # 、--- 和反引号原样显示出来，
        # 看起来像格式没生效。改用 setMarkdown；老版本 Qt 没有这个方法时退回纯文本。
        _md = getattr(self.view, 'setMarkdown', None)
        if callable(_md):
            _md(text)
        else:
            self.view.setPlainText(text)

    def _update_hint(self):
        """按钮文字随「今天有没有素材」变 —— 别让人点了才发现是空的。"""
        day = pet_diary.today_str()
        if pet_diary.exists(self.base_dir, day):
            self.btn_today.setText('今天已写过（会保留原稿）')
            self.lb_hint.setText('日记一天一份、只写一次：重写不会覆盖已有内容。')
            return
        try:
            mat = pet_diary.materials_from(
                self.memories, day, role=self.role,
                todos_done=self.extra.get('todos_done'),
                todos_overdue=self.extra.get('todos_overdue'),
                failures=self.extra.get('failures'))
            empty = pet_diary.is_empty(mat)
        except Exception as exc:
            _log.ui.warning('日记素材统计失败：%s', exc)
            empty = True
        if empty:
            self.btn_today.setText('写今天的日记（今天暂无素材）')
            self.lb_hint.setText('今天还没有可写的真实事件，写了会是「今天没什么特别的」。')
        else:
            self.btn_today.setText('写今天的日记')
            self.lb_hint.setText('日记只写当天真实发生的事，不会编造。')

    def _write_today(self):
        try:
            r = pet_diary.generate(
                self.base_dir, self.memories, self.role, role_name=self.role_name,
                todos_done=self.extra.get('todos_done'),
                todos_overdue=self.extra.get('todos_overdue'),
                failures=self.extra.get('failures'))
        except Exception as exc:
            _log.ui.warning('写日记失败：%s', exc)
            self.lb_hint.setText('写日记失败：%s' % str(exc)[:80])
            return
        if not r.get('ok'):
            self.lb_hint.setText('写日记失败：%s' % str(r.get('error') or '未知原因')[:80])
            return
        self._reload_days(keep=r.get('day'))
        self._update_hint()
        if r.get('skipped'):
            self.lb_hint.setText('今天已经写过，原稿保留。')

    def refresh(self):
        self._reload_days()
        self._update_hint()


class CostBubble(QLabel):
    """费用/好感度动画气泡：上浮渐隐（dsh-pet 余额气泡 + LiveGalGame 动效）"""

    # ⭐ D11-1（2026-10-11）：气泡两侧与边界的最小留白 ✓
    PAD = 6

    def __init__(self, parent, text: str, color: str = None):
        super().__init__(parent)
        self.setText(text)
        color = color or T('ui_accent_soft')          # v6.58 主题化：默认色也走 token
        self.setStyleSheet(
            f'color:{color}; font-size:12px; font-weight:bold; background:{T("ui_bubble_bg")};'
            f'border:1px solid {color}; border-radius:8px; padding:2px 8px;')
        # ⭐ D11-1（2026-10-11 修）：**允许换行** ✓ ＋ **限制最大宽度** ✓
        #   现象（Owner 实测）：对话框面板小的时候，气泡里的字**被吃掉** ✗
        #   根因：QLabel **默认不折行** ✗，气泡按整行文字撑到自然宽度 ✗
        #        ⇒ 超出父窗口右侧 ⇒ 被裁掉 ✗（调用方还按 `len(text)*6` 估宽 ✗ 中文/emoji 必偏）
        #   ⇒ 收在控件内部统一兜住 ✓（与 D11-2「门收到唯一出口」同一思路 ✓）
        self.setWordWrap(True)
        self._fit_width()
        self.adjustSize()
        self._op = QGraphicsOpacityEffect(self)
        self.setGraphicsEffect(self._op)
        self._pos_anim = QPropertyAnimation(self, b'pos', self)
        self._op_anim = QPropertyAnimation(self._op, b'opacity', self)
        self._finished = False

    def _fit_width(self):
        """⭐ D11-1：把最大宽度限制在父控件之内 ✓（留 PAD 边距 ✓）

        宽度上限只在「真的超出」时才起作用 ✓ —— 短文本仍按自然宽度显示 ✓
        （setWordWrap 单独用不会强制换行 ✓，必须配合最大宽度才有意义 ✓）
        """
        par = self.parentWidget()
        pw = int(par.width()) if par is not None else 0
        if pw > 0:
            self.setMaximumWidth(max(80, pw - 2 * self.PAD))

    def show_bubble(self, x: int, y: int, dy: int = -46, duration: int = 1400, hold_ms: int = 0):
        """从 (x,y) 上浮 dy 并渐隐，结束后销毁自己。

        hold_ms > 0 时先原地静止 hold_ms 毫秒再开始上浮渐隐 —— 费用/好感这类数字
        一闪而来看不清（v6.61：使用者反馈「一秒钟之内就没了」）。
        """
        # ⭐ D11-1（2026-10-11）：显示前**按当前父宽重算** ✓（父可能已 resize ✓）+ **夹取位置** ✓
        #   ⛔ 不能只信调用方给的 x ✗（它按 `len(text)*6` 估宽，中文/emoji 必偏 ✓）
        self._fit_width()
        self.adjustSize()
        # ⭐ 这里刻意**不包 try/except** ✗ —— 上面全部是无副作用算术与 Qt 取值 ✓，不会抛 ✓，
        #   而 `except: pass` 会被静默护栏判红 ✓（`tests/test_silent_guard.py` ✓）——
        #   「不落痕的失败」比「失败」更危险 ✓，所以宁可让真实异常照常冒泡 ✓。
        _par = self.parentWidget()
        x, y, dy = int(x), int(y), int(dy)
        _pw = int(_par.width()) if _par is not None else 0
        _ph = int(_par.height()) if _par is not None else 0
        _w, _h = int(self.width()), int(self.height())
        if _pw > 0:
            x = max(self.PAD, min(x, max(self.PAD, _pw - _w - self.PAD)))
        if _ph > 0:
            # 上浮终点是 y+dy（dy 为负 ⇒ 向上）✓ ⇒ 保证起止都在父控件内 ✓
            _top = min(y, y + dy)
            _bot = max(y, y + dy) + _h
            if _bot > _ph:
                y = max(self.PAD, y - (_bot - _ph))
            if _top < 0:
                y = y - _top
        self.move(x, y)
        self.show()
        self.raise_()
        self._pos_anim.stop()
        self._op_anim.stop()
        self._pos_anim.setDuration(duration)
        self._pos_anim.setStartValue(QPoint(x, y))
        self._pos_anim.setEndValue(QPoint(x, y + dy))
        self._pos_anim.setEasingCurve(QEasingCurve.OutCubic)
        self._op_anim.setDuration(duration)
        self._op_anim.setStartValue(1.0)
        self._op_anim.setEndValue(0.0)
        self._pos_anim.finished.connect(self._on_done)
        if hold_ms > 0:
            # 静止段：文字保持满不透明度，读完再上浮渐隐
            fade = QParallelAnimationGroup(self)
            fade.addAnimation(self._pos_anim)
            fade.addAnimation(self._op_anim)
            self._group = QSequentialAnimationGroup(self)
            self._group.addPause(int(hold_ms))
            self._group.addAnimation(fade)
            self._group.start()
        else:
            self._pos_anim.start()
            self._op_anim.start()

    def _on_done(self):
        if not self._finished:
            self._finished = True
            self.deleteLater()


class RelationDialog(QDialog):
    """好感度关系面板"""

    def __init__(self, engine, role: str, role_name: str, parent=None):
        super().__init__(parent)
        self.engine = engine
        self.role = role
        self.role_name = role_name
        self.setWindowTitle(f'❤️ 关系 · {role_name}')
        self.setMinimumWidth(340)
        self.setStyleSheet(relation_qss())                  # v6.58 主题化
        self._build()
        self.refresh()

    def _build(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 16, 16, 16)
        lay.setSpacing(10)

        # 角色名 + 阶段徽章
        head = QHBoxLayout()
        self.lb_title = QLabel(f'{self.role_name} · 关系')
        self.lb_title.setStyleSheet(
            'font-size:16px; font-weight:bold; color:%s;' % T('ui_text_strong'))   # v6.58 主题化
        self.lb_stage = QLabel('')
        self.lb_stage.setStyleSheet(
            'background:%s; color:%s; border-radius:9px; padding:2px 10px; font-size:12px;'
            % (T('ui_btn_hover'), T('ui_text_strong')))                          # v6.58 主题化
        head.addWidget(self.lb_title)
        head.addStretch(1)
        head.addWidget(self.lb_stage)
        lay.addLayout(head)

        # 好感度卡片
        card1 = QFrame()
        card1.setObjectName('card')
        c1 = QVBoxLayout(card1)
        c1.setContentsMargins(12, 10, 12, 10)
        self.lb_aff = QLabel('好感度')
        self.pb_aff = QProgressBar()
        self.pb_aff.setRange(0, AFFECTION_MAX)
        self.pb_aff.setValue(AFFECTION_INIT)
        self.pb_aff.setFormat('%v / %m')
        c1.addWidget(self.lb_aff)
        c1.addWidget(self.pb_aff)
        lay.addWidget(card1)

        # 等级卡片
        card2 = QFrame()
        card2.setObjectName('card')
        c2 = QVBoxLayout(card2)
        c2.setContentsMargins(12, 10, 12, 10)
        self.lb_level = QLabel('等级')
        self.pb_xp = QProgressBar()
        self.pb_xp.setFormat('')
        c2.addWidget(self.lb_level)
        c2.addWidget(self.pb_xp)
        # 2026-11-28：近况一行（阶段按它算，不能只藏在 tooltip 里）
        self.lb_recency = QLabel('')
        self.lb_recency.setStyleSheet('color:%s; font-size:12px;' % T('ui_text_dim'))
        c2.addWidget(self.lb_recency)
        lay.addWidget(card2)

        # 称号 + 统计
        card3 = QFrame()
        card3.setObjectName('card')
        c3 = QVBoxLayout(card3)
        c3.setContentsMargins(12, 10, 12, 10)
        self.lb_titles = QLabel('称号：无')
        self.lb_titles.setWordWrap(True)
        self.lb_stats = QLabel('')
        self.lb_stats.setStyleSheet('color:%s; font-size:12px;' % T('ui_text_dim'))   # v6.58 主题化
        c3.addWidget(self.lb_titles)
        c3.addWidget(self.lb_stats)
        lay.addWidget(card3)

        # 性情 + 心境（2026-11-27 P0）。⛔ 这两条目前**只展示、不进 prompt**：
        #   进 prompt 要先过「同档离散度 vs 档间差」那套实验（见设计方案 §四）。
        #   UI 上必须写明这一点，否则用户以为已经影响了对话。
        card4 = QFrame()
        card4.setObjectName('card')
        c4 = QVBoxLayout(card4)
        c4.setContentsMargins(12, 10, 12, 10)
        self.lb_traits = QLabel('性情：—')
        self.lb_traits.setWordWrap(True)
        self.lb_mood = QLabel('心境：—')
        self.lb_mood.setStyleSheet('color:%s; font-size:12px;' % T('ui_text_dim'))
        c4.addWidget(self.lb_traits)
        c4.addWidget(self.lb_mood)
        lay.addWidget(card4)

        # v6.58 主题化：登记本窗口，切主题时重刷
        self.apply_theme = lambda: _apply_relation_theme(self)
        _OPEN_DIALOGS.append(self)

        # 刷新按钮
        btn_refresh = QPushButton('🔄 刷新')
        btn_refresh.clicked.connect(self.refresh)
        lay.addWidget(btn_refresh, alignment=Qt.AlignHCenter)

    # ---------- 数据刷新 ----------
    def refresh(self):
        snap = self.engine.snapshot(self.role)
        stage_name = snap['stage']
        self.lb_stage.setText(stage_name)
        # 2026-11-28：徽章改按「近况」算，必须说清楚，否则「200/200 配熟悉」会被当成坏掉
        _old_stage = snap.get('stage_by_affection') or stage_name
        _days = snap.get('recent_active_days')
        _eng = snap.get('engagement')
        _grace = bool(snap.get('recency_grace'))
        _st = snap.get('stats') or {}
        _has_hist = (int(_st.get('tasks', 0)) + int(_st.get('games', 0))
                     + int(_st.get('companion_min', 0))) > 0 or int(snap['affection']) > AFFECTION_INIT
        # tooltip 与下面那行必须同一个口径，不能一个说「0 天互动」一个说「沿用累计」
        _tip = "关系定位：%s" % snap['stage_role']
        if _grace:
            _tip += "\n阶段按「近 30 天活跃」算，但近况算法刚启用：30 天内先沿用累计好感"
        else:
            _tip += "\n阶段按「近 30 天活跃」算（近 30 天有 %s 天互动）" % _days
        if _old_stage != stage_name:
            _tip += "\n累计好感 %d 分对应「%s」—— 那是资历，不是现在的近况" % (
                snap['affection'], _old_stage)
        self.lb_stage.setToolTip(_tip)
        # 盘面上也要给一行，不只藏在 tooltip 里
        if _grace and not _has_hist:
            # 全新角色：说「宽限期」没意义，它只是还没有任何经历
            self.lb_recency.setText('近况：还没有互动记录')
        elif _grace:
            self.lb_recency.setText('近况：刚启用近况算法，30 天内先沿用累计好感')
        elif _days is not None:
            self.lb_recency.setText(
                '近况：近 30 天有 %d 天互动（活跃度 %.0f%%）' % (_days, (_eng or 0) * 100))
        else:
            self.lb_recency.setText('')

        aff = snap['affection']
        self.pb_aff.setValue(aff)
        self.lb_aff.setText(f'好感度 {aff} / {AFFECTION_MAX}')

        lv = snap['level']
        need = snap['next_level_xp']
        self.lb_level.setText(f'等级 Lv.{lv} · 距下一级还需 {need} XP')
        # 当前级内进度：已过部分 / 本级跨度
        cur_start = xp_for_level(lv)
        next_start = xp_for_level(lv + 1)
        span = max(1, next_start - cur_start)
        done = max(0, min(span, snap['xp'] - cur_start))
        self.pb_xp.setRange(0, span)
        self.pb_xp.setValue(done)
        self.pb_xp.setFormat(f'XP {snap["xp"]}')

        titles = snap['titles']
        self.lb_titles.setText('称号：' + (' / '.join(titles) if titles else '暂无'))

        st = snap['stats']
        self.lb_stats.setText(
            f'任务完成 {st.get("tasks", 0)} · 小游戏 {st.get("games", 0)} 局'
            f' · 陪伴 {st.get("companion_min", 0) // 60} 小时')
        # 2026-11-28：Pro 角色从没用过时好感=初始值、统计全 0。
        #   ⛔ 不解释的话，用户切过去会以为「数据丢了」。
        _tot = (int(st.get('tasks', 0)) + int(st.get('games', 0))
                + int(st.get('companion_min', 0)))
        if _tot == 0 and int(snap['affection']) == AFFECTION_INIT:
            self.lb_stats.setText(
                '刚开始：还没有共同经历（每个角色的好感度独立计算，'
                '这个角色第一次被使用）')

        # 性情 + 心境（2026-11-27 P0）。缺字段时显示「—」而不是崩（老存档/旧快照）
        try:
            tr = snap.get('traits') or {}
            bits = []
            for axis, label, hi_word, lo_word in TRAITS:
                v = int(tr.get(axis, 50))
                if v >= TRAIT_HIGH:
                    bits.append(f'{label}{hi_word}（{v}）')
                elif v <= TRAIT_LOW:
                    bits.append(f'{label}{lo_word}（{v}）')
                else:
                    bits.append(f'{label}居中（{v}）')
            self.lb_traits.setText('性情：' + ('｜'.join(bits) if bits else '—'))
            self.lb_mood.setText(
                f'心境：{snap.get("mood_label", "—")}'
                f'（{snap.get("mood", 0):+.1f}）· 仅影响语气，尚在观察期')
        except Exception as exc:      # 展示层失败不该让整个面板打不开
            _log.ui.warning('关系面板性情段渲染失败：%s', exc)
            self.lb_traits.setText('性情：—')
            self.lb_mood.setText('心境：—')
