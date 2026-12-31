"""迷你悬浮窗。

旧形态是 460×196 的"小主窗口"：卡片外框 + 常驻按钮栏 + 强制置顶。摆在桌面上
就是一块醒目的深色方块，和"只想安静看一眼快讯"的诉求相反。

现在只有**一种形态**：细长快讯条。

- **宽 380、高度固定**。高度不随内容变化——跟着内容跳会把右下角锚点带着抖，
  翻页时很难受。**正文太长不再省略**，在固定高度的正文框里用滚轮上下滚动看
  完整内容。按钮栏**恒定占位**，悬停也不改变窗口高度。
- **正文可全选复制**。鼠标直接在正文上拖选、``Ctrl+A`` 全选、``Ctrl+C`` 复制，
  右键菜单也有「全选正文 / 全选并复制正文」。
- **文字上只选字，空白处按下即拖**。正文（QTextEdit）里点在**实际字符上**无论
  按多久都只选字/复制，不抢拖动；行末右侧空白、行间与下方留白、时间行、价格
  卡片、按钮栏空白处按下即可拖窗口；按钮本身专用于长按连翻。
- **平时半透明，仅鼠标悬停时真正全实**。``mini_opacity`` 决定平时有多淡
  （设成 0 也有 0.25 的下限，不会真的消失）。只要鼠标离开窗口，哪怕窗口仍有
  焦点也立刻恢复透明；悬停时窗口透明度拉到 1.0 **并且** 底板换成不带 alpha
  的纯色——只做前者的话，底板自身的 alpha 会让桌面继续透出来，看着就是"没变实"。
- **按钮栏悬停才浮出**，移开立刻收回。右键菜单里保留全部操作，不展开也能用。
- **悬停状态有兜底轮询**。只在光标下 ``show()``、或几何变化吞掉 enter/leave
  时，事件会丢；这里按真实光标位置周期校正，丢了也能自愈。
- **不抢焦点**。鼠标滑过不再 ``setFocus()``，不会把键盘焦点从你正在用的
  窗口上抢走；需要键盘翻页时点一下即可。
- **配色降噪**。正文用次要亮度、底色半透明、边框几乎不可见，不使用强调色
  与红绿。

对外接口（信号、按钮属性名、导航方法、``news_history`` / ``price_cards`` 等
属性）全部保持不变，既有调用方与测试无需调整。
"""

from __future__ import annotations

import ctypes
import logging
import sys
import time

from PyQt6.QtCore import (QEasingCurve, QEvent, QPoint, QPropertyAnimation, Qt,
                          QTimer, pyqtSignal)
from PyQt6.QtGui import (QColor, QCursor, QFont, QFontMetrics, QKeySequence,
                         QPalette, QShortcut)
from PyQt6.QtWidgets import (QAbstractButton, QApplication, QFrame,
                             QGraphicsOpacityEffect, QHBoxLayout, QLabel, QMenu,
                             QMessageBox, QScrollBar, QStackedWidget, QTextEdit,
                             QToolTip, QVBoxLayout, QWidget)

from ..config import AppConfig
from ..models import INST_BY_CODE, normalize_news
from ..net import DEFAULT_PAGE_SIZE
from ..widgets.buttons import IconButton, TextButton
from ..widgets.common import make_tag_badges, set_prop
from ..widgets.price_card import PriceCard, SparklineWidget
from ..widgets.scroll import HorizontalWheelScrollArea
from ..workers import OlderNewsLoaderThread
from .price_detail_dialog import PriceDetailDialog

log = logging.getLogger(__name__)

# 迷你窗空闲时的默认透明度（可被设置覆盖）。
MINI_MODE_DEFAULT_OPACITY = 0.6
# 空闲时的透明度下限。设成 0 也不允许真的隐形——完全隐形等于把窗口变成
# "幽灵"，用户会以为程序崩了，也没法把鼠标移上去唤醒它。
MIN_IDLE_OPACITY = 0.25
# 位置指示器最多显示多少条（超出用省略）。
MAX_HISTORY = 1000  # 默认兜底值，运行时实际上限跟随设置的 max_cards（self.max_cards）

# ── 尺寸令牌 ────────────────────────────────────────────────────────── #
# 宽度固定；高度也固定——窗口高度随内容跳来跳去会把整个右下角锚点带着抖，
# 翻页时非常难受。所以正文按固定高度能放下的行数折行，放不下才收尾省略。
MINI_WIDTH = 380
# 快讯视图固定高度。
# 顶部一行时间（13px）+ 间距 1px + 8 行正文（17px/行）+ CHROME_PAD 16 = 166。
# **不显示来源**（"新浪7x24财经"）：整个应用本来就是新浪 7x24，那行字纯属冗余，
# 还要占宽度。时间是有用信息，必须留。想看更长就调大这个值。
NEWS_CONTENT_H = 166
# 实盘视图：价格卡片固定 96 高，外加外框内边距。
# 实盘视图内容高度。要保证「卡片 96 + 横向滚动条 ~10」全部放得下且不被裁：
# 窗口高 = 本值 + BAR_H，而 stacked 实际拿到的 = 本值 - 14（外框 2 + 内边距 10
# + 间距 2）。因此本值取 128 → stacked 114 → 扣掉横向滚动条约 10px 后视口还有
# 约 104px，足够放下 96px 卡片。之前 120 会让卡片底部折线图被裁掉一截。
PRICE_CONTENT_H = 128
# 按钮栏占位高度。**恒定占位**，不随悬停增减——窗口高度一变，右下角锚点就会
# 跟着抖，而且几何变化可能让 Windows 重新派发 enter/leave，把刚设好的不透明
# 又打回去。所以按钮栏始终占着这块高度，只是空闲时不显示里面的按钮。
BAR_H = 26
# 迷你窗里按钮栏的按钮尺寸（比主窗口小一档，降低存在感）。
MINI_ICON_SIZE = 20
# 顶部一行右侧「放大 / 关闭」图标尺寸（更小，不压住时间行）。
TOP_ICON_SIZE = 18
# 窗口外框 1px×2 + 内容区上下内边距 5px×2，再留 4px 余量防止末行贴边被裁。
CHROME_PAD = 16
# 时间行与正文之间的间距。
TICKER_GAP = 1
# 悬停兜底轮询间隔（毫秒）。
HOVER_POLL_MS = 150
# 非正文区域按住进入「拖动窗口」模式的判定时长（毫秒）与触发位移阈值（像素）。
# 正文区专用于选字，不参与拖窗判定。
LONG_PRESS_MS = 300
LONG_PRESS_MOVE_SLOP = 8
# Win32 原生鼠标状态轮询间隔（毫秒）：绕开 Qt 事件投递路径，保证真实鼠标长按必生效。
DRAG_POLL_MS = 16


def wrap_text(text: str, font: QFont, width: int) -> list[str]:
    """把文本按可用宽度折行，返回全部行（不截断）。

    不用 ``QTextLayout`` 是因为它对"断在哪"这件事不给直接答案，而这里需要
    一个稳定、可预测的结果：逐字符累积宽度找到每行能放下的最大前缀，够用
    且不会随平台字体微调而跳变。
    """
    flat = " ".join(str(text or "").split())
    if not flat or width <= 0:
        return [flat] if flat else []

    metrics = QFontMetrics(font)
    lines: list[str] = []
    rest = flat
    while rest:
        if metrics.horizontalAdvance(rest) <= width:
            lines.append(rest)
            break
        # 二分找能塞进一行的最大前缀
        lo, hi = 1, len(rest)
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if metrics.horizontalAdvance(rest[:mid]) <= width:
                lo = mid
            else:
                hi = mid - 1
        cut = max(1, lo)
        lines.append(rest[:cut])
        rest = rest[cut:].lstrip()
    return lines


def elide_to_lines(text: str, font: QFont, width: int, max_lines: int) -> str:
    """折成至多 ``max_lines`` 行，最后一行放不下时用省略号收尾。

    迷你窗默认**不用**这个函数（正文要完整显示）；保留它是为了让"超长内容
    兜底"这条路径仍然可用。
    """
    lines = wrap_text(text, font, width)
    if len(lines) <= max_lines:
        return "\n".join(lines)
    kept = lines[:max_lines]
    metrics = QFontMetrics(font)
    kept[-1] = metrics.elidedText(
        " ".join(lines[max_lines - 1:]), Qt.TextElideMode.ElideRight, width
    )
    return "\n".join(kept)



def compact_time(raw: str) -> str:
    """把 ``2026-12-23 14:32:10`` 压成 ``14:32``，省掉一整行宽度。"""
    text = str(raw or "").strip()
    if not text:
        return ""
    tail = text.split(" ")[-1]
    parts = tail.split(":")
    if len(parts) >= 2 and parts[0].isdigit() and parts[1].isdigit():
        return f"{parts[0]}:{parts[1]}"
    return text


class MiniTicker(QWidget):
    """一条快讯的极简呈现：一行时间 + 可滚动/可选择的正文区。

    - **只显示时间，不显示来源**——整个应用本身就是新浪 7x24，来源是冗余信息。
    - **窗口高度恒定**，正文用只读 ``QTextEdit`` 承载：按宽度自动折行，**内容
      太长就用滚轮上下滚动看完整**，不再用省略号把后面的内容切掉。
    - 正文支持**鼠标直接拖选**、``Ctrl+A`` 全选、``Ctrl+C`` 复制；右键菜单还有
      「全选正文」「全选并复制」。
    """

    body_menu_requested = pyqtSignal(object)  # 参数为全局坐标 QPoint

    def __init__(self, news_data: dict, parent=None):
        super().__init__(parent)
        self.setObjectName("MiniTicker")
        self.news_data = news_data

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(TICKER_GAP)

        # 时间行：只显示时间与标签，不显示来源（整个应用就是新浪 7x24）
        time_row = QHBoxLayout()
        time_row.setContentsMargins(0, 0, 0, 0)
        time_row.setSpacing(5)
        self.time_label = QLabel(compact_time(news_data.get("time", "")))
        self.time_label.setObjectName("MiniTickerTime")
        time_row.addWidget(self.time_label)
        # 标签徽章（「焦点」最前），不增加窗口高度
        self.tag_badges = make_tag_badges(
            news_data.get("tags"), parent=self,
            object_name="MiniTickerTag", max_tags=3,
        )
        for badge in self.tag_badges:
            time_row.addWidget(badge)
            time_row.setAlignment(badge, Qt.AlignmentFlag.AlignVCenter)
        time_row.addStretch(1)
        layout.addLayout(time_row)

        self.body_edit = QTextEdit()
        self.body_edit.setObjectName("MiniTickerBody")
        self.body_edit.setReadOnly(True)
        self.body_edit.setFrameShape(QFrame.Shape.NoFrame)
        self.body_edit.setFrameShadow(QFrame.Shadow.Plain)
        self.body_edit.setLineWrapMode(QTextEdit.LineWrapMode.WidgetWidth)
        # 纵向可滚（内容多就能往下翻），横向永不出现滚动条（保证折行）
        self.body_edit.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.body_edit.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.body_edit.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
            | Qt.TextInteractionFlag.TextSelectableByKeyboard
        )
        self.body_edit.viewport().setAutoFillBackground(False)
        # 选中色：palette 里同时设 Active/Inactive，避免窗口没焦点时选区变淡
        from .. import theme as _theme
        pal = self.body_edit.palette()
        hl_color = QColor(_theme.SELECTION_BG)
        text_color = QColor("#ffffff")
        for group in (QPalette.ColorGroup.Active, QPalette.ColorGroup.Inactive):
            pal.setColor(group, QPalette.ColorRole.Highlight, hl_color)
            pal.setColor(group, QPalette.ColorRole.HighlightedText, text_color)
        self.body_edit.setPalette(pal)
        # 滚到顶/底就让滚轮事件冒泡回主窗，不吞掉翻页手感之外的操作
        self.body_edit.setTabChangesFocus(True)
        # 正文区右键交给外层窗口统一弹菜单（默认 QTextEdit 只给英文菜单）
        self.body_edit.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.body_edit.customContextMenuRequested.connect(self._on_body_menu)
        layout.addWidget(self.body_edit, 1)

        self._plain = news_data.get("plain") or news_data.get("rich_text", "")
        self.refresh()

    def max_body_lines(self) -> int:
        """视口当前大约能容纳几行正文（供测试与诊断参考）。"""
        self.body_edit.ensurePolished()
        line_h = max(1, self.body_edit.fontMetrics().lineSpacing())
        _w, h = self.body_view_size()
        return max(1, h // line_h)

    def refresh(self, width: int | None = None) -> None:
        """把正文写进编辑框（全文写入，不截断；滚动由 QTextEdit 负责）。"""
        if self.body_edit.toPlainText() != self._plain:
            self.body_edit.setPlainText(str(self._plain))
            self.body_edit.verticalScrollBar().setValue(0)

    def plain_text(self) -> str:
        return str(self._plain)

    def shown_text(self) -> str:
        """正文区里当前全部文本（用于测试核对是否完整）。"""
        return self.body_edit.toPlainText()

    def select_all_body(self) -> None:
        self.body_edit.selectAll()
        self.body_edit.setFocus(Qt.FocusReason.ShortcutFocusReason)

    def copy_body(self, selection_only: bool = False) -> str:
        """复制正文到剪贴板，返回复制的内容（便于测试断言）。

        ``selection_only=False`` 时：有选区复制选区，没选区直接复制全文——
        这样用户一键右键「全选并复制」总是拿得到完整内容。
        """
        if selection_only:
            text = self.body_edit.textCursor().selectedText()
        else:
            cursor = self.body_edit.textCursor()
            text = (cursor.selectedText() if cursor.hasSelection()
                    else self.body_edit.toPlainText())
        text = (text or "").replace("\u2029", "\n")
        if text:
            # Windows 剪贴板偶发被其他程序短暂占用，setText 会静默失败；重试几次
            cb = QApplication.clipboard()
            for _ in range(5):
                cb.setText(text)
                if cb.text() == text:
                    break
                QApplication.processEvents()
                time.sleep(0.02)
        return text

    def body_view_size(self) -> tuple[int, int]:
        """正文视口的可用尺寸（宽、高）。

        窗口**还没 show 出来时 Qt 尚未布局**，``viewport()`` 会停在 QTextEdit 的
        默认值 640×480，直接拿来判断"是否需要滚动"会得到错误结论。这里在尺寸
        明显不合法时回退到固定布局公式，保证任何时刻结果都一致。
        """
        self.body_edit.ensurePolished()
        self.time_label.ensurePolished()
        vp = self.body_edit.viewport().size()
        w = vp.width() if 0 < vp.width() < MINI_WIDTH else MINI_WIDTH - 14
        time_h = self.time_label.sizeHint().height()
        h_formula = NEWS_CONTENT_H - CHROME_PAD - time_h - TICKER_GAP
        h = vp.height() if 0 < vp.height() <= h_formula + 24 else h_formula
        return max(1, w), max(1, h)

    def content_height_px(self) -> int:
        """正文折行后的像素总高（用临时文档测量，不动界面上的文档）。"""
        from PyQt6.QtGui import QTextDocument, QTextOption

        w, _ = self.body_view_size()
        doc = QTextDocument()
        doc.setDefaultFont(self.body_edit.font())
        opt = doc.defaultTextOption()
        opt.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        doc.setDefaultTextOption(opt)
        doc.setPlainText(self.body_edit.toPlainText())
        doc.setTextWidth(float(w))
        return int(doc.size().height())

    def needs_vertical_scroll(self) -> bool:
        """内容是否比视口高（需要上下滚动才能看全）。"""
        _w, h = self.body_view_size()
        return self.content_height_px() > h + 2

    def _on_body_menu(self, pos) -> None:
        self.body_menu_requested.emit(self.body_edit.mapToGlobal(pos))



class MiniNewsWindow(QWidget):
    """右下角悬浮快讯条：一次只看一条快讯，或一排实时价格卡片。"""

    return_to_normal_mode = pyqtSignal()
    clear_news_requested = pyqtSignal()
    fetch_now_requested = pyqtSignal()
    # 用户在迷你窗切换「仅焦点 / 全部」时通知主窗口同步（参数为新的 focus_only）
    focus_only_changed = pyqtSignal(bool)
    # 迷你窗手动加载到新的更早快讯后发出（参数为本批新增规范化列表），供主窗口同步
    older_news_loaded = pyqtSignal(list)

    def __init__(self, parent=None, default_opacity: float = MINI_MODE_DEFAULT_OPACITY,
                 config: AppConfig | None = None):
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)

        self.default_opacity = default_opacity
        self.old_pos = None
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        cfg = config or AppConfig.load()
        self.price_interval = cfg.price_interval
        self.price_node_count = cfg.price_node_count
        self.price_card_order = list(cfg.price_card_order)
        # 焦点筛选：all_news_history 存全量，news_history 存当前过滤视图（新→旧）
        self.focus_only = bool(cfg.focus_only)
        # 历史保留上限跟随设置里的「历史保留条数」（max_cards），不再写死 1000
        self.max_cards = int(getattr(cfg, "max_cards", None) or MAX_HISTORY)
        self.all_news_history: list[dict] = []
        # 「加载更早」分页状态：仅明确单次点击 / 右键菜单触发，长按连翻绝不联网
        self.older_page = 2
        self._has_more_older = True
        self._loading_older = False
        self._older_thread: OlderNewsLoaderThread | None = None
        self._older_gen = 0  # 清空新闻时递增，丢弃迟到的分页回调

        # 长按连翻：两个定时器——单击只翻一条，按住超过 _initial_delay 才
        # 开始按 _repeat_interval 连翻。没有初始延迟的话，轻点一下也会
        # 立刻进入连翻，手感过于敏感。
        self._initial_delay = QTimer(self)
        self._initial_delay.setSingleShot(True)
        self._initial_delay.setInterval(400)
        self._initial_delay.timeout.connect(self._begin_repeat)

        self._auto_timer = QTimer(self)
        self._auto_timer.setInterval(250)
        self._auto_timer.timeout.connect(self._on_auto_repeat)
        self._auto_action: str | None = None

        self.current_card: MiniTicker | None = None
        self.empty_label: QLabel | None = None
        self.news_history: list[dict] = []
        self.current_index = 0

        self.price_cards: dict[str, PriceCard] = {}
        self.price_data: dict[str, dict] = {}
        self._price_dialogs: dict[str, PriceDetailDialog] = {}
        self.current_view = 0  # 0=快讯, 1=实盘

        # 行情停滞检测：超过阈值没拿到新报价时，卡片与折线图标出「停滞」
        self._stale_check = QTimer(self)
        self._stale_check.setInterval(5000)
        self._stale_check.timeout.connect(self._refresh_price_staleness)
        self._stale_check.start()

        self._hovered = False
        self._fade: QPropertyAnimation | None = None

        # 悬停兜底轮询。
        #
        # 只靠 enterEvent/leaveEvent 是不够的：窗口在光标正下方 ``show()`` 出来
        # 时不会补发 enter，几何变化后 Windows 也可能把事件吞掉。表现就是
        # "鼠标明明在上面，窗口却还是半透明"。这里用真实光标位置周期校正一次，
        # 事件丢了也能自愈。
        self._hover_poll = QTimer(self)
        self._hover_poll.setInterval(HOVER_POLL_MS)
        self._hover_poll.timeout.connect(self._poll_hover)

        # 空白处拖动窗口。
        #
        # 正文是 QTextEdit：点在**实际字符上**只选字/复制，绝不参与拖窗判定；
        # 行末右侧、行间与下方留白，以及时间行、价格卡片、按钮栏空白处，
        # 按下即可直接拖窗口。按钮本身专用于长按连翻。
        self._lp_timer = QTimer(self)
        self._lp_timer.setSingleShot(True)
        self._lp_timer.setInterval(LONG_PRESS_MS)
        self._lp_timer.timeout.connect(self._begin_long_press)
        self._lp_press_global = None   # 按下时的全局鼠标坐标
        self._lp_press_win = None      # 按下时的窗口位置
        self._lp_dragging = False      # 是否已进入「长按拖窗」状态
        self._lp_source = None         # 按下事件最初落在哪个子控件上
        self._lp_started_at = 0.0      # 本次按下时刻（单调时钟）
        self._lp_cancelled = False     # 本次按下已判为「选文字」，松开前不再重判
        self._lp_native = False        # 当前候选/拖动是否由 Win32 轮询接管
        self._app_filter_installed = False  # 应用级事件过滤器是否已装
        self._native_drag_available = sys.platform == "win32"
        self._drag_poll = QTimer(self)
        self._drag_poll.setInterval(DRAG_POLL_MS)
        self._drag_poll.timeout.connect(self._poll_native_drag)

        self.setup_ui()
        self._sync_focus_button()
        self._relayout()
        self._install_app_filter()
        self.apply_opacity()
        self.focus_shortcut = QShortcut(QKeySequence("Ctrl+Shift+F"), self)
        self.focus_shortcut.activated.connect(self._toggle_focus_only)

    # ── 构建 ────────────────────────────────────────────────────── #
    def setup_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(1, 1, 1, 1)
        outer.setSpacing(0)

        self.root = QWidget()
        self.root.setObjectName("MiniWindowRoot")
        outer.addWidget(self.root)

        main_layout = QVBoxLayout(self.root)
        main_layout.setContentsMargins(6, 5, 6, 5)
        main_layout.setSpacing(2)

        self.stacked = QStackedWidget()

        # ── 第 0 页：快讯 ──
        self.news_page = QWidget()
        news_layout = QVBoxLayout(self.news_page)
        news_layout.setContentsMargins(0, 0, 0, 0)
        news_layout.setSpacing(0)

        self.card_container = QWidget()
        self.card_container.setStyleSheet("background-color: transparent;")
        self.card_layout = QVBoxLayout(self.card_container)
        self.card_layout.setContentsMargins(0, 0, 0, 0)
        self.card_layout.setSpacing(0)
        news_layout.addWidget(self.card_container, 1)
        self.stacked.addWidget(self.news_page)

        # ── 第 1 页：实盘卡片 ──
        self.price_page = QWidget()
        price_layout = QVBoxLayout(self.price_page)
        price_layout.setContentsMargins(0, 0, 0, 0)
        price_layout.setSpacing(0)

        self.price_frame = QFrame()
        # 注意：之前这里用 NewsCard，自带 1px 边框 + 6px 内边距，白吃掉一圈
        # 高度导致价格卡片底部折线图被裁。改成无边框透明的专用容器。
        self.price_frame.setObjectName("PriceFrame")
        frame_layout = QVBoxLayout(self.price_frame)
        frame_layout.setContentsMargins(0, 0, 0, 0)
        frame_layout.setSpacing(0)

        self.price_scroll = HorizontalWheelScrollArea()
        self.price_scroll.setObjectName("ScrollArea")
        self.price_scroll.setWidgetResizable(True)
        # 横向滚动条常显：让用户一眼看到「右边还有卡片，可以滚」
        self.price_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        self.price_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.price_scroll.setFrameStyle(QFrame.Shape.NoFrame)

        self.cards_container = QWidget()
        self.cards_container.setObjectName("PriceViewport")
        self.cards_layout = QHBoxLayout(self.cards_container)
        self.cards_layout.setContentsMargins(2, 1, 2, 1)
        self.cards_layout.setSpacing(6)

        for code in self.price_card_order:
            inst = INST_BY_CODE.get(code)
            if inst is None:
                continue
            card = PriceCard(inst, self.price_node_count)
            card.detail_requested.connect(self._open_price_detail)
            self.price_cards[code] = card
            self.cards_layout.addWidget(card)
        self.cards_layout.addStretch(1)

        self.price_scroll.setWidget(self.cards_container)
        frame_layout.addWidget(self.price_scroll)
        price_layout.addWidget(self.price_frame)
        self.stacked.addWidget(self.price_page)

        main_layout.addWidget(self.stacked, 1)

        # ── 顶部一行右侧：放大（返回正常模式）/ 关闭图标 ──
        # 用 root 上的悬浮子控件实现，不随卡片翻页重建，也不改变窗口高度。
        self.top_bar = QWidget(self.root)
        self.top_bar.setObjectName("MiniTopBar")
        top_layout = QHBoxLayout(self.top_bar)
        top_layout.setContentsMargins(0, 0, 0, 0)
        top_layout.setSpacing(1)
        self.btn_expand = IconButton("expand", "放大并回到正常模式",
                                     size=TOP_ICON_SIZE, icon_size=13)
        self.btn_expand.setProperty("label", "放大")
        self.btn_expand.clicked.connect(self.return_to_normal_mode.emit)
        top_layout.addWidget(self.btn_expand)
        self.btn_close = IconButton("close", "关闭悬浮窗（点击托盘图标可重新唤出）",
                                    size=TOP_ICON_SIZE, icon_size=13)
        self.btn_close.setProperty("label", "关闭")
        self.btn_close.clicked.connect(self.close_mini)
        top_layout.addWidget(self.btn_close)

        # ── 底部按钮栏（悬停才浮出，但**始终占位**）──
        self.btn_bar = QWidget()
        self.btn_bar.setObjectName("MiniBar")
        # 恒定占位：悬停/移开都不改变窗口高度，右下角锚点因此不会抖。
        self.btn_bar.setFixedHeight(BAR_H)
        btn_layout = QHBoxLayout(self.btn_bar)
        btn_layout.setContentsMargins(0, 0, 0, 0)
        btn_layout.setSpacing(3)

        self.lbl_position = QLabel("")
        self.lbl_position.setObjectName("NewsTime")
        self.lbl_position.setToolTip("当前第几条 / 共多少条")
        btn_layout.addWidget(self.lbl_position)

        btn_layout.addStretch(1)

        self.btn_up = IconButton(
            "up", "上一条（更早）· 到最旧后再点可加载更早（需确认）",
            size=MINI_ICON_SIZE)
        self.btn_up.setProperty("label", "▲")
        self.btn_up.pressed.connect(lambda: self._start_auto("older"))
        self.btn_up.released.connect(self._stop_auto)
        btn_layout.addWidget(self.btn_up)

        self.btn_down = IconButton("down", "下一条（更新）· 键盘 ↓ / 长按连翻",
                                   size=MINI_ICON_SIZE)
        self.btn_down.setProperty("label", "▼")
        self.btn_down.pressed.connect(lambda: self._start_auto("newer"))
        self.btn_down.released.connect(self._stop_auto)
        btn_layout.addWidget(self.btn_down)

        self.btn_latest = TextButton("最新", "一键回到最新一条")
        self.btn_latest.setProperty("label", "最新")
        self.btn_latest.clicked.connect(self.show_latest)
        btn_layout.addWidget(self.btn_latest)

        self.btn_focus = TextButton("仅焦点", "只显示焦点快讯 (Ctrl+Shift+F)",
                                    checkable=True)
        self.btn_focus.setObjectName("FocusToggleButton")
        self.btn_focus.setProperty("label", "仅焦点")
        self.btn_focus.clicked.connect(self._toggle_focus_only)
        btn_layout.addWidget(self.btn_focus)

        self.btn_fetch = TextButton("刷新", "立即抓取一次新闻")
        self.btn_fetch.setProperty("label", "刷新")
        self.btn_fetch.clicked.connect(self._request_fetch_now)
        btn_layout.addWidget(self.btn_fetch)

        self.btn_clear = TextButton("清空", "清空已抓取的新闻")
        self.btn_clear.setProperty("label", "清空")
        self.btn_clear.clicked.connect(self._request_clear_news)
        btn_layout.addWidget(self.btn_clear)

        self.btn_watch = TextButton("实盘", "切换到实时盯盘视图", checkable=True)
        self.btn_watch.setProperty("label", "实盘")
        self.btn_watch.clicked.connect(self.toggle_view)
        btn_layout.addWidget(self.btn_watch)

        main_layout.addWidget(self.btn_bar)
        self._update_nav_buttons()
        self._sync_bar_contents()
        self._position_top_bar()

    # ── 尺寸与可见性 ────────────────────────────────────────────── #
    def _bar_visible(self) -> bool:
        """按钮栏里的控件此刻是否显示——只有鼠标悬停时才浮出。

        注意：**只控制内容显隐，不控制占位**。``btn_bar`` 始终占 ``BAR_H``
        的高度，所以悬停/移开都不会改变窗口尺寸。
        """
        return self._hovered

    def _sync_bar_contents(self) -> None:
        """按「悬停 + 当前视图」刷新按钮栏里每个控件的显隐。"""
        show = self._bar_visible()
        in_news = self.current_view == 0
        # 位置指示器与翻页按钮只对快讯有意义，实盘视图下不显示
        self.lbl_position.setVisible(show and in_news)
        self.btn_up.setVisible(show and in_news)
        self.btn_down.setVisible(show and in_news)
        self.btn_latest.setVisible(show and in_news)
        self.btn_focus.setVisible(show and in_news)
        self.btn_fetch.setVisible(show)
        self.btn_clear.setVisible(show)
        self.btn_watch.setVisible(show)
        self.top_bar.setVisible(show)

    def _position_top_bar(self) -> None:
        """把「放大 / 关闭」固定在内容区右上角，与时间行同高。"""
        bar = getattr(self, "top_bar", None)
        if bar is None or self.root is None:
            return
        w = bar.sizeHint().width()
        h = bar.sizeHint().height()
        bar.setGeometry(max(0, self.root.width() - 6 - w), 4, w, h)
        bar.raise_()

    def _content_height(self) -> int:
        """当前视图的固定高度。

        **不随内容变化**：高度跳来跳去会把右下角锚点带着抖，翻页时很难受。
        正文放不下时由 ``MiniTicker`` 在最后一行收尾省略。
        """
        return PRICE_CONTENT_H if self.current_view == 1 else NEWS_CONTENT_H

    def _relayout(self) -> None:
        """按「当前视图」重算窗口尺寸并刷新按钮栏内容。

        高度 = 内容区 + 按钮栏占位，**与是否悬停无关**——窗口外形永远不变。
        锚定**右下角**不变：迷你窗本来就贴在屏幕右下角。
        """
        if self.current_card is not None:
            self.current_card.refresh(MINI_WIDTH - 14)
        height = self._content_height() + BAR_H
        corner = self.geometry().bottomRight()
        self.setFixedSize(MINI_WIDTH, height)
        # 窗口还没 show() 出来时 Qt 不会自动跑布局（子控件会停在默认 640×480），
        # 这里主动激活，保证任何时刻正文视口、价格视口的尺寸都是真实值。
        if self.layout() is not None:
            self.layout().activate()
        self.root.layout().activate()
        if not corner.isNull():
            self.move(corner.x() - MINI_WIDTH + 1, corner.y() - height + 1)
        self._position_top_bar()
        self._sync_bar_contents()

    def _idle_opacity(self) -> float:
        """鼠标不在窗口上时的透明度——**按用户设定走**。

        设成 0 也不会真的隐形：完全隐形等于把窗口变成"幽灵"，用户会以为程序
        崩了，也没法把鼠标移上去唤醒它。所以这里有个下限，只保证"很淡"，
        不允许"消失"。
        """
        return max(MIN_IDLE_OPACITY, min(1.0, max(0.0, float(self.default_opacity))))

    def _is_engaged(self) -> bool:
        """只按鼠标是否在窗口上判定，焦点不参与（鼠标离开即恢复透明）。"""
        return self._hovered

    def _sync_engaged_style(self, engaged: bool) -> None:
        """把「是否全实」同步到面板底板。

        这是「悬停变全实」真正生效的地方：窗口透明度拉到 1.0 只是必要条件，
        底板自身带 alpha（``rgba(18,20,24,0.78)``）时，桌面仍然会从面板里
        透出 22%——实测面板像素是 (75,77,81) 而不是纯底色 (18,20,24)。所以
        全实时必须把底板换成不带 alpha 的纯色，文字同步提亮。
        """
        flag = "true" if engaged else "false"
        if self.root.property("engaged") == flag:
            return
        self.root.setProperty("engaged", flag)
        style = self.root.style()
        style.unpolish(self.root)
        style.polish(self.root)
        self.root.update()

    def apply_opacity(self) -> None:
        """只按「鼠标是否在窗口上」重算透明度与底板。

        鼠标在窗口上 → 窗口透明度 1.0 **且** 底板换成纯色；鼠标不在（哪怕仍有
        键盘焦点）→ 回到 ``_idle_opacity()`` + 半透明底板。设置对话框改完透明度
        后也必须调用一次。
        """
        engaged = self._is_engaged()
        self.setWindowOpacity(1.0 if engaged else self._idle_opacity())
        self._sync_engaged_style(engaged)

    def _poll_hover(self) -> None:
        """用真实光标位置校正悬停状态（事件丢了也能自愈）。"""
        if not self.isVisible():
            return
        inside = self.frameGeometry().contains(QCursor.pos())
        if inside == self._hovered:
            return
        log.debug("悬停兜底校正: %s -> %s", self._hovered, inside)
        self._hovered = inside
        self._sync_bar_contents()
        self.apply_opacity()

    # ── 透明度与悬停 ────────────────────────────────────────────── #
    def enterEvent(self, event):
        self._hovered = True
        self._sync_bar_contents()
        self.apply_opacity()
        # 刻意不 setFocus()：鼠标只是路过，不该把键盘焦点从正在用的窗口抢走。
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        self._sync_bar_contents()
        self.apply_opacity()
        super().leaveEvent(event)

    def focusInEvent(self, event):
        # 只重算透明度：鼠标不在窗口上时，即便拿到键盘焦点也保持透明。
        self.apply_opacity()
        super().focusInEvent(event)

    def focusOutEvent(self, event):
        self.apply_opacity()
        super().focusOutEvent(event)

    def changeEvent(self, event):
        # 窗口被激活/失活不一定伴随 focusIn/Out（比如点任务栏、Alt+Tab 切走），
        # ActivationChange 才是可靠的信号。
        if event.type() == QEvent.Type.ActivationChange:
            self.apply_opacity()
        super().changeEvent(event)

    # ── 拖动 ────────────────────────────────────────────────────── #
    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.old_pos = event.globalPosition().toPoint()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.old_pos is not None and event.buttons() & Qt.MouseButton.LeftButton:
            delta = event.globalPosition().toPoint() - self.old_pos
            self.move(self.pos() + delta)
            self.old_pos = event.globalPosition().toPoint()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self.old_pos = None
        super().mouseReleaseEvent(event)

    # ── 空白处拖窗（文字上只选字，按钮只连翻）──────────────────── #
    # 关键教训：QTextEdit 是 QAbstractScrollArea，真实鼠标事件投递给它的
    # ``viewport()``（objectName = qt_scrollarea_viewport），而不是 QTextEdit
    # 本体。以前把过滤器装在 body_edit 上，单元测试直接调 eventFilter 能过，
    # 但真实鼠标一个事件都收不到。这里改为应用级过滤器，窗口内**所有**子控件
    # 的鼠标事件都能捕获，且动态切换快讯卡片后无需重装。
    def _install_app_filter(self) -> None:
        app = QApplication.instance()
        if app is not None and not self._app_filter_installed:
            app.installEventFilter(self)
            self._app_filter_installed = True

    def _remove_app_filter(self) -> None:
        app = QApplication.instance()
        if app is not None and self._app_filter_installed:
            app.removeEventFilter(self)
            self._app_filter_installed = False

    def _is_drag_source(self, obj) -> bool:
        """obj 是否属于本迷你窗（且不是独立弹窗或滚动条）。"""
        if obj is None:
            return False
        # Qt 6 在无边框 Tool 窗上，部分原生鼠标事件的 receiver 是 QWindow。
        if hasattr(obj, "isWindowType") and obj.isWindowType():
            return obj is self.windowHandle()
        if not isinstance(obj, QWidget):
            return False
        w = obj
        while w is not None and w is not self:
            if w.isWindow() or isinstance(w, (QScrollBar, QMenu)):
                return False
            w = w.parentWidget()
        return w is self

    def _text_edit_of(self, obj) -> QTextEdit | None:
        """返回 obj 所属的 QTextEdit（含其 viewport），否则 None。"""
        if not isinstance(obj, QWidget):
            return None
        w = obj
        while w is not None and w is not self:
            if isinstance(w, QTextEdit):
                return w
            w = w.parentWidget()
        return None

    def _is_text_select_source(self, obj) -> bool:
        """obj 是否属于可选文字的 QTextEdit（含其 viewport）。"""
        return self._text_edit_of(obj) is not None

    def _over_price_detail(self, gp: QPoint) -> bool:
        """全局光标是否落在可见的详细图表浮层上（此时绝不能拖动迷你窗）。"""
        for dialog in list(self._price_dialogs.values()):
            if dialog.isVisible() and dialog.frameGeometry().contains(gp):
                return True
        src = QApplication.widgetAt(gp)
        if isinstance(src, QWidget):
            w = src
            while w is not None:
                if isinstance(w, PriceDetailDialog):
                    return True
                w = w.parentWidget()
        return False

    def _over_price_scrollbar(self, gp: QPoint) -> bool:
        """光标是否落在实盘横向滚动条及其上下容差带内。

        滚动条本身只有 8px 高，手滑偏出 2~3px 就会落到滚动区背景上；
        把上下各 4px 纳入保护区，按这里一律只做滚动，绝不拖窗。
        """
        ps = getattr(self, "price_scroll", None)
        pf = getattr(self, "price_frame", None)
        if ps is None or pf is None or not pf.isVisible():
            return False
        bar = ps.horizontalScrollBar()
        if bar is None or not bar.isVisible():
            return False
        tl = bar.mapToGlobal(QPoint(0, 0))
        return (tl.x() - 2 <= gp.x() <= tl.x() + bar.width() + 2
                and tl.y() - 4 <= gp.y() <= tl.y() + bar.height() + 4)

    def _is_spark_source(self, obj) -> bool:
        """obj 是否是迷你折线图（点击它要打开详细图表，不能当拖窗处理）。

        注意：Qt 6 在无边框 Tool 窗上可能把原生鼠标事件投给 QWindow，
        它没有 ``parentWidget()``，必须先做 QWidget 类型判断。
        """
        if not isinstance(obj, QWidget):
            return False
        w = obj
        while w is not None and w is not self:
            if isinstance(w, SparklineWidget):
                return True
            w = w.parentWidget()
        return False

    def _is_on_text(self, obj, global_pos: QPoint) -> bool:
        """全局坐标是否落在正文**实际有字符**的区域上。

        逐行用 ``QTextLayout.position() + QTextLine.rect()`` 定位文字占位，
        以 ``naturalTextWidth()`` 为右边界（+4px 容差）。行末右侧空白、行间
        间距、正文下方留白都返回 False，这些位置允许拖动窗口。
        """
        edit = self._text_edit_of(obj)
        if edit is None:
            return False
        vp = edit.viewport()
        lp = vp.mapFromGlobal(global_pos)
        doc_pos = lp + QPoint(edit.horizontalScrollBar().value(),
                              edit.verticalScrollBar().value())
        doc = edit.document()
        block = doc.begin()
        while block.isValid():
            layout = block.layout()
            if layout is not None:
                bp = layout.position()
                for i in range(layout.lineCount()):
                    line = layout.lineAt(i)
                    top = bp.y() + line.y()
                    if top <= doc_pos.y() <= top + line.height():
                        left = bp.x() + line.x()
                        right = left + line.naturalTextWidth() + 4
                        return left <= doc_pos.x() <= right
            block = block.next()
        return False

    @staticmethod
    def _nearest_button(obj) -> QAbstractButton | None:
        w = obj
        while w is not None:
            if isinstance(w, QAbstractButton):
                return w
            w = getattr(w, "parentWidget", lambda: None)()
        return None

    def _begin_long_press(self) -> None:
        """长按到时：进入拖窗状态（清选区、取消按钮连翻）。

        刻意**不调用** ``grabMouse()`` / ``setOverrideCursor()``：拖动由 Win32
        原生轮询直接读全局光标完成，不需要 Qt 鼠标捕获；而 ``grabMouse()`` 加上
        吞掉松开事件，会让 QTextEdit 一直卡在「鼠标按下」状态，拖完一次就再也
        选不了文字。
        """
        if self._lp_press_global is None:
            return
        self._lp_dragging = True
        # 若起点在按钮上，取消原本的「长按连翻」并复位按下态
        self._stop_auto()
        btn = self._nearest_button(self._lp_source)
        if btn is not None:
            btn.setDown(False)
        if self.current_card is not None:
            cur = self.current_card.body_edit.textCursor()
            cur.clearSelection()
            self.current_card.body_edit.setTextCursor(cur)
        log.debug("长按拖窗开始: 窗口 %s 光标 %s 起点 %s",
                  self.pos(), self._lp_press_global, type(self._lp_source).__name__)

    def _end_long_press(self) -> None:
        self._lp_timer.stop()
        self._lp_press_global = None
        self._lp_press_win = None
        self._lp_dragging = False
        self._lp_source = None
        self._lp_started_at = 0.0
        self._lp_cancelled = False
        self._lp_native = False

    def _lp_begin_candidate(self, gp: QPoint, source, native: bool = False) -> None:
        """记录一次新的左键按下候选（Qt 事件与 Win32 轮询共用）。"""
        self._lp_press_global = gp
        self._lp_press_win = self.pos()
        self._lp_source = source
        self._lp_started_at = time.monotonic()
        self._lp_dragging = False
        self._lp_cancelled = False
        self._lp_native = native
        self._lp_timer.stop()

    def _poll_native_drag(self) -> None:
        """Win32 原生鼠标兜底：直接读系统按键状态与光标位置，不依赖 Qt 事件投递。

        真实鼠标在无边框 Tool 窗上，Qt 有时把事件交给 QWindow 或干脆吞掉
        enter/leave，导致应用级事件过滤器漏掉按下与移动。这里用 16ms 轮询
        ``GetAsyncKeyState(VK_LBUTTON)`` + ``QCursor.pos()`` 直接判定拖动：
        - 正文（QTextEdit）上按下 → 只选字，不建立拖动候选；
        - 非正文区域按下并划走超过阈值 → 立即拖动窗口；
        - 非正文区域按住超过 300ms → 也进入拖窗；
        - 松开左键 → 结束拖窗。
        """
        if not self.isVisible() or not self._native_drag_available:
            return
        try:
            left_down = bool(ctypes.windll.user32.GetAsyncKeyState(0x01) & 0x8000)
        except Exception:
            return
        gp = QCursor.pos()
        if self._over_price_detail(gp):
            # 详情浮层盖在迷你窗上方：只让图表自己平移/缩放，迷你窗绝不能跟着动
            if left_down:
                if self._lp_dragging or self._lp_press_global is not None:
                    self._end_long_press()
                self._lp_cancelled = True
            return
        if not left_down:
            # 只复位由轮询接管的候选；若候选来自 Qt 事件（如触控板/合成输入），
            # 交给 Qt 的 MouseButtonRelease 去清，避免两条路径互相打架。
            if self._lp_native:
                self._end_long_press()
            else:
                self._lp_cancelled = False
            return
        if self._lp_dragging:
            if self._lp_press_win is not None and self._lp_press_global is not None:
                self.move(self._lp_press_win + (gp - self._lp_press_global))
            return
        if self._lp_press_global is None:
            if not self._lp_cancelled and self.frameGeometry().contains(gp):
                if self._over_price_scrollbar(gp):
                    # 起点在横向滚动条（含上下容差带）→ 本次按下作废到松开为止，
                    # 防止拖窄滚动条时手滑偏出几像素就被当成新起点拖窗。
                    self._lp_cancelled = True
                    return
                src = QApplication.widgetAt(gp)
                if not self._is_drag_source(src):
                    # 光标下的控件是滚动条、详情浮层或其他顶层窗：
                    # 同样作废本次按下，直到松开左键才允许重新判定拖窗。
                    self._lp_cancelled = True
                    return
                if (self._nearest_button(src) is not None
                        or self._is_spark_source(src)
                        or (self._is_text_select_source(src)
                            and self._is_on_text(src, gp))):
                    # 点在文字上 → 只选字/复制；点在正文空白 → 可拖窗口；
                    # 按钮区专用于长按连翻，不进入拖窗判定。
                    self._lp_cancelled = True
                    return
                self._lp_begin_candidate(gp, src, native=True)
            return
        # 物理左键确实按着：由轮询接管（真实鼠标下 Qt 事件可能投递不全），
        # 停掉 _lp_timer，统一按全局光标位置判定长按与拖动。
        self._lp_native = True
        self._lp_timer.stop()
        if self._over_price_scrollbar(self._lp_press_global):
            # 按下起点其实在滚动条保护区（例如 Qt 先把候选建在了相邻空白上）
            self._end_long_press()
            self._lp_cancelled = True
            return
        delta = gp - self._lp_press_global
        if delta.manhattanLength() > LONG_PRESS_MOVE_SLOP:
            if self._is_on_text(self._lp_source, self._lp_press_global):
                # 本次按下已判为选文字，松开前不再重新判长按
                self._end_long_press()
                self._lp_cancelled = True
            else:
                self._begin_long_press()
                self.move(self._lp_press_win + delta)
        elif (time.monotonic() - self._lp_started_at) * 1000 >= LONG_PRESS_MS:
            self._begin_long_press()
            self.move(self._lp_press_win + delta)

    def eventFilter(self, obj, event):
        # 空态提示本身可直接点击返回正常模式（不必非得等右键菜单）
        if (obj is self.empty_label
                and event.type() == QEvent.Type.MouseButtonPress
                and event.button() == Qt.MouseButton.LeftButton):
            QTimer.singleShot(0, self.return_to_normal_mode.emit)
            return True
        # 正文框拿到焦点时的 Ctrl+A / Ctrl+C 也走我们自己的逻辑：
        # 有选区复制选区，**没选区直接复制全文**（QTextEdit 默认没选区就什么都不复制）。
        if obj is not None and self.current_card is not None \
                and obj is self.current_card.body_edit \
                and event.type() == QEvent.Type.KeyPress:
            if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
                if event.key() == Qt.Key.Key_C:
                    self._copy_body()
                    event.accept()
                    return True
                if event.key() == Qt.Key.Key_A:
                    self._select_all_body()
                    event.accept()
                    return True

        if not self._is_drag_source(obj):
            return super().eventFilter(obj, event)
        et = event.type()
        if et == QEvent.Type.MouseButtonPress:
            if event.button() == Qt.MouseButton.LeftButton:
                if self._over_price_scrollbar(event.globalPosition().toPoint()):
                    self._end_long_press()
                    self._lp_cancelled = True
                    return False
                if (self._nearest_button(obj) is not None
                        or self._is_spark_source(obj)
                        or (self._is_text_select_source(obj)
                            and self._is_on_text(obj, event.globalPosition().toPoint()))):
                    # 点在文字上只选字、按钮只连翻，都不启动拖窗判定；
                    # 正文空白区域仍按下即拖。
                    self._end_long_press()
                    return False
                # 轮询已接管则不覆盖（避免把 _lp_native 打回 False）
                if self._lp_press_global is None:
                    self._lp_begin_candidate(event.globalPosition().toPoint(), obj)
                    self._lp_timer.start()
            # 返回 False：不吞事件，让 QTextEdit / 按钮正常处理
            return False

        if et == QEvent.Type.MouseMove:
            gp = event.globalPosition().toPoint()
            if self._lp_dragging and self._lp_press_win is not None \
                    and self._lp_press_global is not None:
                self.move(self._lp_press_win + (gp - self._lp_press_global))
                return True   # 吞掉，避免 QTextEdit 同时拉大选区
            if self._lp_timer.isActive() and self._lp_press_global is not None:
                delta = gp - self._lp_press_global
                if delta.manhattanLength() > LONG_PRESS_MOVE_SLOP:
                    if self._is_on_text(self._lp_source, self._lp_press_global):
                        # 起点在文字上 → 用户要的是选文字
                        self._end_long_press()
                        self._lp_cancelled = True
                    else:
                        # 起点在正文空白/时间行/价格卡片/按钮栏空白处 → 按下即拖
                        self._begin_long_press()
                        self.move(self._lp_press_win + (gp - self._lp_press_global))
                        return True
            return False

        if et == QEvent.Type.MouseButtonRelease:
            # **绝不吞掉松开事件**：QTextEdit 依赖 mouseReleaseEvent 结束内部
            # mousePressed 状态，吞掉后它会一直以为左键还按着，之后再也无法选字。
            self._end_long_press()
            # 真实松开才停按钮连翻；翻页内部 _clear_card_area() 调 _end_long_press()
            # 只清拖窗状态，不能掐断正在进行的连翻。
            self._stop_auto()
            return False

        if et in (QEvent.Type.WindowDeactivate, QEvent.Type.Hide):
            self._end_long_press()
            return False
        return super().eventFilter(obj, event)

    # ── 右键菜单 ────────────────────────────────────────────────── #
    def contextMenuEvent(self, event):
        self._news_context_menu(event.globalPos())
        event.accept()

    def _body_context_menu(self, global_pos) -> None:
        """正文区的右键菜单：优先给复制/全选，兼顾其他常用操作。"""
        self._news_context_menu(global_pos, with_copy=True)

    def _select_all_body(self) -> None:
        if self.current_card is not None:
            self.current_card.select_all_body()

    def _copy_body(self) -> None:
        if self.current_card is not None:
            self.current_card.copy_body()

    def _news_context_menu(self, global_pos, card=None, with_copy=False) -> None:
        menu = self._build_news_menu(with_copy=with_copy)
        menu.exec(global_pos)

    def _build_news_menu(self, with_copy=False) -> QMenu:
        """构建右键菜单（与弹出动作分离，方便测试直接检查菜单项）。"""
        menu = QMenu(self)

        if with_copy and self.current_card is not None:
            action_sel_all = menu.addAction("全选正文（Ctrl+A）")
            action_sel_all.triggered.connect(self._select_all_body)
            action_copy = menu.addAction("全选并复制正文（Ctrl+C）")
            action_copy.triggered.connect(self._copy_body)
            menu.addSeparator()

        action_fetch = menu.addAction("立即抓取一次")
        action_fetch.triggered.connect(self._request_fetch_now)

        action_older = menu.addAction("加载更早快讯")
        at_last = bool(self.news_history) and self.current_index >= len(self.news_history) - 1
        action_older.setEnabled(at_last and self._has_more_older
                                and not self._loading_older and self.current_view == 0)
        action_older.setToolTip("到最后一条时可点，确认后加载")
        action_older.triggered.connect(self._request_load_older)

        count = len(self.news_history)
        action_clear = menu.addAction(f"清空新闻 ({count})" if count else "清空新闻")
        action_clear.setEnabled(count > 0)
        action_clear.triggered.connect(self._request_clear_news)

        menu.addSeparator()
        action_focus = menu.addAction(
            "显示全部快讯" if self.focus_only else "仅显示焦点快讯"
        )
        action_focus.triggered.connect(self._toggle_focus_only)

        action_watch = menu.addAction("切换实盘视图" if self.current_view == 0 else "切换快讯视图")
        action_watch.triggered.connect(self.toggle_view)

        action_return = menu.addAction("正常模式")
        # 右键菜单是模态弹窗：等它关闭后再隐藏作为菜单父窗的迷你窗、显示主窗，
        # 否则 Windows 上同步 hide 父窗容易让本次动作被菜单事件循环吞掉。
        action_return.triggered.connect(
            lambda: QTimer.singleShot(0, self.return_to_normal_mode.emit))

        menu.addSeparator()
        action_close = menu.addAction("隐藏悬浮窗")
        action_close.triggered.connect(self.hide)

        return menu

    def _request_fetch_now(self) -> None:
        self.fetch_now_requested.emit()

    def _request_clear_news(self) -> None:
        self.clear_news_requested.emit()

    def close_mini(self) -> None:
        """关闭（隐藏）迷你悬浮窗；主窗口或托盘不受影响。"""
        self._stop_auto()
        for dialog in list(self._price_dialogs.values()):
            dialog.close()
        self.hide()

    def closeEvent(self, event) -> None:
        for dialog in list(self._price_dialogs.values()):
            dialog.close()
        super().closeEvent(event)

    def _request_load_older(self) -> None:
        """在已到最后一条时弹出确认框；用户确认后才加载更早快讯。"""
        total = len(self.news_history)
        if (self.current_view != 0 or total <= 0
                or self.current_index < total - 1
                or self._loading_older or not self._has_more_older):
            return
        # 先停掉长按连翻定时器并复位按钮按下态，避免模态确认框弹出期间继续触发
        self._stop_auto()
        self.btn_up.setDown(False)
        reply = QMessageBox.question(
            self,
            "加载更早快讯",
            "已经到最后一条了，是否加载更早的快讯？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            self.load_older_news()

    # ── 手动加载更早（分页）────────────────────────────────────── #
    def load_older_news(self) -> bool:
        """后台拉取下一页更早快讯（每页 50 条），仅在用户明确点击时调用。

        Returns:
            请求已下发返回 True；正在加载、已到最早分页或无本地历史返回 False。
        """
        if self._loading_older or not self._has_more_older:
            return False
        self._stop_auto()
        self._loading_older = True
        gen = self._older_gen
        page = self.older_page
        self._update_nav_buttons()

        thread = OlderNewsLoaderThread(page=page, page_size=DEFAULT_PAGE_SIZE)
        self._older_thread = thread
        thread.loaded.connect(
            lambda p, items, info: self._on_older_loaded(p, items, info, gen)
        )
        thread.failed.connect(
            lambda p, reason: self._on_older_failed(p, reason, gen)
        )
        thread.finished.connect(self._on_older_thread_finished)
        thread.start()
        return True

    def _on_older_thread_finished(self) -> None:
        thread = self._older_thread
        self._older_thread = None
        if thread is not None:
            thread.deleteLater()

    def _on_older_loaded(self, page: int, items: list, page_info: dict,
                         gen: int | None = None) -> None:
        self._loading_older = False
        if gen is not None and gen != self._older_gen:
            self._update_nav_buttons()
            return  # 加载期间已清空新闻，丢弃迟到结果

        total_page = 0
        try:
            total_page = int((page_info or {}).get("totalPage", 0) or 0)
        except (TypeError, ValueError):
            total_page = 0
        if (total_page > 0 and page >= total_page) or not items:
            self._has_more_older = False
        self.older_page = max(self.older_page, page + 1)

        existing_ids = {n.get("id") for n in self.all_news_history}
        fresh_older: list[dict] = []
        for raw in items or []:
            try:
                news = normalize_news(raw)
            except Exception:
                continue
            if not news or news.get("id") in existing_ids:
                continue
            existing_ids.add(news.get("id"))
            fresh_older.append(news)

        anchor_id = (self.news_history[self.current_index].get("id")
                     if 0 <= self.current_index < len(self.news_history) else None)
        if fresh_older:
            self.all_news_history.extend(fresh_older)
            self.all_news_history.sort(key=lambda n: n.get("time", ""), reverse=True)
            if len(self.all_news_history) > self.max_cards:
                self.all_news_history = self.all_news_history[:self.max_cards]
            self._rebuild_history()

        # 跳到本次新加载出的第一条更早点讯；本页全被焦点过滤或全重复则保持原位
        fresh_ids = {n.get("id") for n in fresh_older}
        if fresh_ids and self.news_history:
            anchor_pos = -1
            if anchor_id is not None:
                anchor_pos = next(
                    (i for i, n in enumerate(self.news_history)
                     if n.get("id") == anchor_id), -1
                )
            start = anchor_pos + 1 if anchor_pos >= 0 else 0
            target = next(
                (i for i in range(start, len(self.news_history))
                 if self.news_history[i].get("id") in fresh_ids), None
            )
            if target is not None:
                self.current_index = target
                self._display_at_index()
            elif anchor_pos >= 0:
                self.current_index = anchor_pos
                self._display_at_index()
            else:
                self._update_nav_buttons()
        else:
            self._update_nav_buttons()

        if fresh_older:
            self.older_news_loaded.emit(fresh_older)

    def _on_older_failed(self, page: int, reason: str,
                         gen: int | None = None) -> None:
        self._loading_older = False
        self._update_nav_buttons()
        if gen is not None and gen != self._older_gen:
            return
        log.warning("迷你窗加载更早快讯失败（第 %s 页）：%s", page, reason)
        QToolTip.showText(QCursor.pos(), f"加载更早失败：{reason}", self)

    def merge_history_items(self, items: list) -> None:
        """合并外部已有的更早历史（如主窗口已加载的分页），保持当前浏览锚点不跳。"""
        candidates = [n for n in (items or []) if isinstance(n, dict) and n.get("id")]
        if not candidates:
            return
        existing_ids = {n.get("id") for n in self.all_news_history}
        to_add: list[dict] = []
        for n in candidates:
            nid = n.get("id")
            if nid not in existing_ids:
                existing_ids.add(nid)
                to_add.append(n)
        if not to_add:
            return
        old_visible_ids = [n.get("id") for n in self.news_history]
        anchor_id = (self.news_history[self.current_index].get("id")
                     if 0 <= self.current_index < len(self.news_history) else None)
        self.all_news_history.extend(to_add)
        self.all_news_history.sort(key=lambda n: n.get("time", ""), reverse=True)
        if len(self.all_news_history) > self.max_cards:
            self.all_news_history = self.all_news_history[:self.max_cards]
        self._rebuild_history()
        if [n.get("id") for n in self.news_history] == old_visible_ids:
            self._update_nav_buttons()
            return
        if anchor_id is not None:
            for i, n in enumerate(self.news_history):
                if n.get("id") == anchor_id:
                    self.current_index = i
                    break
            else:
                self.current_index = 0
        else:
            self.current_index = 0
        self._display_at_index()

    # ── 焦点筛选 ────────────────────────────────────────────────── #
    def _sync_focus_button(self) -> None:
        """同步「仅焦点 / 全部」开关的文案与选中态。"""
        btn = getattr(self, "btn_focus", None)
        if btn is None:
            return
        btn.setChecked(self.focus_only)
        text = "焦点" if self.focus_only else "全部"
        btn.setText(text)
        btn.setProperty("label", text)
        btn.setToolTip(
            "只显示焦点快讯 (Ctrl+Shift+F)" if self.focus_only
            else "显示全部快讯 (Ctrl+Shift+F)"
        )

    def _rebuild_history(self) -> list[dict]:
        """按 ``focus_only`` 从 ``all_news_history`` 重建当前浏览视图（新→旧）。"""
        self.news_history = [
            n for n in self.all_news_history
            if (not self.focus_only) or bool(n.get("is_focus"))
        ]
        return self.news_history

    def set_focus_only(self, enabled: bool) -> None:
        """切换焦点筛选，尽量保留用户当前正在看的那一条。"""
        enabled = bool(enabled)
        if self.focus_only == enabled:
            self._sync_focus_button()
            return
        anchor_id = (self.news_history[self.current_index].get("id")
                     if 0 <= self.current_index < len(self.news_history) else None)
        self.focus_only = enabled
        self._sync_focus_button()
        self._rebuild_history()
        if anchor_id is not None:
            for i, item in enumerate(self.news_history):
                if item.get("id") == anchor_id:
                    self.current_index = i
                    break
            else:
                self.current_index = 0
        else:
            self.current_index = 0
        self._display_at_index()

    def _toggle_focus_only(self) -> None:
        new_value = not self.focus_only
        # 先发信号让主窗口同步全量数据，再本地切换（standalone 使用也生效）
        self.focus_only_changed.emit(new_value)
        self.set_focus_only(new_value)

    # ── 快讯数据 ────────────────────────────────────────────────── #
    def clear_news_history(self) -> None:
        self._stop_auto()
        self.all_news_history = []
        self.news_history = []
        self.current_index = 0
        self.older_page = 2
        self._has_more_older = True
        self._loading_older = False
        self._older_gen += 1
        self._clear_card_area()
        self._show_empty_placeholder()
        self._relayout()
        self._update_nav_buttons()

    def _clear_card_area(self) -> None:
        self._end_long_press()
        if self.current_card is not None:
            self.card_layout.removeWidget(self.current_card)
            self.current_card.setParent(None)
            self.current_card.deleteLater()
            self.current_card = None
        if self.empty_label is not None:
            self.card_layout.removeWidget(self.empty_label)
            self.empty_label.setParent(None)
            self.empty_label.deleteLater()
            self.empty_label = None

    def _show_empty_placeholder(self) -> None:
        if self.empty_label is not None:
            return
        self.empty_label = QLabel("暂无快讯 · 点击此处或右键返回正常模式")
        self.empty_label.setObjectName("EmptyHint")
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_label.setCursor(Qt.CursorShape.PointingHandCursor)
        self.card_layout.addWidget(self.empty_label)

    def update_news(self, news_data: dict) -> None:
        self.add_news_batch([news_data])

    def add_news_batch(self, news_list: list[dict]) -> None:
        """合并一批新快讯（按"旧→新"顺序给出），去重后插到最前面。

        全部条目都已存在时 **不重置** 当前浏览位置，这样切到迷你模式时不会
        丢掉用户正在看的那一条。
        """
        if not news_list:
            return
        news_list = [n for n in news_list if n is not None]
        if not news_list:
            return

        existing_ids = {n.get("id") for n in self.all_news_history}
        to_add = [n for n in news_list if n.get("id") not in existing_ids]
        if not to_add:
            return

        old_visible_ids = [n.get("id") for n in self.news_history]
        for news in to_add:
            self.all_news_history.insert(0, news)

        if len(self.all_news_history) > self.max_cards:
            self.all_news_history = self.all_news_history[:self.max_cards]

        self._rebuild_history()
        # 新来的全被焦点过滤掉了：保持用户当前浏览位置不变
        if [n.get("id") for n in self.news_history] == old_visible_ids:
            return

        self.current_index = 0
        self._display_at_index()

    def set_max_cards(self, max_cards: int) -> None:
        """更新历史保留上限（与主窗口 ``max_cards`` 一致）并按需裁剪。"""
        self.max_cards = max(1, int(max_cards))
        if len(self.all_news_history) <= self.max_cards:
            return
        anchor_id = (self.news_history[self.current_index].get("id")
                     if 0 <= self.current_index < len(self.news_history) else None)
        self.all_news_history = self.all_news_history[:self.max_cards]
        self._rebuild_history()
        idx = 0
        if anchor_id is not None:
            idx = next((i for i, n in enumerate(self.news_history)
                        if n.get("id") == anchor_id), 0)
        self.current_index = min(max(0, idx), max(0, len(self.news_history) - 1))
        if self.news_history:
            self._display_at_index()
        else:
            self._clear_card_area()
            self._show_empty_placeholder()
            self._relayout()
            self._update_nav_buttons()

    def set_news_history(self, news_list: list[dict]) -> None:
        """用一份"新→旧"顺序的列表初始化历史（按当前焦点筛选重建视图）。"""
        self.all_news_history = list(news_list)[:self.max_cards]
        self._rebuild_history()
        self.current_index = 0
        if self.news_history:
            self._display_at_index()
        else:
            self._clear_card_area()
            self._show_empty_placeholder()
            self._relayout()
            self._update_nav_buttons()

    # ── 导航 ────────────────────────────────────────────────────── #
    def show_older(self) -> None:
        if self.current_index < len(self.news_history) - 1:
            self.current_index += 1
            self._display_at_index()

    def show_newer(self) -> None:
        if self.current_index > 0:
            self.current_index -= 1
            self._display_at_index()

    def show_latest(self) -> None:
        if self.news_history:
            self.current_index = 0
            self._display_at_index()

    def _start_auto(self, action: str) -> None:
        if self._auto_action == action and (
            self._initial_delay.isActive() or self._auto_timer.isActive()
        ):
            return
        self._auto_action = action
        self._auto_step()           # 按下即翻一条（覆盖单击）
        if self._auto_action is None:
            # _auto_step 已到最旧并触发了确认加载，连翻已被停止，不再重启定时器
            return
        self._auto_timer.stop()
        self._initial_delay.start()

    def _stop_auto(self) -> None:
        self._initial_delay.stop()
        self._auto_timer.stop()
        self._auto_action = None

    def _begin_repeat(self) -> None:
        # 防止初始延迟期间方向被切走（例如先按 ↑ 再按 ↓）
        if self._auto_action is not None and not self._auto_timer.isActive():
            self._auto_timer.start()

    def _on_auto_repeat(self) -> None:
        self._auto_step()

    def _auto_step(self) -> None:
        if self._auto_action == "older":
            # 本地还有更早→本地翻；已到最旧→确认后加载更早（不在 show_older 内做，保持其纯本地语义）
            if self.current_index < len(self.news_history) - 1:
                self.show_older()
            else:
                self._request_load_older()
        elif self._auto_action == "newer":
            self.show_newer()

    def keyPressEvent(self, event):
        # 全选复制：不要求焦点一定在正文框里——鼠标悬停时直接 Ctrl+A 也行。
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            if (event.key() == Qt.Key.Key_F
                    and event.modifiers() & Qt.KeyboardModifier.ShiftModifier):
                self._toggle_focus_only()
                event.accept()
                return
            if event.key() == Qt.Key.Key_A and self.current_view == 0:
                self._select_all_body()
                event.accept()
                return
            if event.key() == Qt.Key.Key_C and self.current_view == 0:
                self._copy_body()
                event.accept()
                return
        if self.current_view == 0:
            if event.key() == Qt.Key.Key_Up:
                self._start_auto("older")
                event.accept()
                return
            if event.key() == Qt.Key.Key_Down:
                self._start_auto("newer")
                event.accept()
                return
            if event.key() == Qt.Key.Key_Home:
                self.show_latest()
                event.accept()
                return
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event):
        if self.current_view == 0 and event.key() in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            self._stop_auto()
            event.accept()
            return
        super().keyReleaseEvent(event)

    # ── 渲染 ────────────────────────────────────────────────────── #
    def _display_at_index(self) -> None:
        if not (0 <= self.current_index < len(self.news_history)):
            self._clear_card_area()
            self._show_empty_placeholder()
            self._relayout()
            self._update_nav_buttons()
            return

        news_data = self.news_history[self.current_index]
        self._clear_card_area()

        self.current_card = MiniTicker(news_data)
        self.current_card.body_menu_requested.connect(self._body_context_menu)
        self.card_layout.addWidget(self.current_card)
        # 每条快讯行数不同，窗口高度必须跟着重算，否则长正文会被裁掉。
        self._relayout()
        self._play_fade(self.current_card)
        self._update_nav_buttons()

    def _play_fade(self, widget: QWidget) -> None:
        """翻页时让新卡片轻微淡入，给切换一个视觉锚点。"""
        try:
            effect = QGraphicsOpacityEffect(widget)
            widget.setGraphicsEffect(effect)
            anim = QPropertyAnimation(effect, b"opacity", self)
            anim.setDuration(140)
            anim.setStartValue(0.35)
            anim.setEndValue(1.0)
            anim.setEasingCurve(QEasingCurve.Type.OutCubic)
            anim.finished.connect(lambda: widget.setGraphicsEffect(None))
            self._fade = anim
            anim.start()
        except Exception:  # 动画失败不应影响正常显示
            log.debug("卡片淡入动画不可用", exc_info=True)
            widget.setGraphicsEffect(None)

    def _update_nav_buttons(self) -> None:
        total = len(self.news_history)
        has_local_older = self.current_index < total - 1
        has_newer = self.current_index > 0
        at_last = total > 0 and not has_local_older
        # ▲ 本地有更早时正常翻页；到最旧且上游还有分页时保持可点，再点弹确认加载。
        can_load_more = (at_last and self._has_more_older
                         and not self._loading_older and self.current_view == 0)
        self.btn_up.setEnabled(has_local_older or can_load_more)
        self.btn_up.setToolTip(
            "已到最后一条，点击加载更早快讯（需确认）" if can_load_more
            else "上一条（更早）· 键盘 ↑ / 长按连翻"
        )
        self.btn_down.setEnabled(has_newer)
        self.btn_latest.setEnabled(has_newer)
        self.btn_clear.setEnabled(total > 0 and not self._loading_older)

        if self._loading_older:
            self.lbl_position.setText("加载中")
            return

        if total:
            # 按时间正序编号：最早=1，越新数字越大，最新显示 N/N（如 39/39）
            pos_no = total - self.current_index
            self.lbl_position.setText(f"{pos_no}/{total}")
        else:
            self.lbl_position.setText("0/0")
        self._sync_bar_contents()

    # ── 实盘视图 ────────────────────────────────────────────────── #
    def toggle_view(self) -> None:
        """在快讯视图与实盘视图之间切换（窗口高度按视图内容重算）。"""
        if self.current_view == 0:
            self.current_view = 1
            self.stacked.setCurrentIndex(1)
            self.btn_watch.setText("快讯")
            self.btn_watch.setProperty("label", "快讯")
            self.btn_watch.setChecked(True)
        else:
            self.current_view = 0
            self.stacked.setCurrentIndex(0)
            self.btn_watch.setText("实盘")
            self.btn_watch.setProperty("label", "实盘")
            self.btn_watch.setChecked(False)
        set_prop(self.btn_watch, "view", "price" if self.current_view else "news")
        self._relayout()

    def update_prices(self, price_data: dict) -> None:
        """接收一轮行情 ``{code: {price, change_pct, name, timestamp}}``。"""
        if not price_data:
            return
        for code, data in price_data.items():
            card = self.price_cards.get(code)
            if card is not None:
                card.update_price(data)
        self.price_data.update(price_data)
        self._refresh_price_staleness()

    def _price_stale_threshold(self) -> float:
        """判定停滞的秒数：至少 30 秒，或 3 倍行情轮询间隔。"""
        return float(max(30, int(self.price_interval) * 3))

    def _refresh_price_staleness(self) -> None:
        """无新报价超过阈值时，把卡片与折线图标为停滞；新报价到达即恢复。"""
        now = time.monotonic()
        threshold = self._price_stale_threshold()
        for card in self.price_cards.values():
            card.set_stale(now - card.last_received_at > threshold)

    @staticmethod
    def _place_price_detail(dialog: PriceDetailDialog) -> None:
        """以当前鼠标为中心弹出，保证打开时鼠标就在组件上；移出即自动关闭。"""
        pos = QCursor.pos()
        screen = QApplication.screenAt(pos) or QApplication.primaryScreen()
        if screen is None:
            return
        avail = screen.availableGeometry()
        x = min(max(avail.left(), pos.x() - dialog.width() // 2),
                avail.right() - dialog.width())
        y = min(max(avail.top(), pos.y() - dialog.height() // 2),
                avail.bottom() - dialog.height())
        dialog.move(x, y)

    def _open_price_detail(self, card: PriceCard) -> None:
        """点击折线图后打开/激活该品种的详细图表窗口。"""
        code = card.inst["code"]
        dialog = self._price_dialogs.get(code)
        if dialog is not None and dialog.isVisible():
            self._place_price_detail(dialog)
            dialog.raise_()
            dialog.activateWindow()
            return
        # 顶层无父窗口：move()/pos() 与鼠标全局坐标同一基准，弹出位置才准确
        dialog = PriceDetailDialog(card)
        self._price_dialogs[code] = dialog
        dialog.destroyed.connect(lambda _=None, c=code: self._price_dialogs.pop(c, None))
        self._place_price_detail(dialog)
        dialog.show()

    def apply_price_settings(self, interval: int, node_count: int,
                             card_order: list[str]) -> None:
        """应用实盘设置（由设置对话框调用）。"""
        self.price_interval = interval
        self.price_node_count = node_count

        if card_order != self.price_card_order:
            self.price_card_order = list(card_order)
            # 取出全部条目（含末尾的 stretch），重排后再放回
            while self.cards_layout.count():
                item = self.cards_layout.takeAt(0)
                widget = item.widget()
                if widget is not None:
                    widget.setParent(None)
            for code in card_order:
                card = self.price_cards.get(code)
                if card is not None:
                    self.cards_layout.addWidget(card)
            self.cards_layout.addStretch(1)

        for card in self.price_cards.values():
            card.set_node_count(node_count)

    # ── 定位 ────────────────────────────────────────────────────── #
    def position_bottom_right(self, margin: int = 20) -> None:
        """移到主屏右下角（用 availableGeometry，不会压到任务栏）。"""
        screen = QApplication.primaryScreen()
        if screen is None:
            return
        avail = screen.availableGeometry()
        self.move(avail.right() - self.width() - margin,
                  avail.bottom() - self.height() - margin)

    def showEvent(self, event):
        self._install_app_filter()
        self.position_bottom_right()
        # 窗口可能正好在光标下方弹出来——这种时候系统不会补发 enterEvent，
        # 所以立刻按真实光标位置校正一次，并启动兜底轮询。
        self._poll_hover()
        if not self._hover_poll.isActive():
            self._hover_poll.start()
        if self._native_drag_available and not self._drag_poll.isActive():
            self._drag_poll.start()
        self.apply_opacity()
        super().showEvent(event)

    def hideEvent(self, event):
        self._hover_poll.stop()
        self._drag_poll.stop()
        self._end_long_press()
        self._remove_app_filter()
        self._hovered = False
        self._sync_bar_contents()
        super().hideEvent(event)
