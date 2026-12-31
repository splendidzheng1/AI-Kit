"""配置读写与边界校验。

旧实现直接 ``settings.value("max_cards", 1000, type=int)``，问题有三个：

1. **没有范围校验**。手改注册表或旧版本写入的脏值（比如 ``max_cards=0``、
   ``fetch_interval=-5``）会被原样吃进去，表现为"界面莫名空白"或"疯狂请求"，
   很难排查。
2. **类型转换可能抛异常**。``type=int`` 在遇到无法转换的值时会抛
   ``TypeError``，直接让窗口构造失败。
3. **默认值散落**。同一个默认值在读取处、设置对话框、迷你窗各写一遍，
   改的时候容易漏。

这里用一个 dataclass 把默认值、合法区间、持久化键集中到一处，
``load()`` 读到的任何脏值都会被夹回合法区间并记一条警告日志，
**永远不会因为配置问题启动失败**。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from PyQt6.QtCore import QSettings

from .models import INSTRUMENTS

log = logging.getLogger(__name__)

ORG_NAME = "AI-Kit"
APP_NAME = "XinlangNews"


def _clamp_int(raw, default: int, lo: int, hi: int, key: str) -> int:
    """把任意输入夹成 ``[lo, hi]`` 内的整数，失败时退回 ``default``。"""
    try:
        value = int(raw)
    except (TypeError, ValueError):
        log.warning("配置 %s=%r 无法转为整数，回退默认值 %s", key, raw, default)
        return default
    if not (lo <= value <= hi):
        clamped = max(lo, min(hi, value))
        log.warning("配置 %s=%s 超出区间 [%s, %s]，已夹到 %s", key, value, lo, hi, clamped)
        return clamped
    return value


def _clamp_float(raw, default: float, lo: float, hi: float, key: str) -> float:
    try:
        value = float(raw)
    except (TypeError, ValueError):
        log.warning("配置 %s=%r 无法转为浮点数，回退默认值 %s", key, raw, default)
        return default
    if not (lo <= value <= hi):
        clamped = max(lo, min(hi, value))
        log.warning("配置 %s=%s 超出区间 [%s, %s]，已夹到 %s", key, value, lo, hi, clamped)
        return clamped
    return value


def _coerce_bool(raw, default: bool, key: str) -> bool:
    """把 QSettings 里的布尔/数字/字符串安全转成 bool，失败回退默认值。"""
    if raw is None:
        return default
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, (int, float)):
        return bool(raw)
    text = str(raw).strip().lower()
    if text in ("true", "1", "yes", "on"):
        return True
    if text in ("false", "0", "no", "off"):
        return False
    log.warning("配置 %s=%r 无法转为布尔，回退默认值 %s", key, raw, default)
    return default


def _sanitize_order(raw, default: list[str]) -> list[str]:
    """清洗卡片顺序：去空、去重、剔除未知品种，并补齐缺失品种。

    旧实现直接 ``saved.split(",")``，如果注册表里存了已下线的品种代码，
    那个卡片就永远不会显示，且用户无从发现。
    """
    if not raw:
        return list(default)
    known = {inst["code"] for inst in INSTRUMENTS}
    seen: set[str] = set()
    order: list[str] = []
    # 品种替换兼容：旧配置里的 COMEX 黄金期货 hf_GC 原位替换为伦敦金现货 hf_XAU，
    # 避免黄金卡片被挪到末尾。
    replaced = {"hf_GC": "hf_XAU"}
    for code in str(raw).split(","):
        code = code.strip()
        code = replaced.get(code, code)
        if not code or code in seen:
            continue
        if code not in known:
            log.warning("配置 price_card_order 含未知品种 %r，已忽略", code)
            continue
        seen.add(code)
        order.append(code)
    # 补齐：新增品种不能因为旧配置而消失
    for inst in INSTRUMENTS:
        if inst["code"] not in seen:
            order.append(inst["code"])
            log.info("配置 price_card_order 缺少品种 %s，已追加到末尾", inst["code"])
    return order


@dataclass
class AppConfig:
    """全部可配置项。字段名即 QSettings 键名。"""

    # 新闻卡片最大数量。旧版默认 1000；配合虚拟列表后这个上限只是"历史保留条数"，
    # 不再等于"同时存在的控件数"，所以可以放心调大。
    max_cards: int = 1000
    # 迷你窗空闲时的透明度。悬停或拿到焦点时一律完全不透明，与本项无关。
    mini_opacity: float = 0.6
    # 新闻抓取间隔（秒）。
    fetch_interval: int = 600
    # 价格请求间隔（秒）。
    price_interval: int = 5
    # 折线图保留的节点数。
    price_node_count: int = 30
    # 价格卡片排列顺序（品种代码列表）。
    price_card_order: list[str] = field(
        default_factory=lambda: [inst["code"] for inst in INSTRUMENTS]
    )
    # 是否只显示焦点快讯（默认开启；可在标题栏/迷你窗一键切换）。
    focus_only: bool = True

    # ── 合法区间（集中定义，设置对话框与读取共用）───────────────── #
    RANGES = {
        "max_cards": (10, 10000),
        "mini_opacity": (0.0, 1.0),
        "fetch_interval": (10, 3600),
        "price_interval": (2, 60),
        "price_node_count": (10, 200),
    }

    @classmethod
    def load(cls) -> "AppConfig":
        """从 QSettings 读取并校验。任何脏值都会被夹回合法区间。"""
        s = QSettings(ORG_NAME, APP_NAME)
        defaults = cls()
        r = cls.RANGES
        return cls(
            max_cards=_clamp_int(
                s.value("max_cards", defaults.max_cards),
                defaults.max_cards, *r["max_cards"], "max_cards",
            ),
            mini_opacity=_clamp_float(
                s.value("mini_opacity", defaults.mini_opacity),
                defaults.mini_opacity, *r["mini_opacity"], "mini_opacity",
            ),
            fetch_interval=_clamp_int(
                s.value("fetch_interval", defaults.fetch_interval),
                defaults.fetch_interval, *r["fetch_interval"], "fetch_interval",
            ),
            price_interval=_clamp_int(
                s.value("price_interval", defaults.price_interval),
                defaults.price_interval, *r["price_interval"], "price_interval",
            ),
            price_node_count=_clamp_int(
                s.value("price_node_count", defaults.price_node_count),
                defaults.price_node_count, *r["price_node_count"], "price_node_count",
            ),
            price_card_order=_sanitize_order(
                s.value("price_card_order", ""), defaults.price_card_order
            ),
            focus_only=_coerce_bool(
                s.value("focus_only", defaults.focus_only), defaults.focus_only, "focus_only"
            ),
        )

    def save(self) -> None:
        s = QSettings(ORG_NAME, APP_NAME)
        s.setValue("max_cards", self.max_cards)
        s.setValue("mini_opacity", self.mini_opacity)
        s.setValue("fetch_interval", self.fetch_interval)
        s.setValue("price_interval", self.price_interval)
        s.setValue("price_node_count", self.price_node_count)
        s.setValue("price_card_order", ",".join(self.price_card_order))
        s.setValue("focus_only", self.focus_only)
        s.sync()

    def replace(self, **kwargs) -> "AppConfig":
        """返回替换若干字段后的新配置（同样过一遍区间校验）。"""
        r = self.RANGES
        data = {
            "max_cards": self.max_cards,
            "mini_opacity": self.mini_opacity,
            "fetch_interval": self.fetch_interval,
            "price_interval": self.price_interval,
            "price_node_count": self.price_node_count,
            "price_card_order": list(self.price_card_order),
            "focus_only": bool(self.focus_only),
        }
        for key, value in kwargs.items():
            if key not in data:
                raise KeyError(f"未知配置项: {key}")
            data[key] = value

        for key in ("max_cards", "fetch_interval", "price_interval", "price_node_count"):
            lo, hi = r[key]
            data[key] = _clamp_int(data[key], getattr(self, key), lo, hi, key)
        lo, hi = r["mini_opacity"]
        data["mini_opacity"] = _clamp_float(
            data["mini_opacity"], self.mini_opacity, lo, hi, "mini_opacity"
        )
        data["price_card_order"] = _sanitize_order(
            ",".join(data["price_card_order"]), self.price_card_order
        )
        data["focus_only"] = _coerce_bool(
            data["focus_only"], self.focus_only, "focus_only"
        )
        return AppConfig(**data)
