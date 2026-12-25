"""标题栏与状态栏。

旧实现把 4 个悬浮按钮用绝对坐标硬摆在窗口右上角（``resizeEvent`` 里写死
``move(width-35, 5/40/75/110)``），带来三个问题：

- 窗口一窄就压住搜索框；
- 按钮间距与窗口尺寸耦合，改布局必须同步改魔法数字；
- 没有标题与状态，用户看不出"现在有没有连上网"。

这里改成标准标题栏：图标 + 标题 + 状态文字 + 一排图标按钮，全部走布局
管理器，任何宽度都不会重叠。
"""

from __future__ import annotations

from PyQt6.QtCore import QPoint, Qt, pyqtSignal
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QWidget

from .. import icons, theme
from .buttons import IconButton, TextButton
from .common import dpr, set_prop


class TitleBar(QWidget):
    """可拖动的窗口标题栏。"""

    searchRequested = pyqtSignal()
    refreshRequested = pyqtSignal()
    miniRequested = pyqtSignal()
    settingsRequested = pyqtSignal()
    closeRequested = pyqtSignal()
    focusRequested = pyqtSignal()

    def __init__(self, title: str = "新浪快讯", parent=None):
        super().__init__(parent)
        self.setObjectName("TitleBar")
        self.setFixedHeight(38)
        self._drag_offset: QPoint | None = None

        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 0, 6, 0)
        layout.setSpacing(2)

        self.icon_label = QLabel()
        self.icon_label.setFixedSize(18, 18)
        self.icon_label.setScaledContents(True)
        self.icon_label.setPixmap(
            icons.app_icon(18).pixmap(18, 18)
        )
        layout.addWidget(self.icon_label)
        layout.addSpacing(6)

        self.title_label = QLabel(title)
        self.title_label.setObjectName("TitleText")
        layout.addWidget(self.title_label)

        layout.addSpacing(8)
        self.status_label = QLabel("")
        self.status_label.setObjectName("TitleStatus")
        layout.addWidget(self.status_label)

        layout.addStretch(1)

        # 焦点筛选快速开关：选中=只看焦点，取消=全部；快捷键 Ctrl+Shift+F
        self.btn_focus = TextButton("仅焦点", "只显示焦点快讯 (Ctrl+Shift+F)",
                                    checkable=True)
        self.btn_focus.setObjectName("FocusToggleButton")
        self.btn_focus.setChecked(True)
        self.btn_focus.clicked.connect(self.focusRequested)
        layout.addWidget(self.btn_focus)
        layout.addSpacing(2)

        self.btn_search = IconButton("search", "搜索 (Ctrl+F)")
        self.btn_search.clicked.connect(self.searchRequested)
        layout.addWidget(self.btn_search)

        self.btn_refresh = IconButton("refresh", "立即抓取一次 (Ctrl+R)")
        self.btn_refresh.clicked.connect(self.refreshRequested)
        layout.addWidget(self.btn_refresh)

        self.btn_mini = IconButton("mini", "迷你模式 (Ctrl+M)")
        self.btn_mini.clicked.connect(self.miniRequested)
        layout.addWidget(self.btn_mini)

        self.btn_settings = IconButton("settings", "设置 (Ctrl+,)")
        self.btn_settings.clicked.connect(self.settingsRequested)
        layout.addWidget(self.btn_settings)

        self.btn_close = IconButton("close", "关闭（最小化到托盘）", danger=True)
        self.btn_close.clicked.connect(self.closeRequested)
        layout.addWidget(self.btn_close)

    def set_status(self, text: str) -> None:
        """标题栏完整显示状态文字（不省略），鼠标悬停也有全文提示。"""
        self.status_label.setText(text)
        self.status_label.setToolTip(text)

    def set_refresh_busy(self, busy: bool) -> None:
        """抓取进行中把刷新按钮置灰，避免连点。"""
        self.btn_refresh.setEnabled(not busy)

    def set_focus_only(self, enabled: bool) -> None:
        """同步「仅焦点 / 全部」开关的文案与选中态。"""
        self.btn_focus.setChecked(bool(enabled))
        self.btn_focus.setText("仅焦点" if enabled else "全部")
        self.btn_focus.setToolTip(
            "只显示焦点快讯 (Ctrl+Shift+F)" if enabled
            else "显示全部快讯 (Ctrl+Shift+F)"
        )

    # ── 拖动 ────────────────────────────────────────────────────── #
    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            window = self.window()
            self._drag_offset = event.globalPosition().toPoint() - window.pos()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.window().move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._drag_offset = None
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        """双击标题栏空白处等同于点关闭（最小化到托盘）。"""
        if event.button() == Qt.MouseButton.LeftButton:
            self.closeRequested.emit()
        super().mouseDoubleClickEvent(event)


class StatusBar(QWidget):
    """底部状态栏：连接状态圆点 + 说明文字 + 右侧计数。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("StatusBar")
        self.setFixedHeight(26)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 0, 10, 0)
        layout.setSpacing(6)

        self.dot = QLabel()
        self.dot.setObjectName("StatusDot")
        self.dot.setProperty("state", "idle")
        layout.addWidget(self.dot)

        self.text_label = QLabel("准备就绪")
        self.text_label.setObjectName("StatusText")
        layout.addWidget(self.text_label)

        layout.addStretch(1)

        self.count_label = QLabel("")
        self.count_label.setObjectName("StatusText")
        layout.addWidget(self.count_label)

    def set_state(self, state: str, text: str) -> None:
        """更新状态圆点与文字。

        Args:
            state: ``ok`` / ``loading`` / ``error`` / ``idle`` 之一。
            text: 人类可读的状态说明。
        """
        set_prop(self.dot, "state", state)
        self.text_label.setText(text)
        self.text_label.setToolTip(text)

    def set_counts(self, total: int, unread: int) -> None:
        if unread > 0:
            self.count_label.setText(f"{total} 条 · {unread} 未读")
        else:
            self.count_label.setText(f"{total} 条")
