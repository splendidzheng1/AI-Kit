"""控件层共享的小工具。"""

from __future__ import annotations

from PyQt6.QtWidgets import QLabel, QWidget


def repolish(widget: QWidget) -> None:
    """让 Qt 重新解析该控件的样式表。

    动态属性（``unread`` / ``active`` / ``state`` 等）变化后必须调用，
    否则 QSS 里的属性选择器不会重新生效。
    """
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)
    widget.update()


def set_prop(widget: QWidget, name: str, value) -> bool:
    """设置动态属性；值未变时不触发重新抛光。

    Returns:
        是否真的发生了变化（调用方可据此决定要不要做后续工作）。
    """
    if widget.property(name) == value:
        return False
    widget.setProperty(name, value)
    repolish(widget)
    return True


def dpr(widget: QWidget) -> float:
    """取控件所在屏幕的设备像素比（HiDPI 下通常为 1.25 / 1.5 / 2.0）。"""
    try:
        return float(widget.devicePixelRatioF())
    except (AttributeError, RuntimeError):
        return 1.0


def make_tag_badges(tags, parent: QWidget | None = None,
                    object_name: str = "NewsTag", max_tags: int = 3) -> list[QLabel]:
    """把上游标签数组做成紧凑徽章列表，「焦点」恒定排在最前。

    ``normalize_news()`` 已把 ``tag[].name`` 规整成 ``tags: list[str]``；
    这里只负责展示，不改变数据。超出 ``max_tags`` 的标签省略，避免把卡片头部
    或迷你窗时间行撑爆。
    """
    ordered = [str(t).strip() for t in (tags or []) if str(t).strip()]
    if "焦点" in ordered:
        ordered.remove("焦点")
        ordered.insert(0, "焦点")

    badges: list[QLabel] = []
    for name in ordered[:max_tags]:
        label = QLabel(name, parent)
        label.setObjectName(object_name)
        # 注意：属性名不能叫 "focus"——Qt 会把它当窗口焦点属性并转成布尔 False
        label.setProperty("focusTag", "true" if name == "焦点" else "false")
        label.setToolTip(f"标签：{name}")
        badges.append(label)
    return badges
