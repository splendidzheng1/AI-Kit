"""新闻卡片。

相比旧实现的变化：

- **样式外置**。旧卡片把整段 QSS 写在 ``setStyleSheet()`` 里，而且
  ``set_highlight()`` 每次切换都要重新抛光整张卡片；现在状态用动态属性
  （``unread`` / ``active``）表达，只有属性真的变了才重新抛光。
- **高度可预算**。新增 ``height_for_width()``，虚拟列表据此在卡片还没创建
  时就能算出布局，滚动条不会抖。
- **搜索走数据不走控件**。``contains_text()`` 匹配纯文本副本（``plain``），
  未渲染的卡片也能被搜到，且不会被 HTML 标签干扰。
- **未读态**。新到的快讯左侧有一条强调色竖线，读过即消失。
"""

from __future__ import annotations

import logging
import webbrowser

from PyQt6.QtCore import QSize, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QPalette, QTextOption
from PyQt6.QtWidgets import (QApplication, QFrame, QHBoxLayout, QLabel,
                             QSizePolicy, QTextEdit, QVBoxLayout)

from .. import theme
from .common import make_tag_badges, set_prop

log = logging.getLogger(__name__)


def force_polish(widget) -> None:
    """强制重新解析该控件的样式表。

    ``QTextEdit`` 在构造期就可能已完成抛光，此后调用 ``ensurePolished()``
    是空操作——于是 ``setObjectName()`` 设上去的 ``#NewsBody`` 规则不会生效，
    控件仍沿用构造时的默认字体。测量高度时这会造成"首次测量用旧字体、
    后续用新字体"的不一致，必须显式重抛一次。
    """
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)


class AutoHeightTextEdit(QTextEdit):
    """只读文本框，高度随内容自适应，不出现内部滚动条。

    保留旧版的 ``ctrl_clicked`` 信号与 ``context_menu_callback`` 钩子，
    因此右键菜单转发与 Ctrl+点击看图的既有行为不变。
    """

    ctrl_clicked = pyqtSignal()

    def __init__(self, text: str = "", parent=None):
        super().__init__(parent)
        self.setReadOnly(True)
        self.setFrameStyle(QFrame.Shape.NoFrame)
        # 高度由文档决定，内部滚动条永远不该出现
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setWordWrapMode(QTextOption.WrapMode.WordWrap)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        # 选中色高亮。这张卡片刻意 NoFocus（保留方向键翻列表），而 NoFocus 的
        # 文本框画选区时走的是调色板 **Inactive** 组 —— 不设的话系统默认是一片
        # 暗灰蓝，看着就像"没有高亮"。Active 和 Inactive 一起设成亮蓝 + 白字。
        pal = self.palette()
        hl = QColor(theme.SELECTION_BG)
        for group in (QPalette.ColorGroup.Active, QPalette.ColorGroup.Inactive):
            pal.setColor(group, QPalette.ColorRole.Highlight, hl)
            pal.setColor(group, QPalette.ColorRole.HighlightedText, QColor("#ffffff"))
        self.setPalette(pal)
        self.document().setDocumentMargin(0)
        self.setText(text)

        # 由宿主窗口提供：右键时显示窗口级菜单而非 QTextEdit 自带编辑菜单，
        # 这样"清空新闻"这类全局操作在卡片任何位置都够得着。
        # 签名：callback(global_pos: QPoint)
        self.context_menu_callback = None

    # ── 高度计算 ────────────────────────────────────────────────── #
    def document_height(self, width: int) -> int:
        """给定内容宽度，返回恰好容纳全文所需的高度（px）。

        两个容易踩的坑，都在下面处理掉了：

        1. 文档默认字体必须同步为控件 **当前** 字体。控件字体由全局 QSS 决定，
           而 QSS 只在抛光后才生效；不同步的话测量结果会随"控件创建得早还是
           晚"而变化。
        2. 改完字体直接读 ``size()`` 拿到的是 **上一次的陈旧布局**——Qt 不会
           因为默认字体变化而使已算好的排版失效。实测必须先把 ``textWidth``
           置为 -1 强制失效，再设回目标宽度，首次读取才准确。
        """
        doc = self.document()
        doc.setDefaultFont(self.font())
        doc.setTextWidth(-1)          # 强制失效旧布局
        doc.setTextWidth(max(1, width))
        return int(doc.size().height()) + 2

    def sizeHint(self) -> QSize:
        width = max(1, self.width())
        return QSize(width, self.document_height(width))

    def minimumSizeHint(self) -> QSize:
        return QSize(0, self.sizeHint().height())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.updateGeometry()

    # ── 事件 ────────────────────────────────────────────────────── #
    def contextMenuEvent(self, event):
        if self.context_menu_callback is not None:
            self.context_menu_callback(event.globalPos())
            event.accept()
            return
        super().contextMenuEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            if QApplication.keyboardModifiers() & Qt.KeyboardModifier.ControlModifier:
                self.ctrl_clicked.emit()
                return
        super().mousePressEvent(event)


class NewsCard(QFrame):
    """单条快讯卡片。

    布局：顶部一行（时间 · 来源 · 图片提示）+ 正文。
    卡片本体不持样式表，全部走全局 QSS 的 ``#NewsCard`` 选择器。
    """

    # 布局常量：height_for_width() 与虚拟列表共用，必须与 addLayout 的
    # 实际设置保持一致，否则卡片会被裁切或留白。
    MARGIN_X = 12
    MARGIN_Y = 9
    HEADER_H = 18
    GAP = 4
    BORDER = 2

    read_requested = pyqtSignal(object)

    def __init__(self, news_data: dict, parent=None, context_menu_callback=None):
        super().__init__(parent)
        self.news_data = news_data
        self.context_menu_callback = context_menu_callback
        self._unread = False
        self._active = False
        self.setObjectName("NewsCard")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._init_ui()

    # ── 构建 ────────────────────────────────────────────────────── #
    def _init_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(self.MARGIN_X, self.MARGIN_Y,
                                 self.MARGIN_X, self.MARGIN_Y)
        layout.setSpacing(self.GAP)

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(8)

        self.time_label = QLabel(self._format_time(self.news_data.get("time", "")))
        self.time_label.setObjectName("NewsTime")
        header.addWidget(self.time_label)

        source = self.news_data.get("source") or ""
        if source:
            source_label = QLabel(source)
            source_label.setObjectName("NewsSource")
            header.addWidget(source_label)

        # 标签徽章：焦点优先展示，最多 3 个（有图片时最多 2 个，给图片提示留位置）
        has_images = bool(self.news_data.get("images"))
        self.tag_badges = make_tag_badges(
            self.news_data.get("tags"),
            parent=self,
            object_name="NewsTag",
            max_tags=2 if has_images else 3,
        )
        for badge in self.tag_badges:
            header.addWidget(badge)
            header.setAlignment(badge, Qt.AlignmentFlag.AlignVCenter)

        header.addStretch(1)

        if has_images:
            hint = QLabel("含图片 · Ctrl+点击查看")
            hint.setObjectName("NewsImageHint")
            header.addWidget(hint)

        layout.addLayout(header)

        self.content_edit = AutoHeightTextEdit(self.news_data.get("rich_text", ""))
        self.content_edit.setObjectName("NewsBody")
        force_polish(self.content_edit)
        self.content_edit.ctrl_clicked.connect(self.on_ctrl_click)
        self.content_edit.context_menu_callback = self._forward_context_menu
        layout.addWidget(self.content_edit)

    @staticmethod
    def _format_time(raw: str) -> str:
        """把 ``2026-12-23 14:03:27`` 压成 ``14:03``；跨天的保留日期。

        列表里绝大多数快讯都是今天的，只显示时分能显著降低视觉噪音。
        """
        if not raw:
            return "--:--"
        text = raw.strip()
        if len(text) >= 16 and text[4] == "-" and text[7] == "-":
            date_part, time_part = text[:10], text[11:16]
            if date_part == _today_str():
                return time_part
            return f"{date_part[5:]} {time_part}"
        return text

    # ── 尺寸 ────────────────────────────────────────────────────── #
    def height_for_width(self, width: int) -> int:
        """给定卡片总宽度，返回所需高度。

        这是虚拟列表的核心：无需真正创建控件即可预算布局。
        测量前先抛光，确保字体与最终显示时一致。
        """
        self.ensurePolished()
        inner = max(40, width - 2 * self.MARGIN_X - self.BORDER)
        body_h = self.content_edit.document_height(inner)
        return 2 * self.MARGIN_Y + self.HEADER_H + self.GAP + body_h + self.BORDER

    # ── 状态 ────────────────────────────────────────────────────── #
    def set_unread(self, unread: bool) -> None:
        """设置未读态（左侧强调色竖线）。"""
        if self._unread == unread:
            return
        self._unread = unread
        set_prop(self, "unread", "true" if unread else "false")

    def is_unread(self) -> bool:
        return self._unread

    def set_highlight(self, active: bool) -> None:
        """设置"搜索命中的当前项"高亮。"""
        if self._active == active:
            return
        self._active = active
        set_prop(self, "active", "true" if active else "false")

    def is_highlighted(self) -> bool:
        return self._active

    # ── 搜索 ────────────────────────────────────────────────────── #
    def contains_text(self, text: str) -> bool:
        """是否包含关键字（大小写不敏感）。

        匹配纯文本副本，没有 ``plain`` 时回退到原始富文本。
        """
        if not text:
            return False
        needle = text.lower()
        haystack = self.news_data.get("plain")
        if haystack is None:
            haystack = self.news_data.get("rich_text", "")
        return (needle in haystack.lower()
                or needle in self.news_data.get("time", "").lower())

    # ── 事件 ────────────────────────────────────────────────────── #
    def contextMenuEvent(self, event):
        if self.context_menu_callback is not None:
            self.context_menu_callback(event.globalPos(), self)
            event.accept()
            return
        super().contextMenuEvent(event)

    def _forward_context_menu(self, global_pos) -> None:
        """正文文本框上的右键冒泡到卡片。"""
        if self.context_menu_callback is not None:
            self.context_menu_callback(global_pos, self)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            if QApplication.keyboardModifiers() & Qt.KeyboardModifier.ControlModifier:
                self.on_ctrl_click()
            else:
                self.read_requested.emit(self)
        super().mousePressEvent(event)

    def on_ctrl_click(self) -> None:
        """在浏览器打开该快讯的首张图片。"""
        images = self.news_data.get("images") or []
        if not images:
            return
        url = images[0]
        if isinstance(url, dict):
            url = url.get("url")
        if not isinstance(url, str) or not url.strip():
            return
        try:
            webbrowser.open(url)
        except Exception:
            log.warning("打开图片失败: %s", url, exc_info=True)


def _today_str() -> str:
    from datetime import date
    return date.today().strftime("%Y-%m-%d")


# ── 高度测量 ────────────────────────────────────────────────────────── #
# 虚拟列表必须在卡片还没创建时就算出它的布局。如果用"字符数 ÷ 每行字数"这类
# 估算，中文与英文混排时误差很大，滚动位置会漂移。这里改为用一个与真实卡片
# 配置完全一致的隐藏控件来测量，保证"预算高度 == 实际高度"。
_MEASURER: AutoHeightTextEdit | None = None


def _looks_like_rich_text(text: str) -> bool:
    """与 ``QTextEdit.setText()`` 的判定保持一致的富文本嗅探。"""
    try:
        return bool(Qt.mightBeRichText(text))
    except AttributeError:
        return "<" in text and ">" in text


def measure_body_height(text: str, width: int) -> int:
    """测量正文在给定宽度下所需的高度（px）。

    刻意 **复刻** 真实卡片的测量路径：同一个 ``AutoHeightTextEdit`` 类、
    同样的 objectName、同样的 ``setText()`` + ``document_height()``。
    只有走完全相同的代码路径，预算高度才能与实际高度逐像素一致。
    """
    global _MEASURER
    if _MEASURER is None:
        _MEASURER = AutoHeightTextEdit()
        _MEASURER.setObjectName("NewsBody")
        force_polish(_MEASURER)  # 与真实卡片走同样的抛光路径，字体才一致

    _MEASURER.setText(text)
    return _MEASURER.document_height(width)


def measure_card_height(item: dict, width: int) -> int:
    """测量整张卡片在给定宽度下的高度（px），与 ``NewsCard.height_for_width`` 对齐。"""
    inner = max(40, width - 2 * NewsCard.MARGIN_X - NewsCard.BORDER)
    body_h = measure_body_height(item.get("rich_text", ""), inner)
    return (2 * NewsCard.MARGIN_Y + NewsCard.HEADER_H + NewsCard.GAP
            + body_h + NewsCard.BORDER)
