"""按钮控件。

``IconButton`` 用矢量图标替代 emoji：旧代码的 🔍 📋 🗑 ⟳ 在不同 Windows 版本
上字形、基线、宽度都不一致，迷你窗那排按钮能排下 7 个纯属运气。

``TextButton`` 用于需要文字说明的操作（"最新""正常模式"）。
两者都靠 objectName 挂全局 QSS，自身不持样式表。
"""

from __future__ import annotations

from PyQt6.QtCore import QEvent, QSize, Qt
from PyQt6.QtWidgets import QPushButton

from .. import icons, theme
from .common import dpr, set_prop


class IconButton(QPushButton):
    """纯图标按钮，图标颜色随启用状态变化。"""

    def __init__(self, icon_name: str, tooltip: str = "", size: int = 26,
                 icon_size: int = 16, danger: bool = False, parent=None):
        super().__init__(parent)
        self._icon_name = icon_name
        self._icon_size = icon_size
        self.setObjectName("IconButton")
        self.setFixedSize(size, size)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFlat(True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        if tooltip:
            self.setToolTip(tooltip)
        if danger:
            self.setProperty("danger", "true")
        self._refresh_icon()

    def _refresh_icon(self) -> None:
        color = theme.TEXT_SECONDARY if self.isEnabled() else theme.TEXT_MUTED
        self.setIcon(icons.icon(self._icon_name, color, self._icon_size, dpr(self)))
        self.setIconSize(QSize(self._icon_size, self._icon_size))

    def changeEvent(self, event):
        # 启用状态变化时换图标颜色（QSS 管不到图标本身）
        if event.type() == QEvent.Type.EnabledChange:
            self._refresh_icon()
        super().changeEvent(event)

    def set_icon_name(self, icon_name: str) -> None:
        """切换图标（例如"实盘"↔"快讯"视图切换按钮）。"""
        self._icon_name = icon_name
        self._refresh_icon()

    def set_danger(self, danger: bool) -> None:
        set_prop(self, "danger", "true" if danger else "false")


class TextButton(QPushButton):
    """文字按钮，可勾选。"""

    def __init__(self, text: str, tooltip: str = "", checkable: bool = False,
                 parent=None):
        super().__init__(text, parent)
        self.setObjectName("TextButton")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        if tooltip:
            self.setToolTip(tooltip)
        if checkable:
            self.setCheckable(True)
