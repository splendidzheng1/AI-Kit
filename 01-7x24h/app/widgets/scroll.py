"""滚动区域变体。"""

from __future__ import annotations

from PyQt6.QtWidgets import QScrollArea


class HorizontalWheelScrollArea(QScrollArea):
    """把竖向滚轮增量映射到横向滚动条的滚动区域（用于盯盘卡片视图）。

    滚轮向上 → 向左翻看更早的卡片，滚轮向下 → 向右翻看后面的卡片；
    触控板的小步进增量同样适用（按像素平滑滚动）。
    """

    def wheelEvent(self, event):
        bar = self.horizontalScrollBar()
        delta = event.angleDelta().y()
        if delta == 0:
            delta = event.angleDelta().x()
        if bar is not None and delta != 0:
            bar.setValue(bar.value() - delta)
            event.accept()
        else:
            super().wheelEvent(event)
