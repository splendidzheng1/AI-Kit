"""虚拟滚动列表。

为什么需要它
------------
旧实现把每条快讯都建成一个真实控件（内部还各带一个 ``QTextEdit``），上限
1000 条。滚动与增删时 Qt 要对上千个控件做布局和重绘，明显卡顿；搜索时还要
逐个控件调 ``setStyleSheet()`` 切换高亮，每次都是一次完整的样式重解析。

这里改成 **只渲染视口附近的条目**：无论历史里有 1000 还是 10000 条，同时
存在的卡片始终是几十个。高度用 ``NewsCard.height_for_width()`` 预算，
未渲染的条目也能参与布局，滚动条长度因此稳定不抖。

关键行为：

- **插入不跳位**。新快讯从顶部插入时，如果用户已经往下翻过，会同步补偿
  滚动偏移，保证眼前的内容原地不动（这是资讯流最影响体验的一点）。
- **高度自校正**。预算高度与实际高度有偏差时自动修正；若修正发生在视口
  上方，会同步平移滚动位置。
- **搜索走数据**。``find_indices()`` 直接匹配数据，不依赖控件是否已渲染。
"""

from __future__ import annotations

import bisect
import logging

from PyQt6.QtCore import QPoint, Qt, pyqtSignal
from PyQt6.QtWidgets import QAbstractScrollArea, QLabel, QWidget

from .news_card import NewsCard, measure_card_height

log = logging.getLogger(__name__)

# 视口上下各多渲染的条目数。太小会在快速拖动时露白，太大则白白多建控件。
OVERSCAN = 6
# 列表四周留白与卡片间距。
MARGIN = 8
CARD_GAP = 8
# 单次渲染允许的高度校正重试次数，防止极端情况下无限递归。
MAX_RENDER_PASSES = 3


class VirtualNewsList(QAbstractScrollArea):
    """按需渲染的新闻列表。"""

    # 条目总数变化（用于外部更新计数与空态）
    countChanged = pyqtSignal(int)
    # 卡片或空白处请求右键菜单
    contextMenuRequested = pyqtSignal(QPoint, object)
    # 用户点击了某张卡片（已读）
    cardActivated = pyqtSignal(int)
    # 滚动到顶部/离开顶部（用于"回到最新"按钮的显隐）
    atTopChanged = pyqtSignal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._items: list[dict] = []
        self._heights: list[int] = []
        self._offsets: list[int] = [0]
        self._offsets_dirty = True
        self._cards: dict[int, NewsCard] = {}
        self._unread_ids: set[str] = set()
        self._active_index = -1
        self._rendering = False
        self._at_top = True
        # 尾部额外滚动留白（像素）：供宿主窗口在列表底部悬浮「加载更早」等条，
        # 滚到底时最后一张卡片仍完整停在悬浮条上方，不会被遮住。
        self._bottom_padding = 0

        self.setFrameStyle(0)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.viewport().setObjectName("NewsViewport")
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        # 空态提示：作为 viewport 的子控件居中显示，不参与滚动
        self._empty_label = QLabel("", self.viewport())
        self._empty_label.setObjectName("EmptyHint")
        self._empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._empty_label.setWordWrap(True)
        self._empty_label.hide()

    # ── 数据 ────────────────────────────────────────────────────── #
    def set_bottom_padding(self, px: int) -> None:
        """设置尾部滚动留白并重算滚动范围（不新增任何卡片或控件）。"""
        self._bottom_padding = max(0, int(px))
        if self._offsets_dirty:
            self._rebuild_offsets()
        bar = self.verticalScrollBar()
        total = self._offsets[-1] if self._offsets else 0
        bar.setRange(0, max(0, total + self._bottom_padding - self.viewport().height()))

    def bottom_padding(self) -> int:
        return self._bottom_padding

    def count(self) -> int:
        return len(self._items)

    def items(self) -> list[dict]:
        """返回内部列表的浅拷贝（防止外部误改）。"""
        return list(self._items)

    def item(self, index: int) -> dict | None:
        if 0 <= index < len(self._items):
            return self._items[index]
        return None

    def index_of(self, item_id: str) -> int:
        for i, item in enumerate(self._items):
            if item.get("id") == item_id:
                return i
        return -1

    def set_items(self, items: list[dict], unread_ids: set[str] | None = None) -> None:
        """整体替换数据并回到顶部。"""
        self._discard_all_cards()
        self._items = list(items)
        self._heights = [0] * len(self._items)
        self._unread_ids = set(unread_ids or ())
        self._active_index = -1
        self._offsets_dirty = True
        self._apply_estimates()
        self.verticalScrollBar().setValue(0)
        self._render()
        self.countChanged.emit(len(self._items))
        self._sync_empty_state()

    def insert_at_top(self, items: list[dict], unread: bool = True) -> list[dict]:
        """把新条目插到顶部，保持当前阅读位置不跳。

        Args:
            items: 按"旧→新"顺序给出的条目（与抓取线程发出的顺序一致）。
            unread: 是否标记为未读。

        Returns:
            实际插入的条目（已存在的会被跳过）。
        """
        if not items:
            return []

        existing = {it.get("id") for it in self._items}
        fresh = [it for it in items if it.get("id") not in existing]
        if not fresh:
            return []

        bar = self.verticalScrollBar()
        at_top = bar.value() <= 0
        was_empty = not self._items
        n = len(fresh)

        card_w = self._card_width()
        new_heights = [self._estimate(it, card_w) for it in fresh]

        # 入参是"旧→新"，而列表约定 index 0 为最新，因此整体反转后再插到顶部。
        # （直接按原顺序插入会让最旧的一条排在最上面。）
        fresh = list(reversed(fresh))
        new_heights = list(reversed(new_heights))

        self._items[0:0] = fresh
        self._heights[0:0] = new_heights
        self._offsets_dirty = True
        if unread:
            for it in fresh:
                self._unread_ids.add(it.get("id", ""))

        # 已渲染卡片的索引整体后移 n 位
        if self._cards:
            self._cards = {i + n: card for i, card in self._cards.items()}
        if self._active_index >= 0:
            self._active_index += n

        self._rebuild_offsets()
        if not at_top and not was_empty:
            # 补偿：让用户眼前的那条内容原地不动
            delta = sum(new_heights) + CARD_GAP * n
            bar.setValue(bar.value() + delta)

        self._render()
        self.countChanged.emit(len(self._items))
        self._sync_empty_state()
        return fresh

    def append_items(self, items: list[dict]) -> list[dict]:
        """把更早的快讯追加到列表尾部（用于「加载更早」）。

        与 ``insert_at_top`` 相反：不动滚动位置、不标未读、不改变当前阅读项。
        返回实际追加的条目列表。
        """
        if not items:
            return []
        existing = {it.get("id") for it in self._items}
        fresh: list[dict] = []
        for it in items:
            item_id = it.get("id")
            if item_id in existing:
                continue
            existing.add(item_id)
            fresh.append(it)
        if not fresh:
            return []

        card_w = self._card_width()
        new_heights = [self._estimate(it, card_w) for it in fresh]
        self._items.extend(fresh)
        self._heights.extend(new_heights)
        self._offsets_dirty = True
        self._render()
        self.countChanged.emit(len(self._items))
        self._sync_empty_state()
        return fresh

    def clear(self) -> None:
        self._discard_all_cards()
        self._items = []
        self._heights = []
        self._offsets = [0]
        self._offsets_dirty = True
        self._unread_ids.clear()
        self._active_index = -1
        self.verticalScrollBar().setValue(0)
        self._render()
        self.countChanged.emit(0)
        self._sync_empty_state()

    def trim_to(self, max_count: int) -> None:
        """只保留前 ``max_count`` 条（丢弃最旧的）。"""
        if max_count <= 0 or len(self._items) <= max_count:
            return
        drop = len(self._items) - max_count
        dropped = self._items[max_count:]
        for it in dropped:
            self._unread_ids.discard(it.get("id", ""))
        self._items = self._items[:max_count]
        self._heights = self._heights[:max_count]
        self._offsets_dirty = True
        # 尾部索引整体前移；越界的卡片直接丢弃
        self._cards = {
            i - drop: card for i, card in self._cards.items() if i - drop >= 0
        }
        if self._active_index >= max_count:
            # 被裁掉的是尾部，落在保留区内的索引不受影响
            self._active_index = -1
        self._render()
        self.countChanged.emit(len(self._items))

    # ── 未读 ────────────────────────────────────────────────────── #
    def unread_count(self) -> int:
        return len(self._unread_ids)

    def mark_read(self, item_id: str) -> None:
        if item_id in self._unread_ids:
            self._unread_ids.discard(item_id)
            index = self.index_of(item_id)
            card = self._cards.get(index)
            if card is not None:
                card.set_unread(False)

    def mark_all_read(self) -> None:
        self._unread_ids.clear()
        for card in self._cards.values():
            card.set_unread(False)

    # ── 搜索 ────────────────────────────────────────────────────── #
    def find_indices(self, text: str) -> list[int]:
        """返回内容匹配 ``text`` 的条目索引（大小写不敏感）。

        直接匹配数据，不依赖控件是否已渲染——这正是旧实现做不到的地方。
        """
        if not text:
            return []
        needle = text.lower()
        hits: list[int] = []
        for i, item in enumerate(self._items):
            haystack = (item.get("plain") or item.get("rich_text") or "").lower()
            if needle in haystack or needle in (item.get("time") or "").lower():
                hits.append(i)
        return hits

    def set_active(self, index: int, scroll: bool = True) -> None:
        """高亮第 ``index`` 条（搜索命中的当前项）。``-1`` 取消高亮。"""
        previous = self._cards.get(self._active_index)
        self._active_index = index if 0 <= index < len(self._items) else -1
        if previous is not None:
            previous.set_highlight(False)
        if self._active_index < 0:
            return
        if scroll:
            self.ensure_visible(self._active_index)
        card = self._cards.get(self._active_index)
        if card is not None:
            card.set_highlight(True)

    def active_index(self) -> int:
        return self._active_index

    # ── 定位 ────────────────────────────────────────────────────── #
    def ensure_visible(self, index: int, align_center: bool = False) -> None:
        """滚动到让第 ``index`` 条可见。"""
        if not (0 <= index < len(self._items)):
            return
        self._rebuild_offsets()
        top = self._offsets[index]
        bottom = top + self._heights[index]
        bar = self.verticalScrollBar()
        vh = max(1, self.viewport().height())
        value = bar.value()

        # 尾部留白区域会被悬浮条占用，可见范围要扣掉它，避免定位到底部时
        # 最后一条落到悬浮条后面。
        content_vh = max(1, vh - self._bottom_padding)
        if align_center:
            value = top - max(0, (content_vh - self._heights[index]) // 2)
        elif top < value:
            value = top - MARGIN
        elif bottom > value + content_vh:
            value = bottom - content_vh + MARGIN
        else:
            return
        bar.setValue(max(0, value))

    def scroll_to_top(self) -> None:
        self.verticalScrollBar().setValue(0)

    def card_at(self, index: int) -> NewsCard | None:
        """返回已渲染的卡片；未渲染时返回 ``None``。"""
        return self._cards.get(index)

    def ensure_card(self, index: int) -> NewsCard | None:
        """强制渲染并返回第 ``index`` 条的卡片（测试与右键菜单用）。"""
        if not (0 <= index < len(self._items)):
            return None
        if index in self._cards:
            return self._cards[index]
        card = self._create_card(index)
        if card is not None:
            self._layout_cards()
        return card

    def rendered_count(self) -> int:
        """当前实际存在的卡片控件数（用于验证虚拟化是否生效）。"""
        return len(self._cards)

    def set_empty_text(self, text: str) -> None:
        self._empty_label.setText(text)
        self._sync_empty_state()

    def _sync_empty_state(self) -> None:
        if self._items:
            self._empty_label.hide()
            return
        self._position_empty_label()
        self._empty_label.show()
        self._empty_label.raise_()

    def _position_empty_label(self) -> None:
        vw, vh = self.viewport().width(), self.viewport().height()
        self._empty_label.setGeometry(MARGIN * 2, MARGIN * 2,
                                      max(10, vw - MARGIN * 4),
                                      max(10, vh - MARGIN * 4))

    # ── 布局计算 ────────────────────────────────────────────────── #
    def _card_width(self) -> int:
        return max(60, self.viewport().width() - 2 * MARGIN)

    def _estimate(self, item: dict, width: int) -> int:
        """未渲染条目的高度预算。

        直接用与真实卡片同配置的文档测量（见 ``measure_card_height``），
        因此预算值与实际值逐像素一致，滚动位置不会因高度修正而漂移。
        """
        return measure_card_height(item, width)

    def _apply_estimates(self) -> None:
        width = self._card_width()
        self._heights = [self._estimate(it, width) for it in self._items]

    def _rebuild_offsets(self) -> None:
        offsets = [MARGIN]
        total = MARGIN
        for h in self._heights:
            total += h + CARD_GAP
            offsets.append(total)
        self._offsets = offsets
        self._offsets_dirty = False

    def _visible_range(self, top: int, vh: int) -> tuple[int, int]:
        """返回需要渲染的闭区间 ``[first, last]``。"""
        if not self._items:
            return 0, -1
        first_visible, last_visible = self._visible_bounds(top, vh)
        return (max(0, first_visible - OVERSCAN),
                min(len(self._items) - 1, last_visible + OVERSCAN))

    def _visible_bounds(self, top: int, vh: int) -> tuple[int, int]:
        """返回真正与视口相交的闭区间 ``[first_visible, last_visible]``。

        与 ``_visible_range`` 的区别是这里 **不含** 上下缓冲，用来判断
        "哪些条目在视口上方"——高度校正的滚动补偿必须以此为界，否则会把
        视口内的条目也当成上方内容，白白把列表滚下去。
        """
        if not self._items:
            return 0, -1
        bottom = top + vh
        # offsets[i] 是第 i 条的顶边；找第一个底边超过 top 的条目
        first = bisect.bisect_right(self._offsets, top) - 1
        first = max(0, min(first, len(self._items) - 1))
        last = bisect.bisect_left(self._offsets, bottom)
        last = max(first, min(last, len(self._items) - 1))
        return first, last

    # ── 渲染 ────────────────────────────────────────────────────── #
    def _render(self) -> None:
        if self._rendering:
            return
        self._rendering = True
        try:
            for _ in range(MAX_RENDER_PASSES):
                if not self._render_once():
                    break
        finally:
            self._rendering = False
        self._update_at_top()

    def _render_once(self) -> bool:
        """渲染一轮。返回是否发生了高度校正（需要再跑一轮）。"""
        if self._offsets_dirty:
            self._rebuild_offsets()

        vw = self.viewport().width()
        vh = self.viewport().height()
        bar = self.verticalScrollBar()
        total = self._offsets[-1] if self._offsets else 0
        bar.setRange(0, max(0, total + self._bottom_padding - vh))
        bar.setPageStep(max(1, vh))
        bar.setSingleStep(24)

        top = bar.value()
        first, last = self._visible_range(top, vh)
        first_visible, _ = self._visible_bounds(top, vh)

        # 1) 回收离开渲染窗口的卡片
        for index in [i for i in self._cards if i < first or i > last]:
            self._discard_card(index)

        # 2) 创建缺失的卡片，并记录实际高度
        corrected = False
        shift = 0
        card_w = self._card_width()
        for index in range(first, last + 1):
            if index in self._cards:
                continue
            card = self._create_card(index)
            if card is None:
                continue
            real_h = card.height_for_width(card_w)
            delta = real_h - self._heights[index]
            if delta != 0:
                self._heights[index] = real_h
                corrected = True
                if index < first_visible:
                    # 修正发生在视口上方：平移滚动位置，保持视觉稳定
                    shift += delta

        if corrected:
            self._rebuild_offsets()
            if shift:
                bar.setValue(max(0, bar.value() + shift))

        self._layout_cards()
        return corrected

    def _create_card(self, index: int) -> NewsCard | None:
        item = self._items[index]
        card = NewsCard(item, parent=self.viewport(),
                        context_menu_callback=self._on_card_context_menu)
        card.read_requested.connect(lambda c=card, i=index: self._on_card_read(i, c))
        card.set_unread(item.get("id", "") in self._unread_ids)
        if index == self._active_index:
            card.set_highlight(True)
        self._cards[index] = card
        card.show()
        return card

    def _discard_card(self, index: int) -> None:
        card = self._cards.pop(index, None)
        if card is None:
            return
        card.setParent(None)
        card.deleteLater()

    def _discard_all_cards(self) -> None:
        for index in list(self._cards):
            self._discard_card(index)

    def _layout_cards(self) -> None:
        """把已渲染卡片摆到各自偏移上。"""
        if self._offsets_dirty:
            self._rebuild_offsets()
        top = self.verticalScrollBar().value()
        card_w = self._card_width()
        for index, card in self._cards.items():
            y = self._offsets[index] - top
            card.setGeometry(MARGIN, y, card_w, self._heights[index])

    def _update_at_top(self) -> None:
        at_top = self.verticalScrollBar().value() <= 0
        if at_top != self._at_top:
            self._at_top = at_top
            self.atTopChanged.emit(at_top)

    # ── 事件 ────────────────────────────────────────────────────── #
    def scrollContentsBy(self, dx: int, dy: int) -> None:
        self._layout_cards()
        self._render()
        self.viewport().update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        # 宽度变了，所有高度预算失效，重算后重排
        self._apply_estimates()
        self._offsets_dirty = True
        self._position_empty_label()
        self._render()

    def contextMenuEvent(self, event):
        """空白处右键：转发给宿主窗口。"""
        self.contextMenuRequested.emit(event.globalPos(), None)
        event.accept()

    def _on_card_context_menu(self, global_pos, card) -> None:
        self.contextMenuRequested.emit(global_pos, card)

    def _on_card_read(self, index: int, card: NewsCard) -> None:
        item = self._items[index] if 0 <= index < len(self._items) else None
        if item is not None:
            self.mark_read(item.get("id", ""))
        card.set_unread(False)
        self.cardActivated.emit(index)
