"""正常模式卡片列表顶部的标签多选筛选条。

标签来自当前已加载快讯的 ``tags`` 字段（按出现频次降序，胶囊上显示数量）；
点选多个标签时按「并集」展示命中任一标签的快讯，未选中任何标签则显示全部
（与「仅焦点」开关叠加生效）。单行横向排布，滚轮与横向滚动条均可左右移动
浏览更多标签；控件本身不持有业务数据，只维护选中集合并发出变更信号。
"""

from __future__ import annotations

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (QFrame, QHBoxLayout, QPushButton, QSizePolicy,
                             QVBoxLayout, QWidget)
from .scroll import HorizontalWheelScrollArea


class TagFilterBar(QWidget):
    """可多选、可横向滚动的标签筛选胶囊条；无标签时自动隐藏。"""

    selection_changed = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("TagFilterBar")
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self._chips: dict[str, QPushButton] = {}
        self._counts: dict[str, int] = {}
        self._selected: set[str] = set()
        self._updating = False

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.scroll = HorizontalWheelScrollArea()
        self.scroll.setObjectName("TagFilterScroll")
        self.scroll.setWidgetResizable(True)
        # 横向滚动条常显：提示右侧还有更多标签，可直接拖动或滚轮左右浏览
        self.scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        self.scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setFrameStyle(QFrame.Shape.NoFrame)
        outer.addWidget(self.scroll)

        self.viewport = QWidget()
        self.viewport.setObjectName("TagFilterViewport")
        self.row_layout = QHBoxLayout(self.viewport)
        self.row_layout.setContentsMargins(8, 5, 8, 3)
        self.row_layout.setSpacing(6)
        self.row_layout.addStretch(1)
        self.scroll.setWidget(self.viewport)

        self.btn_all = QPushButton("全部")
        self.btn_all.setObjectName("TagFilterAll")
        self.btn_all.setCheckable(True)
        self.btn_all.setChecked(True)
        self.btn_all.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_all.setToolTip("清除标签筛选，显示全部标签的快讯")
        self.btn_all.clicked.connect(self._on_all_clicked)
        self.row_layout.insertWidget(0, self.btn_all)
        self.setVisible(False)

    def selected_tags(self) -> set[str]:
        return set(self._selected)

    def tags(self) -> list[str]:
        return list(self._chips)

    def counts(self) -> dict[str, int]:
        return dict(self._counts)

    def _chip_order(self) -> list[QPushButton]:
        return [self.btn_all, *self._chips.values()]

    def set_available_tags(self, tags) -> None:
        """同步可用标签及数量。

        支持 ``[(tag, count), ...]`` 或纯 ``[tag, ...]``；标签集合不变时只
        刷新数量文案，不重建按钮，避免轮询抖动与焦点丢失。
        """
        cleaned: list[tuple[str, int]] = []
        seen: set[str] = set()
        for entry in tags or []:
            if isinstance(entry, (tuple, list)):
                name = str(entry[0]).strip()
                count = int(entry[1]) if len(entry) > 1 else 0
            else:
                name = str(entry).strip()
                count = 0
            if name and name not in seen:
                seen.add(name)
                cleaned.append((name, max(0, count)))

        names = [name for name, _ in cleaned]
        if names == list(self._chips):
            self._counts = dict(cleaned)
            for name, count in cleaned:
                self._chips[name].setText(self._chip_text(name, count))
            self.viewport.updateGeometry()
            return

        for chip in self._chips.values():
            self.row_layout.removeWidget(chip)
            chip.deleteLater()
        self._chips.clear()
        self._counts = dict(cleaned)
        for name, count in cleaned:
            btn = QPushButton(self._chip_text(name, count))
            btn.setObjectName("TagFilterChip")
            btn.setProperty("tag", name)
            if name == "焦点":
                btn.setProperty("focusTag", "true")
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setToolTip(f"筛选含「{name}」标签的快讯（共 {count} 条，可多选）")
            btn.clicked.connect(lambda _checked, t=name: self._on_chip_clicked(t))
            self.row_layout.insertWidget(self.row_layout.count() - 1, btn)
            self._chips[name] = btn
        # 已选标签若已不在可用集合中则移除，避免残留隐形筛选
        self._selected &= set(names)
        self._sync_checked()
        self.setVisible(bool(names))
        self.viewport.updateGeometry()
        self.updateGeometry()

    @staticmethod
    def _chip_text(tag: str, count: int) -> str:
        return f"{tag}  {count}" if count > 0 else tag

    def set_selected_tags(self, tags) -> None:
        self._selected = set(tags or []) & set(self._chips)
        self._sync_checked()
        self.selection_changed.emit()

    def clear_selection(self) -> None:
        if not self._selected:
            return
        self._selected.clear()
        self._sync_checked()
        self.selection_changed.emit()

    def _on_chip_clicked(self, tag: str) -> None:
        if self._updating:
            return
        if tag in self._selected:
            self._selected.discard(tag)
        else:
            self._selected.add(tag)
        self._sync_checked()
        self.selection_changed.emit()

    def _on_all_clicked(self) -> None:
        if self._updating:
            return
        self._selected.clear()
        self._sync_checked()
        self.selection_changed.emit()

    def _sync_checked(self) -> None:
        self._updating = True
        self.btn_all.setChecked(not self._selected)
        for tag, btn in self._chips.items():
            btn.setChecked(tag in self._selected)
        self._updating = False
