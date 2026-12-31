#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""01-7x24h 冒烟测试。

覆盖三层：

1. **纯函数层**（``app.models`` / ``app.config``）——不需要 GUI，可脱离窗口运行；
2. **控件层**（``app.widgets``）——虚拟列表、卡片、价格卡片、图标；
3. **窗口层**（``app.windows``）——主窗口、迷你窗、设置对话框的真实交互。

网络层用假客户端替换，测试完全离线、结果确定，不会因为新浪接口抽风而误报。

运行::

    python gui_smoke_test.py
"""

from __future__ import annotations

import os
import sys
import time
import traceback
from contextlib import ExitStack
from datetime import datetime, timedelta
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from PyQt6.QtCore import QEvent, QObject, QPoint, QRect, Qt, QTimer  # noqa: E402
from PyQt6.QtGui import QContextMenuEvent, QFontMetrics  # noqa: E402
from PyQt6.QtTest import QTest  # noqa: E402
from PyQt6.QtWidgets import QApplication, QWidget  # noqa: E402

import app.config as config_mod  # noqa: E402
import app.net as net_mod  # noqa: E402
import app.workers as workers_mod  # noqa: E402
import xinlang_news_fetcher as mod  # noqa: E402
from app import icons, theme  # noqa: E402
from app.models import (INST_BY_CODE, FeedParseError, INSTRUMENTS,  # noqa: E402
                        normalize_news, parse_feed, parse_hq)
from app.net import NetworkError  # noqa: E402
from app.widgets.news_card import NewsCard, measure_card_height  # noqa: E402
from app.widgets.virtual_list import VirtualNewsList  # noqa: E402

app = QApplication.instance() or QApplication(sys.argv)
# 测试全程使用独立的 QSettings 命名空间，避免污染用户真实的配置注册表
config_mod.ORG_NAME, config_mod.APP_NAME = "AI-Kit-Test", "XinlangNewsTest"
app.setStyle("Fusion")
app.setStyleSheet(theme.build_global_qss())

PASS = 0
FAIL = 0
FAILURES: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    global PASS, FAIL
    if condition:
        PASS += 1
        print(f"  [PASS] {name}")
    else:
        FAIL += 1
        FAILURES.append(name)
        print(f"  [FAIL] {name} — {detail}")


def section(title: str) -> None:
    print(f"\n{title}")


def _raises(fn, exc_type) -> bool:
    """调用 ``fn``，返回它是否抛出了 ``exc_type``。"""
    try:
        fn()
    except exc_type:
        return True
    except Exception:
        return False
    return False


# ════════════════════════════════════════════════════════════════════ #
#  假客户端：让测试完全离线                                          #
# ════════════════════════════════════════════════════════════════════ #
class FakeNewsClient:
    """可控的快讯客户端。``payload`` 为 None 时模拟网络失败。"""

    shared_pages: dict = {}
    shared_page_infos: dict = {}
    last_fetch_args: tuple | None = None

    def __init__(self, *args, **kwargs):
        self.payload: list[dict] = []
        self.error: Exception | None = None
        self.calls = 0

    def fetch(self, page: int = 1, page_size: int = 20) -> list[dict]:
        self.calls += 1
        FakeNewsClient.last_fetch_args = (page, page_size)
        if self.error is not None:
            raise self.error
        return list(self.payload)

    def fetch_page(self, page: int = 1, page_size: int = 50):
        self.calls += 1
        if self.error is not None:
            raise self.error
        if page in FakeNewsClient.shared_pages:
            return (list(FakeNewsClient.shared_pages[page]),
                    dict(FakeNewsClient.shared_page_infos.get(page, {})))
        return list(self.payload), {}

    def close(self) -> None:
        pass


class FakePriceClient:
    def __init__(self, *args, **kwargs):
        self.error: Exception | None = None
        self.calls = 0

    def fetch(self, codes: list[str]) -> dict[str, dict]:
        self.calls += 1
        if self.error is not None:
            raise self.error
        now = datetime.now()
        out: dict[str, dict] = {}
        for idx, inst in enumerate(INSTRUMENTS):
            if inst["code"] not in codes:
                continue
            out[inst["code"]] = {
                "price": 1000.0 + idx * 37.5,
                "change_pct": 1.25 if idx % 2 else -0.83,
                "name": inst["name"],
                "timestamp": now,
            }
        return out

    def close(self) -> None:
        pass


workers_mod.NewsClient = FakeNewsClient
workers_mod.PriceClient = FakePriceClient


def make_news(i: int, repeat: int = 1, images: bool = False,
              html: bool = False) -> dict:
    text = f"央行今日开展逆回购操作，净投放 {i * 10} 亿元，资金面保持合理充裕。" * repeat
    if html:
        text = f"<b>{text}</b>"
    return {
        "id": f"n{i}",
        "time": f"2026-12-23 14:{i % 60:02d}:27",
        "rich_text": text,
        "plain": text,
        "images": ["http://example.com/a.png"] if images else [],
        "source": "新浪7x24财经",
        "tags": ["焦点", "市场"],
        "is_focus": True,
    }


# ════════════════════════════════════════════════════════════════════ #
print("=" * 62)
print("01-7x24h 冒烟测试")
print("=" * 62)

# ── 1. 门面导出 ────────────────────────────────────────────────────── #
section("[1] 入口门面导出")
try:
    missing = [n for n in mod.__all__ if not hasattr(mod, n)]
    check("门面导出齐全", not missing, f"缺失: {missing}")
    check("保留旧类名 NewsFetcherThread", hasattr(mod, "NewsFetcherThread"))
    check("保留旧类名 PriceFetcherThread", hasattr(mod, "PriceFetcherThread"))
    check("保留旧常量 GLOBAL_HOTKEY", mod.GLOBAL_HOTKEY == "shift+space")
    check("保留旧常量 MANUAL_FETCH_MIN_GAP", mod.MANUAL_FETCH_MIN_GAP == 3.0)
    check("QMenu / QMessageBox 可被 patch", hasattr(mod, "QMenu") and hasattr(mod, "QMessageBox"))
except Exception as exc:
    check("门面导出", False, str(exc))
    traceback.print_exc()

# ── 2. 主题 ────────────────────────────────────────────────────────── #
section("[2] 主题令牌与全局样式表")
try:
    qss = theme.build_global_qss()
    check("全局 QSS 非空", len(qss) > 2000, f"len={len(qss)}")
    check("QSS 使用红涨绿跌", theme.UP == "#f04848" and theme.DOWN == "#1fbf75")
    check("price_color 涨→红", theme.price_color(1.0) == theme.UP)
    check("price_color 跌→绿", theme.price_color(-1.0) == theme.DOWN)
    check("price_color 平→灰", theme.price_color(0.0) == theme.FLAT)
    check("price_color None→灰", theme.price_color(None) == theme.FLAT)
    check("QSS 覆盖 NewsCard", "#NewsCard" in qss)
    check("QSS 覆盖 PriceCard", "#PriceCard" in qss)
    check("QSS 覆盖未读态", 'unread="true"' in qss)
    check("QSS 覆盖价格闪烁", 'flash="up"' in qss)
    check("QSS 覆盖焦点标签徽章", '#NewsTag[focusTag="true"]' in qss)
    check("QSS 覆盖焦点切换按钮", "#FocusToggleButton" in qss)
except Exception as exc:
    check("主题", False, str(exc))

# ── 3. 图标 ────────────────────────────────────────────────────────── #
section("[3] 矢量图标")
try:
    names = ["refresh", "search", "trash", "mini", "settings",
             "close", "up", "down", "latest", "chart", "news"]
    ok = True
    for name in names:
        pm = icons.pixmap(name, theme.TEXT_PRIMARY, 16, 2.0)
        if pm.isNull() or pm.width() != 32:
            ok = False
    check("11 个图标在 2x 下渲染正确", ok)
    check("app_icon 可用", not icons.app_icon(64).isNull())
    check("图标结果被缓存", icons.pixmap("refresh") is icons.pixmap("refresh"))
    try:
        icons.pixmap("__nope__")
        check("未知图标名抛错", False, "未抛错")
    except KeyError:
        check("未知图标名抛 KeyError", True)
except Exception as exc:
    check("图标", False, str(exc))

# ── 4. 解析：新闻 ──────────────────────────────────────────────────── #
section("[4] 快讯解析容错")
try:
    payload = {"result": {"data": {"feed": {"list": [
        {"id": "1", "rich_text": "正常快讯", "create_time": "2026-12-23 10:00"},
        {"rich_text": "缺 ID 的快讯", "create_time": "2026-12-23 10:01"},
        {"rich_text": "缺 ID 的另一条", "create_time": "2026-12-23 10:02"},
        {"rich_text": "<b>带标签</b>快讯", "create_time": "2026-12-23 10:03",
         "multimedia": '{"img_url":["http://a.png"]}'},
        {"rich_text": "   "},
        "not-a-dict",
        {"rich_text": "图片为字典", "create_time": "2026-12-23 10:04",
         "multimedia": {"img_url": [{"url": "http://b.png"}]}},
    ]}}}}
    items = parse_feed(payload)
    check("非法条目被丢弃，保留 5 条", len(items) == 5, f"got {len(items)}")
    check("缺 ID 时生成指纹而非空串",
          all(i["id"] for i in items) and len({i["id"] for i in items}) == 5,
          f"ids={[i['id'] for i in items]}")
    check("两条缺 ID 的快讯互不冲突",
          items[1]["id"] != items[2]["id"])
    check("HTML 标签被剥离到 plain",
          items[3]["plain"] == "带标签快讯", f"got {items[3]['plain']!r}")
    check("字符串化 multimedia 解析出图片", items[3]["images"] == ["http://a.png"])
    check("字典形态 img_url 解析出图片", items[4]["images"] == ["http://b.png"])
    check("空正文被丢弃", all(i["rich_text"].strip() for i in items))

    check("feed 缺 list 视为空而非报错", parse_feed({"result": {"data": {"feed": {}}}}) == [])
    for bad, label in (({"nope": 1}, "缺 result"), ({"result": {}}, "缺 data"),
                       ({"result": {"data": {}}}, "缺 feed"),
                       ({"result": {"data": {"feed": {"list": "x"}}}}, "list 非数组"),
                       ([], "顶层非对象")):
        try:
            parse_feed(bad)
            check(f"{label} 抛 FeedParseError", False, "未抛错")
        except FeedParseError:
            check(f"{label} 抛 FeedParseError", True)

    n = normalize_news({"id": "x", "rich_text": "正文", "time": "14:00"})
    check("normalize_news 补齐 8 个键",
          set(n) == {"id", "time", "rich_text", "images", "source", "plain",
                     "tags", "is_focus"}, f"{set(n)}")
    check("normalize_news 拒绝非 dict", normalize_news("x") is None)
    nf = normalize_news({"id": "f1", "rich_text": "焦点正文",
                         "tag": [{"id": "9", "name": "焦点"},
                                 {"id": "1", "name": "国际"}], "is_focus": 0})
    check("tag 含「焦点」时 is_focus=True（无视上游 is_focus=0）",
          nf["is_focus"] is True and nf["tags"] == ["焦点", "国际"], f"{nf}")
    nn = normalize_news({"id": "n1", "rich_text": "普通正文",
                         "tag": [{"id": "2", "name": "公司"}], "top_value": 0})
    check("非焦点 tag 时 is_focus=False", nn["is_focus"] is False and nn["tags"] == ["公司"])
    nd = normalize_news({"id": "d1", "rich_text": "纯文本 tag", "tag": ["宏观", "焦点", "宏观"]})
    check("字符串 tag 去重解析", nd["tags"] == ["宏观", "焦点"] and nd["is_focus"] is True)

    from app.models import parse_feed_page
    p_items, p_info = parse_feed_page({
        "result": {"data": {"feed": {
            "list": [{"id": "p1", "rich_text": "第一页快讯", "create_time": "2026-12-25 10:00:00"}],
            "page_info": {"totalPage": 18, "totalNum": 900},
        }}}
    })
    check("parse_feed_page 返回条目与 page_info",
          len(p_items) == 1 and p_info.get("totalPage") == 18 and p_info.get("totalNum") == 900,
          f"{p_info}")
    check("parse_feed 兼容只返回列表",
          len(parse_feed({"result": {"data": {"feed": {}}}})) == 0)
except Exception as exc:
    check("快讯解析", False, str(exc))
    traceback.print_exc()

# ── 5. 解析：行情 ──────────────────────────────────────────────────── #
section("[5] 行情解析容错（按新浪 hq 真实字段布局）")
try:
    # 以下样本取自 hq.sinajs.cn 的真实返回，字段位置与线上完全一致。
    # 各品类字段布局不同，索引写错会静默算出错误涨跌幅，因此这里逐项锁定。
    text = (
        # s_index: [0]名称 [1]现价 [2]涨跌额 [3]涨跌幅
        'var hq_str_s_sh000001="上证指数,3573.3693,-29.6881,-0.82,3289311,49448800";\n'
        # global: 同 s_index
        'var hq_str_int_nikkei="日经指数,44946.64,-408.35,-0.90";\n'
        # futures / 伦敦金现货 hf_XAU: [0]现价 [7]昨收 [13]名称
        'var hq_str_hf_XAU="3559.48,3543.092,3559.48,3559.68,3572.87,3531.07,'
        '15:52:00,3543.09,3546.57,0,0,0,2026-12-30,伦敦金（现货黄金）";\n'
        # fx: [1]现价 [9]名称
        'var hq_str_fx_susdcny="14:22:02,6.7083000000,6.7085000000,6.7079000000,'
        '57.0000000000,6.7069000000,6.7095000000,6.7038000000,6.7084000000,'
        '在岸人民币,0.0075,0.0005,0.0057";\n'
        'var hq_str_unknown="忽略我";\n'
        'var hq_str_hf_CL="";\n'
        'garbage line\n'
    )
    parsed = parse_hq(text)
    check("解析出 4 个品种", len(parsed) == 4, f"got {sorted(parsed)}")
    check("未知品种被忽略", "unknown" not in parsed)
    check("空数据行被忽略", "hf_CL" not in parsed)

    check("s_index 现价取 [1]", parsed["s_sh000001"]["price"] == 3573.3693,
          f"got {parsed['s_sh000001']['price']}")
    check("s_index 涨跌幅取 [3]", parsed["s_sh000001"]["change_pct"] == -0.82,
          f"got {parsed['s_sh000001']['change_pct']}")
    check("s_index 名称取 [0]", parsed["s_sh000001"]["name"] == "上证指数")

    check("global 现价取 [1]", parsed["int_nikkei"]["price"] == 44946.64)
    check("global 涨跌幅取 [3]", parsed["int_nikkei"]["change_pct"] == -0.90)

    check("futures 现价取 [0]", parsed["hf_XAU"]["price"] == 3559.48,
          f"got {parsed['hf_XAU']['price']}")
    check("futures 名称取 [13]", parsed["hf_XAU"]["name"] == "伦敦金（现货黄金）",
          f"got {parsed['hf_XAU']['name']}")
    expected = (3559.48 - 3543.09) / 3543.09 * 100
    check("futures 涨跌幅由昨收 [7] 自算",
          abs(parsed["hf_XAU"]["change_pct"] - expected) < 1e-6,
          f"got {parsed['hf_XAU']['change_pct']}, 期望 {expected}")
    check("首项品种为伦敦金现货且COMEX黄金已替换",
          INSTRUMENTS[0]["code"] == "hf_XAU" and INSTRUMENTS[0]["name"] == "伦敦金"
          and "hf_GC" not in parsed and "hf_GC" not in INST_BY_CODE)

    check("fx 现价取 [1]", parsed["fx_susdcny"]["price"] == 6.7083,
          f"got {parsed['fx_susdcny']['price']}")
    check("fx 名称取 [9]", parsed["fx_susdcny"]["name"] == "在岸人民币",
          f"got {parsed['fx_susdcny']['name']}")
    check("fx 无涨跌幅字段", parsed["fx_susdcny"]["change_pct"] is None)

    check("0 报价视为无报价",
          parse_hq('var hq_str_hf_XAU="0,0,0,0,0,0,0,0,0,0,0,0,0,0,X";')
          .get("hf_XAU", {}).get("price") is None)
    check("带时间戳", all("timestamp" in v for v in parsed.values()))
except Exception as exc:
    check("行情解析", False, str(exc))
    traceback.print_exc()

# ── 6. 配置校验 ────────────────────────────────────────────────────── #
section("[6] 配置读取与边界校验")
try:
    orig_org, orig_app = config_mod.ORG_NAME, config_mod.APP_NAME
    config_mod.ORG_NAME, config_mod.APP_NAME = "AI-Kit-Test", "XinlangNewsTest"
    try:
        from PyQt6.QtCore import QSettings
        s = QSettings("AI-Kit-Test", "XinlangNewsTest")
        s.clear()
        s.setValue("max_cards", "abc")
        s.setValue("fetch_interval", -5)
        s.setValue("mini_opacity", 9.9)
        s.setValue("price_node_count", 99999)
        s.setValue("price_card_order", "hf_XAU,hf_XAU,__nope__,hf_CL")
        s.sync()
        cfg = config_mod.AppConfig.load()
        check("非数字回退默认值", cfg.max_cards == 1000, f"got {cfg.max_cards}")
        check("负值夹到下界", cfg.fetch_interval == 10, f"got {cfg.fetch_interval}")
        check("超界浮点夹到上界", cfg.mini_opacity == 1.0, f"got {cfg.mini_opacity}")
        check("超大值夹到上界", cfg.price_node_count == 200, f"got {cfg.price_node_count}")
        check("顺序去重", cfg.price_card_order.count("hf_XAU") == 1)
        check("未知品种被剔除", "__nope__" not in cfg.price_card_order)
        # 旧配置里的 hf_GC 原位迁移为 hf_XAU，保持在第 1 位
        s.setValue("price_card_order", "hf_GC,hf_CL,hf_CAD")
        s.sync()
        migrated_order = config_mod.AppConfig.load().price_card_order
        check("旧hf_GC顺序原位迁移为hf_XAU",
              migrated_order[0] == "hf_XAU" and migrated_order[1] == "hf_CL"
              and "hf_GC" not in migrated_order, f"got {migrated_order}")
        check("缺失品种被补齐", len(cfg.price_card_order) == len(INSTRUMENTS),
              f"got {len(cfg.price_card_order)}")
        check("focus_only 默认 True", cfg.focus_only is True)
        cfg.replace(focus_only=False).save()
        check("focus_only=False 持久化可读回", config_mod.AppConfig.load().focus_only is False)
        s.clear()
        s.sync()
    finally:
        config_mod.ORG_NAME, config_mod.APP_NAME = orig_org, orig_app

    base = config_mod.AppConfig()
    check("replace 夹紧越界值", base.replace(max_cards=999999).max_cards == 10000)
    check("replace 拒绝未知键", _raises(lambda: base.replace(nope=1), KeyError))
except Exception as exc:
    check("配置校验", False, str(exc))
    traceback.print_exc()

# ── 7. 线程基础设施 ────────────────────────────────────────────────── #
section("[7] 线程：去重、冷却、失败退避、退出")
try:
    bounded = workers_mod.BoundedIdSet(3)
    for code in "abcde":
        bounded.add(code)
    check("有界集合按 FIFO 淘汰", len(bounded) == 3 and "a" not in bounded and "e" in bounded)
    bounded.add("e")
    check("重复 add 不增长", len(bounded) == 3)

    ft = workers_mod.NewsFetcherThread(fetch_interval=600)
    sample = [make_news(1), make_news(2)]
    check("首次过滤全部为新", len(ft._filter_new(sample)) == 2)
    check("再次过滤为空", len(ft._filter_new(sample)) == 0)
    check("缺 id 的条目被跳过",
          ft._filter_new([{"rich_text": "x", "time": "t"}]) == [])
    ft.reset_seen()
    check("reset_seen 清空去重", len(ft.seen_ids) == 0)
    check("reset_seen 清零冷却", ft._last_fetch_start == 0.0)
    ft.running = False
    check("未运行时拒绝手动抓取", ft.request_fetch_now() is False)

    ft.running = True
    ft._last_fetch_start = 0.0
    check("冷却后可手动抓取", ft.request_fetch_now() is True)
    ft._last_fetch_start = time.time()
    check("冷却期内拒绝手动抓取", ft.request_fetch_now() is False)

    check("无失败时不退避", ft._effective_interval() == 600.0)
    ft._consecutive_failures = 2
    check("失败时指数退避", ft._effective_interval() == 2400.0,
          f"got {ft._effective_interval()}")
    ft._consecutive_failures = 99
    check("退避有上限", ft._effective_interval() == 600.0 * workers_mod.MAX_BACKOFF_FACTOR)

    t0 = time.time()
    ft.stop()
    check("stop() 立即返回（不等满间隔）", time.time() - t0 < 3, f"{time.time() - t0:.1f}s")

    pt = workers_mod.PriceFetcherThread(interval=5)
    pt.set_interval(9)
    check("set_interval 立即生效", pt.interval == 9)
    t0 = time.time()
    pt.stop()
    check("行情线程 stop() 立即返回", time.time() - t0 < 3, f"{time.time() - t0:.1f}s")
except Exception as exc:
    check("线程基础设施", False, str(exc))
    traceback.print_exc()

# ── 8. 卡片高度一致性 ──────────────────────────────────────────────── #
section("[8] 新闻卡片：高度预算与实际一致")
try:
    host = VirtualNewsList()
    host.resize(430, 620)
    width = host._card_width()
    bad = 0
    total = 0
    for i in range(1, 16):
        for repeat in (1, 2, 3, 5):
            for html in (False, True):
                for images in (False, True):
                    item = make_news(i, repeat, images, html)
                    total += 1
                    if measure_card_height(item, width) != NewsCard(item).height_for_width(width):
                        bad += 1
    check(f"{total} 组高度预算与实际逐像素一致", bad == 0, f"{bad} 组不一致")

    card = NewsCard(make_news(1))
    check("卡片含 content_edit", hasattr(card, "content_edit"))
    card.set_highlight(True)
    check("卡片支持 set_highlight", card.is_highlighted() is True)
    card.set_highlight(False)
    check("set_highlight 可取消", card.is_highlighted() is False)
    card.set_unread(True)
    check("卡片支持未读态", card.is_unread() is True)
    check("contains_text 命中正文", card.contains_text("逆回购"))
    check("contains_text 大小写不敏感", card.contains_text("逆回购"))
    check("contains_text 未命中", not card.contains_text("不存在的词"))
    check("空关键字不匹配", not card.contains_text(""))
    check("卡片不持样式表（走全局 QSS）",
          "background-color" not in (card.styleSheet() or ""))
except Exception as exc:
    check("卡片高度", False, str(exc))
    traceback.print_exc()

# ── 9. 虚拟列表 ────────────────────────────────────────────────────── #
section("[9] 虚拟列表：虚拟化 / 顺序 / 不跳位 / 搜索 / 未读")
try:
    vl = VirtualNewsList()
    vl.resize(430, 620)
    vl.show()
    app.processEvents()

    vl.set_items([make_news(i, 2) for i in range(1000)])
    app.processEvents()
    check("1000 条全部载入", vl.count() == 1000)
    check("同时只渲染少量控件", vl.rendered_count() < 60, f"got {vl.rendered_count()}")
    check("顶部卡片已渲染", vl.card_at(0) is not None)
    check("远处卡片未渲染", vl.card_at(900) is None)

    vl.verticalScrollBar().setValue(vl.verticalScrollBar().maximum())
    app.processEvents()
    check("滚到底后末条已渲染", vl.card_at(999) is not None)
    check("滚到底后首条已回收", vl.card_at(0) is None)

    # 顺序：新插入的在最上
    vl.clear()
    app.processEvents()
    vl.set_items([])
    vl.insert_at_top([make_news(i) for i in range(1, 6)])
    app.processEvents()
    check("插入后最新在最上（index 0 = n5）", vl.item(0)["id"] == "n5",
          f"got {vl.item(0)['id']}")
    check("插入后最旧在最后", vl.item(4)["id"] == "n1", f"got {vl.item(4)['id']}")
    check("顶部插入后滚动仍在顶部", vl.verticalScrollBar().value() == 0)

    # 不跳位
    vl.set_items([make_news(i, 2) for i in range(1, 200)])
    app.processEvents()
    vl.verticalScrollBar().setValue(400)
    app.processEvents()
    before = vl._offsets[10] - vl.verticalScrollBar().value()
    vl.insert_at_top([make_news(500 + k, 1) for k in range(4)])
    app.processEvents()
    after = vl._offsets[14] - vl.verticalScrollBar().value()
    check("顶部插入时阅读位置不跳", abs(after - before) <= 1, f"{before} → {after}")

    # 搜索走数据
    hits = vl.find_indices("净投放 10 亿元")
    check("搜索命中未渲染条目", len(hits) > 0, f"got {hits}")
    check("搜索结果按索引升序", hits == sorted(hits))
    check("空关键字返回空", vl.find_indices("") == [])
    check("不存在的关键字返回空", vl.find_indices("__不存在的词__") == [])

    # 未读
    vl.clear()
    vl.set_items([make_news(i) for i in range(1, 4)], unread_ids={"n1", "n2"})
    check("未读计数正确", vl.unread_count() == 2)
    vl.mark_read("n1")
    check("mark_read 递减", vl.unread_count() == 1)
    vl.mark_all_read()
    check("mark_all_read 清零", vl.unread_count() == 0)

    # 去重与裁剪
    vl.clear()
    vl.insert_at_top([make_news(1)])
    vl.insert_at_top([make_news(1)])
    check("重复插入被去重", vl.count() == 1, f"got {vl.count()}")
    # 列表约定 index 0 为最新，因此这里按 100→1 给出
    vl.set_items([make_news(i) for i in range(100, 0, -1)])
    vl.trim_to(10)
    app.processEvents()
    check("trim_to 保留前 N 条", vl.count() == 10)
    check("trim_to 丢弃最旧（保留最新）", vl.item(0)["id"] == "n100",
          f"got {vl.item(0)['id']}")
    check("trim_to 后末条为第 10 新", vl.item(9)["id"] == "n91",
          f"got {vl.item(9)['id']}")

    # 空态
    vl.clear()
    app.processEvents()
    vl.set_empty_text("暂无快讯")
    check("空态提示可见", vl._empty_label.isVisible())

    # 定位
    vl.set_items([make_news(i, 2) for i in range(1, 300)])
    app.processEvents()
    vl.ensure_visible(200)
    app.processEvents()
    check("ensure_visible 滚动到目标", vl.card_at(200) is not None)
    vl.set_active(200, scroll=False)
    check("set_active 记录高亮索引", vl.active_index() == 200)
    vl.set_active(-1)
    check("set_active(-1) 取消高亮", vl.active_index() == -1)
    vl.hide()
except Exception as exc:
    check("虚拟列表", False, str(exc))
    traceback.print_exc()

# ── 10. 价格卡片 ───────────────────────────────────────────────────── #
section("[10] 价格卡片与折线图")
try:
    from app.widgets.price_card import PriceCard, SparklineWidget

    inst = INSTRUMENTS[0]
    card = PriceCard(inst, node_count=30)
    check("初始显示占位", card.lbl_price.text() == "--")

    now = datetime.now()
    card.update_price({"price": 2650.30, "change_pct": 0.85, "timestamp": now})
    check("价格已更新", card.lbl_price.text() == "2650.30", f"got {card.lbl_price.text()}")
    check("涨跌幅为红", theme.UP in card.lbl_change.styleSheet())
    check("涨跌幅带正号", card.lbl_change.text().startswith("+"))
    check("历史记 1 条", len(card.data_history) == 1)

    card.update_price({"price": 2600.00, "change_pct": -1.20, "timestamp": now})
    check("跌幅为绿", theme.DOWN in card.lbl_change.styleSheet())
    check("跌幅不带正号", not card.lbl_change.text().startswith("+"))

    card.update_price({"price": None, "change_pct": None, "timestamp": now})
    check("无报价时保留上一帧", card.lbl_price.text() == "2600.00")

    for i in range(200):
        card.update_price({"price": 2600 + i * 0.1, "change_pct": 0.1,
                           "timestamp": now + timedelta(seconds=i)})
    check("历史有界（不无限增长）",
          len(card.data_history) <= max(120, card.node_count * 2),
          f"got {len(card.data_history)}")
    check("折线点数不超过节点数", len(card.spark.points()) <= card.node_count)

    card.set_node_count(5)
    check("set_node_count 生效", card.node_count == 5)
    check("折线随之截断", len(card.spark.points()) <= 5)

    fx = PriceCard(INSTRUMENTS[5], node_count=30)  # 外汇：无涨跌幅字段
    fx.update_price({"price": 7.1850, "change_pct": None, "timestamp": now})
    fx.update_price({"price": 7.2000, "change_pct": None, "timestamp": now})
    check("外汇按历史首点自算涨跌幅", fx.lbl_change.text() != "--",
          f"got {fx.lbl_change.text()}")

    spark = SparklineWidget()
    spark.set_points([])
    check("空数据不崩溃", True)
    spark.set_points([1.0])
    check("单点数据不崩溃", True)
    spark.set_points([1.0, 1.0])
    check("全等数据不崩溃", True)
except Exception as exc:
    check("价格卡片", False, str(exc))
    traceback.print_exc()

# ── 10b. 折线图停滞提示与点击详情 ─────────────────────────────────── #
section("[10b] 折线图：停滞可视化 / 点击信号 / 价格不变时窗口推进")
try:
    c2 = PriceCard(INSTRUMENTS[0], node_count=10)
    t0 = datetime(2026, 12, 28, 14, 30, 0)
    for i in range(12):
        c2.update_price({"price": 3000.0 + (i % 2), "change_pct": 0.1,
                         "timestamp": t0 + timedelta(seconds=i)})
    _len_before = len(c2.data_history)
    _recv_before = c2.last_received_at
    c2.update_price({"price": 3000.0 + (11 % 2), "change_pct": 0.1,
                     "timestamp": t0 + timedelta(seconds=12)})
    check("价格不变也记录新采样点",
          len(c2.data_history) == _len_before + 1
          and c2.last_received_at >= _recv_before)

    check("折线图接收鼠标事件（可点击）",
          not c2.spark.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents))
    check("折线图为手型指针",
          c2.spark.cursor().shape() == Qt.CursorShape.PointingHandCursor)

    _clicked = []
    _detail = []
    c2.spark.clicked.connect(lambda: _clicked.append(1))
    c2.detail_requested.connect(lambda x: _detail.append(x))
    c2.spark.resize(120, 30)
    QTest.mouseClick(c2.spark, Qt.MouseButton.LeftButton, pos=QPoint(30, 15))
    check("点击折线图发出 clicked 与 detail_requested",
          len(_clicked) == 1 and _detail == [c2],
          f"clicked={len(_clicked)}, detail={len(_detail)}")

    QTest.mousePress(c2.spark, Qt.MouseButton.LeftButton, pos=QPoint(5, 5))
    QTest.mouseMove(c2.spark, pos=QPoint(60, 5))
    QTest.mouseRelease(c2.spark, Qt.MouseButton.LeftButton, pos=QPoint(60, 5))
    check("在折线图上拖动不误触发点击", len(_clicked) == 1,
          f"clicked={len(_clicked)}")

    c2.set_stale(True)
    check("长时间无新报价可标记停滞",
          c2.is_stale and c2.spark.is_stale()
          and c2.property("stale") == "true")
    check("停滞提示含最后更新时间与点击引导",
          "数据停滞" in c2.spark.toolTip()
          and "点击查看详细图表" in c2.spark.toolTip()
          and "14:30:12" in c2.spark.toolTip(),
          c2.spark.toolTip())
    c2.set_stale(False)
    check("新报价到达后停滞态可恢复",
          not c2.is_stale and not c2.spark.is_stale()
          and c2.property("stale") == "")
except Exception as exc:
    check("价格卡片停滞与点击", False, str(exc))
    traceback.print_exc()

# ── 11. 主窗口 ─────────────────────────────────────────────────────── #
section("[11] 主窗口：初始化 / 增删 / 搜索 / 状态 / 抓取")
try:
    mw = mod.MainWindow()
    mw.set_focus_only(True, save=False)  # 测试固定初始筛选态，不受本机用户配置影响
    mw.show()
    app.processEvents()
    mw.fetcher_thread.stop()
    mw.price_fetcher_thread.stop()

    check("MainWindow 创建成功", mw is not None)
    check("迷你窗存在", hasattr(mw, "mini_window"))
    check("虚拟列表存在", hasattr(mw, "news_list"))
    check("标题栏存在", hasattr(mw, "title_bar"))
    mw._set_state("ok", "已更新 12:30:45 · 新增 12 条")
    check("标题栏标题改为「新浪快讯」", mw.title_bar.title_label.text() == "新浪快讯",
          mw.title_bar.title_label.text())
    check("标题栏状态完整显示不截断",
          mw.title_bar.status_label.text() == "已更新 12:30:45 · 新增 12 条"
          and "…" not in mw.title_bar.status_label.text())
    app.processEvents()
    check("状态文字完整露出且不挤压右侧按钮",
          mw.title_bar.status_label.width() >= mw.title_bar.status_label.sizeHint().width() - 2
          and mw.title_bar.btn_close.geometry().right() < mw.title_bar.width(),
          f"status_w={mw.title_bar.status_label.width()} hint={mw.title_bar.status_label.sizeHint().width()} "
          f"close_right={mw.title_bar.btn_close.geometry().right()} bar_w={mw.title_bar.width()}")
    check("状态栏存在", hasattr(mw, "status_bar"))
    check("托盘图标存在", hasattr(mw, "tray_icon"))
    check("迷你窗有 9 张价格卡片", len(mw.mini_window.price_cards) == 9,
          f"got {len(mw.mini_window.price_cards)}")

    mw.clear_all_news(confirm=False)
    app.processEvents()

    # 新增
    mw.add_news([make_news(i, 2, i == 2) for i in range(1, 6)])
    app.processEvents()
    check("主窗口新增 5 条", mw.news_list.count() == 5, f"got {mw.news_list.count()}")
    check("最新在最上", mw.news_list.item(0)["id"] == "n5")
    check("迷你窗历史同步", len(mw.mini_window.news_history) == 5)
    _card0 = mw.news_list.ensure_card(0)
    check("主卡片展示标签徽章且焦点排最前",
          bool(_card0.tag_badges) and _card0.tag_badges[0].text() == "焦点"
          and _card0.tag_badges[0].property("focusTag") == "true",
          f"badges={[(b.text(), b.property('focusTag')) for b in _card0.tag_badges]}")
    check("latest_news 为最新一条", mw.latest_news["id"] == "n5")
    check("状态栏显示未读数", "未读" in mw.status_bar.count_label.text(),
          f"got {mw.status_bar.count_label.text()!r}")

    # 非法输入
    mw.add_news(["not-a-dict", {"rich_text": "   "}, None])
    check("非法条目被忽略", mw.news_list.count() == 5, f"got {mw.news_list.count()}")

    # 搜索
    mw.toggle_search()
    check("搜索条可见", mw.search_widget.isVisible())
    mw.perform_search("逆回购")
    check("搜索有命中", len(mw.search_matches) > 0)
    check("命中计数显示", "/" in mw.lbl_match_count.text(),
          f"got {mw.lbl_match_count.text()!r}")
    mw.search_next()
    check("search_next 前进", mw.current_match_index == 1)
    mw.search_prev()
    check("search_prev 回退", mw.current_match_index == 0)
    mw.perform_search("__不存在的词__")
    check("无匹配时提示", mw.lbl_match_count.text() == "无匹配",
          f"got {mw.lbl_match_count.text()!r}")
    check("无匹配时清空命中表", mw.search_matches == [])
    mw.toggle_search()
    check("关闭搜索后清空状态", mw.search_matches == [] and mw.current_match_index == -1)

    # 失败可见
    mw._on_fetch_failed("快讯请求失败: 连接超时")
    check("失败写入状态栏", "失败" in mw.status_bar.text_label.text(),
          f"got {mw.status_bar.text_label.text()!r}")
    check("失败时状态点为 error", mw.status_bar.dot.property("state") == "error")

    # 手动抓取
    mw._pending_manual_fetch = False
    mw.fetcher_thread.running = True
    mw.fetcher_thread.is_fetching = False
    mw.fetcher_thread._last_fetch_start = 0.0
    check("fetch_news_now 被受理", mw.fetch_news_now() is True)
    check("抓取中按钮置灰", not mw.title_bar.btn_refresh.isEnabled())
    mw._on_fetch_finished(3)
    check("完成后 pending 复位", mw._pending_manual_fetch is False)
    check("完成后按钮恢复", mw.title_bar.btn_refresh.isEnabled())
    import inspect
    check("_set_fetch_buttons_enabled 签名不变",
          list(inspect.signature(mw._set_fetch_buttons_enabled).parameters) == ["enabled"])

    # 清空
    ok = mw.clear_all_news(confirm=False)
    check("clear_all_news 返回 True", ok is True)
    check("列表已清空", mw.news_list.count() == 0)
    check("迷你窗历史已清空", len(mw.mini_window.news_history) == 0)
    check("搜索状态已重置", mw.search_matches == [] and mw.current_match_index == -1)
    check("latest_news 已重置", mw.latest_news is None)
    check("去重表已重置", len(mw.fetcher_thread.seen_ids) == 0)
    check("空态提示可见", mw.news_list._empty_label.isVisible())

    check("无内容时清空返回 False", mw.clear_all_news(confirm=False) is False)

    # 清空后重新抓取仍能显示（回归）
    again = mw.fetcher_thread._filter_new([make_news(1), make_news(2)])
    check("清空后同内容重新视为新", len(again) == 2)
    mw.add_news(again)
    check("清空后新快讯可正常插入", mw.news_list.count() == 2)

    # 键盘
    mw.news_list.set_items([make_news(i, 3) for i in range(1, 60)])
    app.processEvents()
    bar = mw.news_list.verticalScrollBar()
    bar.setValue(0)
    QTest.keyClick(mw, Qt.Key.Key_Down)
    check("↓ 向下滚动", bar.value() > 0)
    QTest.keyClick(mw, Qt.Key.Key_End)
    check("End 跳到底", bar.value() == bar.maximum())
    QTest.keyClick(mw, Qt.Key.Key_Home)
    check("Home 回到顶", bar.value() == 0)

    # 迷你模式
    mw.enter_mini_mode()
    check("进入迷你模式", mw.mini_mode_active is True)
    mw.exit_mini_mode()
    check("退出迷你模式", mw.mini_mode_active is False)
    mw.toggle_mini_mode()
    check("toggle 切到迷你", mw.mini_mode_active is True)
    mw.toggle_mini_mode()
    check("toggle 切回正常", mw.mini_mode_active is False)
except Exception as exc:
    check("主窗口", False, str(exc))
    traceback.print_exc()

# ── 12. 迷你窗 ─────────────────────────────────────────────────────── #
section("[12] 迷你窗：导航 / 视图切换 / 按钮栏 / 菜单 / 键盘")
try:
    mini = mw.mini_window
    mini.news_history = []
    mini.clear_news_history()

    mini.add_news_batch([make_news(i, 2) for i in range(1, 6)])
    check("批量加入 5 条", len(mini.news_history) == 5)
    check("最新在 index 0", mini.news_history[0]["id"] == "n5")
    check("当前显示最新", mini.current_index == 0)
    check("位置指示器最新显示 5/5（越靠后越大）", mini.lbl_position.text() == "5/5",
          f"got {mini.lbl_position.text()!r}")
    check("迷你窗正文上方展示标签徽章",
          bool(mini.current_card.tag_badges)
          and mini.current_card.tag_badges[0].text() == "焦点")

    mini.show_older()
    check("show_older 前进到更早", mini.current_index == 1)
    check("往前翻一条序号减 1 为 4/5", mini.lbl_position.text() == "4/5",
          f"got {mini.lbl_position.text()!r}")
    mini.show_newer()
    check("show_newer 回到更新", mini.current_index == 0)
    mini.show_older()
    mini.show_latest()
    check("show_latest 回到最新", mini.current_index == 0)

    check("已是最新时 ▼ 禁用", not mini.btn_down.isEnabled())
    check("有更早时 ▲ 可用", mini.btn_up.isEnabled())
    for _ in range(10):
        mini.show_older()
    check("到最旧后 ▲ 仍保持可点（再点确认加载更早）",
          mini.btn_up.isEnabled() and mini._has_more_older)
    mini._has_more_older = False
    mini._update_nav_buttons()
    check("已到上游最早分页后 ▲ 才禁用", not mini.btn_up.isEnabled())
    mini._has_more_older = True
    mini._update_nav_buttons()
    check("迷你窗不再提供底部「更早」按钮", not hasattr(mini, "btn_load_older"))

    mini.add_news_batch([make_news(1, 2), make_news(2, 2)])
    check("已存在的条目不重复", len(mini.news_history) == 5)
    check("全部已存在时不重置位置", mini.current_index == 4)

    mini.clear_news_history()
    check("清空后历史为空", len(mini.news_history) == 0)
    check("清空后显示空态", mini.empty_label is not None)
    check("清空后导航全禁用", not mini.btn_up.isEnabled() and not mini.btn_down.isEnabled())
    check("清空后位置显示 0/0", mini.lbl_position.text() == "0/0")

    # 视图切换
    mini.add_news_batch([make_news(1, 2)])
    check("初始为快讯视图", mini.current_view == 0)
    mini.toggle_view()
    check("切到实盘视图", mini.current_view == 1 and mini.stacked.currentIndex() == 1)
    check("按钮文字变为快讯", mini.btn_watch.text() == "快讯")
    check("实盘视图隐藏导航按钮", not mini.btn_up.isVisible())
    mini.toggle_view()
    check("切回快讯视图", mini.current_view == 0 and mini.stacked.currentIndex() == 0)
    check("按钮文字恢复实盘", mini.btn_watch.text() == "实盘")

    # 行情
    mini.update_prices(FakePriceClient().fetch([i["code"] for i in INSTRUMENTS]))
    check("9 张卡片均已更新",
          all(c.lbl_price.text() != "--" for c in mini.price_cards.values()))
    mini.update_prices({})
    check("空行情不崩溃", True)

    # 按钮栏
    bar_widget = mini.btn_fetch.parentWidget()
    lay = bar_widget.layout()
    labels = []
    total = 0
    for i in range(lay.count()):
        item = lay.itemAt(i)
        w = item.widget() if item else None
        if w is None:
            continue
        total += w.sizeHint().width()
        if w is mini.lbl_position:
            continue  # 位置指示器不是按钮，不参与顺序断言
        labels.append(w.property("label") or w.text())
    total += max(0, lay.count() - 1) * lay.spacing()
    check("按钮栏顺序符合设计",
          labels == ["▲", "▼", "最新", "焦点", "刷新", "清空", "实盘"],
          f"got {labels}")
    check("按钮栏不溢出窗口宽度", total <= mini.width() - 10,
          f"需要 {total}px / 可用 {mini.width() - 10}px")

    # 键盘
    mini.current_view = 0
    mini.set_news_history([make_news(i, 2) for i in range(1, 4)])
    mini.current_index = 0
    mini._display_at_index()
    QTest.keyClick(mini, Qt.Key.Key_Up)
    check("按 ↑ 翻到更早一条", mini.current_index == 1, f"got {mini.current_index}")
    QTest.keyClick(mini, Qt.Key.Key_Down)
    check("按 ↓ 翻回更新一条", mini.current_index == 0)
    QTest.keyClick(mini, Qt.Key.Key_Home)
    check("按 Home 回到最新", mini.current_index == 0)

    # 右键菜单
    captured = {}

    def fake_exec(self, *args, **kwargs):
        captured["texts"] = [a.text() for a in self.actions() if a.text()]
        return None

    with patch.object(mod.QMenu, "exec", fake_exec):
        QApplication.sendEvent(mini, QContextMenuEvent(
            QContextMenuEvent.Reason.Mouse, QPoint(5, 5), QPoint(300, 300)))
    texts = captured.get("texts", [])
    check("迷你窗右键含「立即抓取一次」", any("立即抓取" in t for t in texts), f"{texts}")
    check("迷你窗右键含「清空新闻」", any("清空" in t for t in texts), f"{texts}")
    check("迷你窗右键含「正常模式」", any("正常模式" in t for t in texts), f"{texts}")

    # 真实点击按钮
    mw._pending_manual_fetch = False
    mw.fetcher_thread.running = True
    mw.fetcher_thread.is_fetching = False
    mw.fetcher_thread._last_fetch_start = 0.0
    QTest.mouseClick(mini.btn_fetch, Qt.MouseButton.LeftButton)
    check("点击迷你窗「刷新」经信号触发主窗口抓取", mw._pending_manual_fetch is True)
    mw._pending_manual_fetch = False
    mw._set_fetch_buttons_enabled(True)

    with patch.object(mod.QMessageBox, "question",
                      return_value=mod.QMessageBox.StandardButton.Yes):
        mini.add_news_batch([make_news(9, 2)])
        QTest.mouseClick(mini.btn_clear, Qt.MouseButton.LeftButton)
    check("点击迷你窗「清空」两侧同步清空",
          len(mini.news_history) == 0 and mw.news_list.count() == 0,
          f"mini={len(mini.news_history)} main={mw.news_list.count()}")
except Exception as exc:
    check("迷你窗", False, str(exc))
    traceback.print_exc()

# ── 12b. 单一形态：固定高度 / 悬停全实 / 按钮栏悬停展开 ─────────────── #
section("[12b] 单一形态：固定高度 / 平时半透明 / 悬停全实")
try:
    from app.windows import mini_window as mini_mod
    from app.windows import main_window as main_window_mod

    mini = mw.mini_window
    mini.current_view = 0
    mini._hovered = False
    mini.default_opacity = 0.6
    mini.apply_opacity()
    mini.add_news_batch([make_news(1, 2)])

    check("没有隐蔽模式开关", not hasattr(mini, "stealth"))
    check("配置里没有 stealth 字段", not hasattr(config_mod.AppConfig(), "stealth"))
    check("快讯条宽度 380", mini.width() == 380, f"got {mini.width()}")
    check("快讯高度固定",
          mini.height() == mini_mod.NEWS_CONTENT_H + mini_mod.BAR_H,
          f"got {mini.height()}")

    # ── 高度永远一致；正文太长就上下滚动，不截断 ──
    mini.clear_news_history()
    long_news = make_news(2, 14)               # 远超固定高度能放下的长快讯
    mini.add_news_batch([long_news])
    tall = mini.height()
    long_text_ok = mini.current_card.shown_text() == long_news["plain"]
    mini.clear_news_history()
    mini.add_news_batch([make_news(3, 1)])      # 很短的快讯
    short = mini.height()
    check("长短快讯窗口高度一致", tall == short, f"{tall} vs {short}")
    check("短快讯高度等于固定值",
          short == mini_mod.NEWS_CONTENT_H + mini_mod.BAR_H,
          f"got {short}")
    check("短快讯正文完整无截断",
          mini.current_card.shown_text() == mini.current_card.plain_text(),
          f"got {mini.current_card.shown_text()!r}")
    check("长快讯正文同样完整保留（不省略）", long_text_ok is True)

    # 上下滚动：用真实显示的窗口验证（隐藏控件 QTextEdit 不计算文档布局）
    probe_win = mini_mod.MiniNewsWindow(default_opacity=0.6)
    probe_win.add_news_batch([long_news])
    probe_win.show()
    QApplication.processEvents()
    pbar = probe_win.current_card.body_edit.verticalScrollBar()
    pmax = pbar.maximum()
    pbar.setValue(pmax)
    QApplication.processEvents()
    check("长快讯需要上下滚动才能看全",
          probe_win.current_card.needs_vertical_scroll() and pmax > 0)
    check("垂直滚动条范围大于 0 且能滚到底",
          pmax > 0 and pbar.value() == pmax,
          f"{pbar.value()} / {pmax}")
    vw, vh = probe_win.current_card.body_view_size()
    check("正文视口高度在合理范围（约 8 行）",
          100 <= vh <= 150, f"vh={vh}")
    probe_win.close()

    # ── 全选复制 ──
    from PyQt6.QtGui import QKeyEvent
    mini.clear_news_history()
    mini.add_news_batch([long_news])
    mini.current_card.select_all_body()
    QApplication.processEvents()
    sel = mini.current_card.body_edit.textCursor().selectedText().replace("\u2029", "\n")
    check("全选后选区覆盖全部正文",
          "".join(sel.split()) == "".join(long_news["plain"].split()),
          f"got {sel!r}")
    mini.current_card.copy_body()
    check("全选后复制进剪贴板",
          "".join(QApplication.clipboard().text().split())
          == "".join(long_news["plain"].split()),
          f"got {QApplication.clipboard().text()!r}")

    # 悬停但不聚焦正文框时，按 Ctrl+A 也能全选
    cur = mini.current_card.body_edit.textCursor()
    cur.clearSelection()
    mini.current_card.body_edit.setTextCursor(cur)
    ev_a = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_A,
                     Qt.KeyboardModifier.ControlModifier, "a")
    mini.keyPressEvent(ev_a)
    sel_after = mini.current_card.body_edit.textCursor().selectedText()
    check("Ctrl+A 快捷键触发全选",
          ev_a.isAccepted() and len(sel_after) > len(long_news["plain"]) * 0.9,
          f"accepted={ev_a.isAccepted()} 选区长度={len(sel_after)} 期望≈{len(long_news['plain'])}")
    mini._copy_body()
    check("Ctrl+C 快捷键路径可复制全文",
          "".join(QApplication.clipboard().text().split())
          == "".join(long_news["plain"].split()))

    # 正文右键菜单里能找到全选/复制入口（直接调构建方法，不真的弹窗）
    mini.clear_news_history()
    mini.add_news_batch([long_news])
    menu = mini._build_news_menu(with_copy=True)
    labels = [a.text() for a in menu.actions()]
    menu.deleteLater()
    check("正文右键菜单含全选与全选复制",
          any("全选正文" in t for t in labels)
          and any("全选并复制正文" in t for t in labels),
          f"got {labels}")

    # ── 正文框内直接按 Ctrl+C（有焦点场景）──
    be = mini.current_card.body_edit
    # 1) 无选区时按 Ctrl+C 也要复制全文
    cur0 = be.textCursor()
    cur0.clearSelection()
    be.setTextCursor(cur0)
    QApplication.clipboard().setText("SENTINEL")
    ev_c = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_C,
                     Qt.KeyboardModifier.ControlModifier, "c")
    eaten = mini.eventFilter(be, ev_c)
    check("正文框内 Ctrl+C 事件被处理", eaten is True and ev_c.isAccepted())
    check("无选区时 Ctrl+C 复制全文",
          "".join(QApplication.clipboard().text().split())
          == "".join(long_news["plain"].split()),
          f"got {QApplication.clipboard().text()!r}")

    # 2) 有选区时只复制选区
    part = "央行今日开展逆回购操作"
    pos_idx = be.toPlainText().find(part)
    from PyQt6.QtGui import QTextCursor
    cur1 = be.textCursor()
    cur1.setPosition(pos_idx)
    cur1.setPosition(pos_idx + len(part), QTextCursor.MoveMode.KeepAnchor)
    be.setTextCursor(cur1)
    QApplication.clipboard().setText("SENTINEL")
    mini.eventFilter(be, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_C,
                                   Qt.KeyboardModifier.ControlModifier, "c"))
    check("有选区时 Ctrl+C 复制选中部分",
          QApplication.clipboard().text() == part,
          f"got {QApplication.clipboard().text()!r}")

    # ── 选区颜色：亮蓝底 + 白字，palette 里也一致 ──
    from app import theme as theme_mod
    from PyQt6.QtGui import QPalette
    check("QSS 选中色为高亮蓝", theme_mod.SELECTION_BG == "#2f7ef7")
    pal = be.palette()
    hl_active = pal.color(QPalette.ColorGroup.Active, QPalette.ColorRole.Highlight)
    hl_inactive = pal.color(QPalette.ColorGroup.Inactive, QPalette.ColorRole.Highlight)
    txt_hl = pal.color(QPalette.ColorGroup.Active, QPalette.ColorRole.HighlightedText)
    check("palette 中激活/非激活选区底色一致且为亮蓝",
          hl_active.name() == theme_mod.SELECTION_BG
          and hl_inactive.name() == theme_mod.SELECTION_BG,
          f"active={hl_active.name()} inactive={hl_inactive.name()}")
    check("选中文字颜色为白色", txt_hl.name() == "#ffffff", f"got {txt_hl.name()}")

    # ── 文字上只选字不拖窗；正文空白与其他非按钮区域按下即拖 ──
    from PyQt6.QtCore import QPointF
    from PyQt6.QtGui import QMouseEvent

    def _mouse(ev_type, gpos, button=Qt.MouseButton.LeftButton,
               buttons=Qt.MouseButton.LeftButton):
        return QMouseEvent(ev_type, QPointF(gpos), QPointF(gpos), button,
                           buttons, Qt.KeyboardModifier.NoModifier)

    _saved_hist, _saved_idx = mini.news_history, mini.current_index
    mini.set_news_history([{
        "id": "hit-test", "time": "2026-12-25 11:00:00", "plain": "短线快讯。",
        "tags": ["焦点"], "is_focus": True,
    }])
    mini.show()
    app.processEvents()
    vp = mini.current_card.body_edit.viewport()
    _text_local = QPoint(10, 10)       # 第一行文字上
    _blank_local = QPoint(150, 10)     # 第一行行末右侧空白
    _bottom_local = QPoint(150, 80)    # 正文下方空白
    check("文字命中判定准确",
          mini._is_on_text(vp, vp.mapToGlobal(_text_local)) is True
          and mini._is_on_text(vp, vp.mapToGlobal(_blank_local)) is False
          and mini._is_on_text(vp, vp.mapToGlobal(_bottom_local)) is False)

    # 场景 1：文字上长按（含直接触发超时、移动到远处）都不允许拖动窗口
    mini.move(300, 200)
    app.processEvents()
    bpos = vp.mapToGlobal(_text_local)
    press_ev = _mouse(QEvent.Type.MouseButtonPress, bpos)
    check("文字按下事件不被吞（保留选文字能力）",
          mini.eventFilter(vp, press_ev) is False)
    check("文字按下不启动拖窗定时器", not mini._lp_timer.isActive())
    check("文字按下不建立拖窗候选", mini._lp_press_global is None)
    mini._begin_long_press()
    check("文字上即使强制触发长按也不进入拖窗", mini._lp_dragging is False)
    pos_before = mini.pos()
    move_ev = _mouse(QEvent.Type.MouseMove, QPoint(bpos.x() + 60, bpos.y() + 40))
    eaten = mini.eventFilter(vp, move_ev)
    check("文字上长按后移动不拖动窗口", mini.pos() == pos_before,
          f"{pos_before} -> {mini.pos()}")
    check("文字上选字移动不被吞", eaten is False)
    rel_ev = _mouse(QEvent.Type.MouseButtonRelease,
                    QPoint(bpos.x() + 60, bpos.y() + 40),
                    buttons=Qt.MouseButton.NoButton)
    check("文字松开事件不被吞（QTextEdit 能复位按下态）",
          mini.eventFilter(vp, rel_ev) is False)
    check("文字操作后无拖窗残留",
          mini._lp_dragging is False and not mini._lp_timer.isActive())

    # 场景 2：文字上短按划走仍是选文字，窗口不动
    mini.eventFilter(vp, _mouse(QEvent.Type.MouseButtonPress, bpos))
    mini.eventFilter(vp, _mouse(QEvent.Type.MouseMove, QPoint(bpos.x() + 30, bpos.y())))
    check("文字短按划走不拖动也不进拖窗态",
          mini._lp_dragging is False and mini.pos() == pos_before)
    mini.eventFilter(vp, _mouse(QEvent.Type.MouseButtonRelease,
                                QPoint(bpos.x() + 30, bpos.y()),
                                buttons=Qt.MouseButton.NoButton))
    check("文字操作不抓取鼠标也不覆盖光标",
          mini.mouseGrabber() is None and QApplication.overrideCursor() is None)
    be_test = mini.current_card.body_edit
    cur_sel = be_test.textCursor()
    cur_sel.setPosition(0)
    cur_sel.setPosition(max(1, len(be_test.toPlainText())),
                        __import__("PyQt6.QtGui", fromlist=["QTextCursor"]).QTextCursor.MoveMode.KeepAnchor)
    be_test.setTextCursor(cur_sel)
    check("正文选区仍可正常建立", be_test.textCursor().hasSelection(),
          f"text={be_test.toPlainText()!r} sel={be_test.textCursor().selectedText()!r}")

    # 场景 3：正文空白（行末右侧、下方）按下即拖
    for label, local in [("行末右侧空白", _blank_local), ("正文下方空白", _bottom_local)]:
        mini.move(120, 120)
        app.processEvents()
        g = vp.mapToGlobal(local)
        mini.eventFilter(vp, _mouse(QEvent.Type.MouseButtonPress, g))
        mini.eventFilter(vp, _mouse(QEvent.Type.MouseMove, g + QPoint(40, 25)))
        check(label + "按下即拖", mini.pos() == QPoint(160, 145),
              f"{label} got {mini.pos()}")
        mini.eventFilter(vp, _mouse(QEvent.Type.MouseButtonRelease,
                                    g + QPoint(40, 25),
                                    buttons=Qt.MouseButton.NoButton))

    # 场景 4：时间行按下即拖（非正文区域）
    mini.move(120, 120)
    app.processEvents()
    bpos = QPoint(140, 150)
    mini.eventFilter(mini.current_card.time_label,
                     _mouse(QEvent.Type.MouseButtonPress, bpos))
    tp_before = mini.pos()
    mini.eventFilter(mini.current_card.time_label,
                     _mouse(QEvent.Type.MouseMove, QPoint(bpos.x() - 30, bpos.y() + 15)))
    check("时间行上按下即拖窗口", mini.pos() == tp_before + QPoint(-30, 15),
          f"{tp_before} -> {mini.pos()}")
    mini.eventFilter(mini.current_card.time_label,
                     _mouse(QEvent.Type.MouseButtonRelease, bpos,
                            buttons=Qt.MouseButton.NoButton))

    # 场景 5：窗口本体与按钮栏空白处也是按下即拖
    w_before = mini.pos()
    mini.mousePressEvent(_mouse(QEvent.Type.MouseButtonPress, QPoint(10, 10)))
    mini.mouseMoveEvent(_mouse(QEvent.Type.MouseMove, QPoint(25, 20)))
    mini.mouseReleaseEvent(_mouse(QEvent.Type.MouseButtonRelease, QPoint(25, 20),
                                  buttons=Qt.MouseButton.NoButton))
    check("非正文区域按下即拖", mini.pos() == w_before + QPoint(15, 10),
          f"{w_before} -> {mini.pos()}")

    mini.move(120, 120)
    app.processEvents()
    bar_pos = mini.btn_bar.mapToGlobal(QPoint(5, 5))
    mini.eventFilter(mini.btn_bar, _mouse(QEvent.Type.MouseButtonPress, bar_pos))
    mini.eventFilter(mini.btn_bar, _mouse(QEvent.Type.MouseMove, bar_pos + QPoint(20, 15)))
    check("按钮栏空白处按下即拖", mini.pos() == QPoint(140, 135),
          f"got {mini.pos()}")
    mini.eventFilter(mini.btn_bar, _mouse(QEvent.Type.MouseButtonRelease,
                                          bar_pos + QPoint(20, 15),
                                          buttons=Qt.MouseButton.NoButton))
    mini.show()
    app.processEvents()
    check("应用级过滤器在 show 时安装", mini._app_filter_installed is True)
    check("不是 drag source 的外部控件被忽略",
          mini._is_drag_source(mw) is False)

    # ── Win32 原生鼠标兜底：文字上不拖，正文空白与非正文可拖 ──
    import time as _time
    _orig_async = mini_mod.ctypes.windll.user32.GetAsyncKeyState
    _orig_cursor = mini_mod.QCursor.pos
    try:
        mini.move(200, 200)
        app.processEvents()
        _ms = {"down": False, "pos": QPoint(0, 0)}
        mini_mod.ctypes.windll.user32.GetAsyncKeyState = (
            lambda k: 0x8000 if _ms["down"] and k == 0x01 else 0)
        mini_mod.QCursor.pos = staticmethod(lambda: _ms["pos"])

        # 文字上长按不拖
        _p = vp.mapToGlobal(_text_local)
        _ms["pos"] = QPoint(_p)
        _ms["down"] = True
        mini._poll_native_drag()
        mini._lp_started_at = _time.monotonic() - 0.35
        mini._poll_native_drag()
        _ms["pos"] = QPoint(_p + QPoint(40, 25))
        mini._poll_native_drag()
        check("原生轮询下文字上长按也不拖窗",
              mini._lp_dragging is False and mini.pos() == QPoint(200, 200),
              f"got {mini.pos()}")
        _ms["down"] = False
        mini._poll_native_drag()
        check("文字选字松开后标记复位", mini._lp_cancelled is False)

        # 正文空白按下即划走 → 立即拖动
        mini.move(200, 200)
        app.processEvents()
        _p = vp.mapToGlobal(_blank_local)
        _ms["pos"] = QPoint(_p)
        _ms["down"] = True
        mini._poll_native_drag()
        _ms["pos"] = QPoint(_p + QPoint(40, 25))
        mini._poll_native_drag()
        check("原生轮询下正文空白可拖窗",
              mini._lp_dragging is True and mini.pos() == QPoint(240, 225),
              f"got {mini.pos()}")
        _ms["down"] = False
        mini._poll_native_drag()
        check("原生轮询在松开后结束拖动", mini._lp_dragging is False)

        # 实盘横向滚动条（8px 窄条）：按住滚条再手滑偏出，绝不触发窗口拖动
        _saved_view = mini.current_view
        try:
            mini.current_view = 1
            mini.stacked.setCurrentIndex(1)
            mini.show()
            mini.move(200, 200)
            app.processEvents()
            _sb = mini.price_scroll.horizontalScrollBar()
            _sb_tl = _sb.mapToGlobal(QPoint(0, 0))
            _press = QPoint(_sb_tl.x() + 40, _sb_tl.y() - 2)  # 滚条上沿外 2px 保护区
            check("滚条保护区覆盖窄条上沿外2px", mini._over_price_scrollbar(_press))
            _ms["pos"] = QPoint(_press)
            _ms["down"] = True
            mini._poll_native_drag()
            check("按在滚动条保护区不建立拖窗候选",
                  mini._lp_press_global is None and mini._lp_cancelled is True)
            _ms["pos"] = _press + QPoint(60, -10)  # 手滑偏到滚动区背景上
            mini._lp_started_at = _time.monotonic() - 0.4
            mini._poll_native_drag()
            mini._poll_native_drag()
            check("滚条手滑偏出后拖动不移动窗口",
                  mini._lp_dragging is False and mini.pos() == QPoint(200, 200),
                  f"got pos={mini.pos()}")
            _ms["down"] = False
            mini._poll_native_drag()
            check("滚条按下松开后取消标记复位", mini._lp_cancelled is False)
        finally:
            mini._end_long_press()
            mini.current_view = _saved_view
            mini.stacked.setCurrentIndex(_saved_view)
            mini.move(200, 200)
            app.processEvents()
    finally:
        mini_mod.ctypes.windll.user32.GetAsyncKeyState = _orig_async
        mini_mod.QCursor.pos = _orig_cursor
        mini._end_long_press()
        mini.set_news_history(_saved_hist)
        mini.current_index = min(_saved_idx, max(0, len(_saved_hist) - 1))
        mini._display_at_index()
        # 测试把窗口移到 (200,200)，可能正好落在真实光标下触发悬停全实；
        # 复位到隐藏空闲态，避免影响后续透明度断言。
        mini.hide()
        mini._hovered = False
        mini._sync_bar_contents()
        mini.apply_opacity()

    # ── 长按上/下按钮持续连翻，不被拖窗定时器掐断 ──
    import time as _sleep_time
    _old_history, _old_index = mini.news_history, mini.current_index
    try:
        mini.set_news_history([
            {"id": f"auto-{i}", "time": "2026-12-25 10:00:00",
             "plain": f"长按连翻测试快讯第 {i} 条，内容用于验证持续切换。",
             "tags": ["焦点"], "is_focus": True}
            for i in range(30)
        ])
        mini.show()
        app.processEvents()

        def _pump(sec):
            end = _sleep_time.time() + sec
            while _sleep_time.time() < end:
                app.processEvents()
                _sleep_time.sleep(0.01)

        from PyQt6.QtTest import QTest
        btn = mini.btn_up
        QTest.mousePress(btn, Qt.MouseButton.LeftButton)
        _pump(0.35)   # 已超过 300ms 拖窗长按阈值
        check("按住翻页按钮 350ms 不进入拖窗",
              mini._lp_dragging is False and mini._lp_press_global is None,
              f"dragging={mini._lp_dragging} press={mini._lp_press_global}")
        check("按住 350ms 连翻定时器仍存活（未被 _stop_auto 掐断）",
              mini._auto_action == "older"
              and (mini._initial_delay.isActive() or mini._auto_timer.isActive()),
              f"action={mini._auto_action} delay={mini._initial_delay.isActive()} "
              f"repeat={mini._auto_timer.isActive()}")
        _pump(0.9)    # 超过 400ms 初始延迟 + 多个 250ms 连翻周期
        check("长按按钮持续切换多条快讯", mini.current_index >= 3,
              f"index={mini.current_index}")
        QTest.mouseRelease(btn, Qt.MouseButton.LeftButton)
        check("松开按钮后连翻停止", mini._auto_action is None)
        _stopped_index = mini.current_index
        _pump(0.35)
        check("松开后不再继续翻页", mini.current_index == _stopped_index)
    finally:
        mini._stop_auto()
        mini.set_news_history(_old_history)
        mini.current_index = min(_old_index, max(0, len(_old_history) - 1))
        mini._display_at_index()
        mini.hide()
        mini._hovered = False
        mini._sync_bar_contents()
        mini.apply_opacity()

    # ── 透明度：平时半透明，仅鼠标悬停才全实（焦点不影响）──
    check("平时按钮栏内容收起",
          mini.btn_up.isHidden() and mini.btn_fetch.isHidden()
          and mini.top_bar.isHidden())
    check("按钮栏容器始终占位", mini.btn_bar.height() == mini_mod.BAR_H,
          f"got {mini.btn_bar.height()}")
    check("平时按设定透明度", abs(mini.windowOpacity() - 0.6) < 0.01,
          f"got {mini.windowOpacity()}")
    check("平时不是完全隐形", mini.windowOpacity() > 0.3,
          f"got {mini.windowOpacity()}")
    check("平时底板不是全实", mini.root.property("engaged") == "false",
          f"got {mini.root.property('engaged')!r}")

    with patch.object(mini, "isActiveWindow", return_value=True):
        mini.apply_opacity()
        check("有焦点但鼠标不在仍保持透明",
              abs(mini.windowOpacity() - 0.6) < 0.01,
              f"got {mini.windowOpacity()}")
        check("有焦点但鼠标不在底板仍半透明",
              mini.root.property("engaged") == "false",
              f"got {mini.root.property('engaged')!r}")
    with patch.object(mini, "isActiveWindow", return_value=False):
        mini.apply_opacity()
        check("失去焦点维持设定透明度", abs(mini.windowOpacity() - 0.6) < 0.01,
              f"got {mini.windowOpacity()}")
        check("失去焦点底板维持半透明",
              mini.root.property("engaged") == "false",
              f"got {mini.root.property('engaged')!r}")

    mini.default_opacity = 0.0
    mini.apply_opacity()
    check("设为 0 也不会完全隐形",
          abs(mini.windowOpacity() - mini_mod.MIN_IDLE_OPACITY) < 0.01,
          f"got {mini.windowOpacity()}")
    mini.default_opacity = 0.6
    mini.apply_opacity()

    bottom_before = mini.geometry().bottom()
    height_before = mini.height()
    QApplication.sendEvent(mini, QEvent(QEvent.Type.Enter))
    check("悬停后按钮栏浮出", not mini.btn_up.isHidden())
    check("悬停后完全不透明", mini.windowOpacity() == 1.0,
          f"got {mini.windowOpacity()}")
    check("悬停后底板换成纯色", mini.root.property("engaged") == "true",
          f"got {mini.root.property('engaged')!r}")
    check("悬停不改变窗口高度", mini.height() == height_before,
          f"{height_before} -> {mini.height()}")
    check("悬停不移动窗口", mini.geometry().bottom() == bottom_before,
          f"{bottom_before} -> {mini.geometry().bottom()}")

    QApplication.sendEvent(mini, QEvent(QEvent.Type.Leave))
    check("移开后按钮栏再次收起", mini.btn_up.isHidden())
    check("移开后回到设定透明度", abs(mini.windowOpacity() - 0.6) < 0.01,
          f"got {mini.windowOpacity()}")
    check("移开后底板恢复半透明", mini.root.property("engaged") == "false",
          f"got {mini.root.property('engaged')!r}")
    check("移开后高度不变", mini.height() == height_before,
          f"{height_before} -> {mini.height()}")

    # 兜底轮询：事件丢了也能按真实光标位置自愈
    class _FakeCursor:
        def __init__(self, pt):
            self._pt = pt

        def pos(self):
            return self._pt

    mini._hovered = False
    mini.apply_opacity()
    with patch.object(mini, "isVisible", return_value=True), \
            patch.object(mini, "frameGeometry", return_value=QRect(0, 0, 380, 216)), \
            patch.object(mini_mod, "QCursor", _FakeCursor(QPoint(10, 10))):
        mini._poll_hover()
    check("光标在窗内时兜底校正为悬停", mini._hovered is True)
    check("兜底校正后变全实", mini.windowOpacity() == 1.0,
          f"got {mini.windowOpacity()}")
    check("兜底校正后底板全实", mini.root.property("engaged") == "true",
          f"got {mini.root.property('engaged')!r}")
    with patch.object(mini, "isVisible", return_value=True), \
            patch.object(mini, "frameGeometry", return_value=QRect(0, 0, 380, 216)), \
            patch.object(mini_mod, "QCursor", _FakeCursor(QPoint(900, 900))):
        mini._poll_hover()
    check("光标移出后兜底校正为离开", mini._hovered is False)
    check("兜底校正后恢复半透明", abs(mini.windowOpacity() - 0.6) < 0.01,
          f"got {mini.windowOpacity()}")
    # 窗口不可见时轮询必须直接返回，不能把状态改掉
    mini._hovered = True
    with patch.object(mini, "isVisible", return_value=False):
        mini._poll_hover()
    check("窗口不可见时不轮询", mini._hovered is True)
    mini._hovered = False
    mini.apply_opacity()

    # 实盘视图按卡片高度取高，且卡片不能被纵向裁掉
    mini.toggle_view()
    check("实盘视图高度按卡片取",
          mini.height() == mini_mod.PRICE_CONTENT_H + mini_mod.BAR_H,
          f"got {mini.height()}")
    check("实盘视图下翻页按钮不显示", mini.btn_up.isHidden())
    # 实盘：用真实显示的窗口验证卡片不被裁、能横向滚
    pp = mini_mod.MiniNewsWindow(default_opacity=0.6)
    pp.show()
    pp.toggle_view()
    QApplication.processEvents()
    vp_h = pp.price_scroll.viewport().height()
    card_h = next(iter(pp.price_cards.values())).height()
    cm = pp.cards_layout.contentsMargins()
    need_h = card_h + cm.top() + cm.bottom()
    check("实盘卡片高度不被视口裁掉", vp_h >= need_h, f"视口 {vp_h} < 需要 {need_h}")
    check("实盘卡片顶部在视口内可见",
          pp.cards_container.geometry().top() == 0
          or pp.price_scroll.widget() is not None)
    check("实盘横向滚动条常显",
          pp.price_scroll.horizontalScrollBarPolicy()
          == Qt.ScrollBarPolicy.ScrollBarAlwaysOn
          and not pp.price_scroll.horizontalScrollBar().isHidden())
    hbar = pp.price_scroll.horizontalScrollBar()
    check("实盘横向可滚动", hbar.maximum() > 0, f"max={hbar.maximum()}")
    before_x = hbar.value()
    hbar.setValue(min(hbar.maximum(), before_x + 120))
    check("实盘横向滚动条值可移动", hbar.value() != before_x,
          f"{before_x} -> {hbar.value()}")
    pp.close()
    mini.toggle_view()
    check("切回快讯恢复固定高度",
          mini.height() == mini_mod.NEWS_CONTENT_H + mini_mod.BAR_H,
          f"got {mini.height()}")

    # ── 折行工具 ──
    from PyQt6.QtGui import QFont
    f = QFont()
    f.setPixelSize(13)
    check("短文本单行", mini_mod.wrap_text("短消息", f, 300) == ["短消息"])
    long_text = "央行今日开展逆回购操作" * 12
    lines = mini_mod.wrap_text(long_text, f, 200)
    check("wrap_text 不截断", "".join(lines) == long_text, f"got {len(lines)} 行")
    check("wrap_text 每行不超宽",
          all(QFontMetrics(f).horizontalAdvance(line) <= 200 for line in lines),
          f"got {lines!r}")
    check("wrap_text 空文本安全", mini_mod.wrap_text("", f, 200) == [])

    check("时间压成 HH:MM",
          mini_mod.compact_time("2026-12-23 14:32:10") == "14:32",
          f"got {mini_mod.compact_time('2026-12-23 14:32:10')!r}")
    check("无时间不报错", mini_mod.compact_time("") == "")

    # 迷你窗保留时间行，但不再显示来源（"新浪7x24财经"是冗余信息）
    expected_hm = mini_mod.compact_time(mini.current_card.news_data["time"])
    check("迷你窗保留时间行", hasattr(mini.current_card, "time_label"))
    check("时间行显示 HH:MM 时间",
          mini.current_card.time_label.text() == expected_hm and bool(expected_hm),
          f"got {mini.current_card.time_label.text()!r} 期望 {expected_hm!r}")
    check("时间行不显示来源",
          "新浪" not in mini.current_card.time_label.text(),
          f"got {mini.current_card.time_label.text()!r}")
    check("迷你窗高度已下调",
          mini_mod.NEWS_CONTENT_H < 190 and mini.height() < 216,
          f"NEWS_CONTENT_H={mini_mod.NEWS_CONTENT_H} height={mini.height()}")

    # 主窗口：不置顶、平时淡化、仅鼠标悬停才全实
    check("主窗口不强制置顶",
          not (mw.windowFlags() & Qt.WindowType.WindowStaysOnTopHint))
    mw._hovered = False
    with patch.object(mw, "isActiveWindow", return_value=False):
        mw._apply_idle_opacity()
        # Qt 会把窗口透明度量化到 1/255，所以留一点容差
        check("主窗口空闲时淡化",
              abs(mw.windowOpacity() - main_window_mod.IDLE_OPACITY) < 0.01,
              f"got {mw.windowOpacity()}")

        QApplication.sendEvent(mw, QEvent(QEvent.Type.Enter))
        check("主窗口悬停后完全不透明", mw.windowOpacity() == 1.0,
              f"got {mw.windowOpacity()}")
        check("主窗口悬停后标记为已悬停", mw._hovered is True)

        QApplication.sendEvent(mw, QEvent(QEvent.Type.Leave))
        check("主窗口移开后回到淡化",
              abs(mw.windowOpacity() - main_window_mod.IDLE_OPACITY) < 0.01,
              f"got {mw.windowOpacity()}")
        check("主窗口移开后标记清除", mw._hovered is False)

    with patch.object(mw, "isActiveWindow", return_value=True):
        mw._apply_idle_opacity()
        check("主窗口有焦点但鼠标不在仍保持透明",
              abs(mw.windowOpacity() - main_window_mod.IDLE_OPACITY) < 0.01,
              f"got {mw.windowOpacity()}")

    # 主窗口悬停兜底轮询
    mw._hovered = False
    with patch.object(mw, "isActiveWindow", return_value=False), \
            patch.object(mw, "isVisible", return_value=True), \
            patch.object(mw, "frameGeometry", return_value=QRect(0, 0, 430, 640)), \
            patch.object(main_window_mod, "QCursor", _FakeCursor(QPoint(10, 10))):
        mw._poll_hover()
        check("主窗口光标在窗内时兜底校正为悬停", mw._hovered is True)
        check("主窗口兜底校正后全实", mw.windowOpacity() == 1.0,
              f"got {mw.windowOpacity()}")
    with patch.object(mw, "isActiveWindow", return_value=False), \
            patch.object(mw, "isVisible", return_value=True), \
            patch.object(mw, "frameGeometry", return_value=QRect(0, 0, 430, 640)), \
            patch.object(main_window_mod, "QCursor", _FakeCursor(QPoint(900, 900))):
        mw._poll_hover()
        check("主窗口光标移出后兜底校正为离开", mw._hovered is False)
        check("主窗口兜底校正后恢复淡化",
              abs(mw.windowOpacity() - main_window_mod.IDLE_OPACITY) < 0.01,
              f"got {mw.windowOpacity()}")
    mw._hovered = False
    mw._apply_idle_opacity()

    # 正常模式：正文选区高亮 + Ctrl+C 复制选区
    mw.clear_all_news(confirm=False)
    mw.add_news([make_news(7, 2)])
    app.processEvents()
    card0 = mw.news_list.ensure_card(0)
    check("能取到正常模式卡片", card0 is not None)
    from PyQt6.QtGui import QPalette, QTextCursor as _QTC
    cpal = card0.content_edit.palette()
    for grp, gname in ((QPalette.ColorGroup.Active, "Active"),
                       (QPalette.ColorGroup.Inactive, "Inactive")):
        c_hl = cpal.color(grp, QPalette.ColorRole.Highlight)
        check(f"主窗口正文选区底色为亮蓝（{gname} 组）",
              c_hl.name() == theme.SELECTION_BG, f"got {c_hl.name()}")
    check("主窗口正文选中文字为白色",
          cpal.color(QPalette.ColorGroup.Inactive,
                     QPalette.ColorRole.HighlightedText).name() == "#ffffff")
    plain0 = card0.content_edit.toPlainText()
    seg = plain0[:8]
    tc = card0.content_edit.textCursor()
    tc.setPosition(0)
    tc.setPosition(len(seg), _QTC.MoveMode.KeepAnchor)
    card0.content_edit.setTextCursor(tc)
    QApplication.clipboard().setText("SENTINEL")
    ev_cc = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_C,
                      Qt.KeyboardModifier.ControlModifier, "c")
    mw.keyPressEvent(ev_cc)
    check("主窗口 Ctrl+C 复制选中文字",
          QApplication.clipboard().text() == seg,
          f"got {QApplication.clipboard().text()!r}")
except Exception as exc:
    check("单一形态", False, str(exc))
    traceback.print_exc()

# ── 12c. 实盘折线图：点击详情 / 停滞检测 / 拖窗避让 ────────────────── #
section("[12c] 实盘折线图：点击打开详细图表 / 停滞检测 / 拖窗避让")
try:
    from PyQt6.QtCore import QPointF
    from PyQt6.QtGui import QWheelEvent
    from app.windows.price_detail_dialog import PriceDetailDialog

    def _wheel(widget, delta, pos=QPoint(150, 60)):
        ev = QWheelEvent(QPointF(pos), QPointF(widget.mapToGlobal(pos)), QPoint(),
                         QPoint(0, delta), Qt.MouseButton.NoButton,
                         Qt.KeyboardModifier.NoModifier,
                         Qt.ScrollPhase.NoScrollPhase, False)
        QApplication.sendEvent(widget, ev)

    mini = mw.mini_window
    mini.price_interval = 8
    code = INSTRUMENTS[0]["code"]
    pc = mini.price_cards[code]
    ts = datetime(2026, 12, 28, 14, 40, 0)
    for i in range(120):
        mini.update_prices({code: {"price": 3500 + (i % 20) * 0.5,
                                   "change_pct": 0.2,
                                   "timestamp": ts + timedelta(seconds=i)}})

    check("迷你窗识别折线图为点击源", mini._is_spark_source(pc.spark))
    check("折线图判定兼容 QWindow 等非 QWidget 事件源",
          mini._is_spark_source(QObject()) is False)
    pc.spark.resize(120, 30)
    QTest.mousePress(pc.spark, Qt.MouseButton.LeftButton, pos=QPoint(10, 10))
    check("折线图按下不进入拖窗候选",
          mini._lp_press_global is None and not mini._lp_timer.isActive())
    QTest.mouseRelease(pc.spark, Qt.MouseButton.LeftButton, pos=QPoint(10, 10))
    app.processEvents()

    dialog = mini._price_dialogs.get(code)
    check("点击折线图打开详细图表窗口",
          isinstance(dialog, PriceDetailDialog) and dialog.isVisible(),
          f"got {dialog}")
    check("详细图表标题含品种名称",
          INSTRUMENTS[0]["name"] in dialog.windowTitle(),
          dialog.windowTitle())
    check("标题不显示上游代码",
          dialog.lbl_title.text() == INSTRUMENTS[0]["name"]
          and code not in dialog.lbl_title.text(),
          dialog.lbl_title.text())
    check("详情窗口无底部小字描述",
          not [w for w in dialog.findChildren(QWidget)
               if w.objectName() == "PriceDetailHint"])
    check("详细图表统计含采样与最后更新时间",
          "采样" in dialog.lbl_stats.text() and "最后更新" in dialog.lbl_stats.text(),
          dialog.lbl_stats.text())
    check("详细图表可正常绘制", not dialog.chart.grab().isNull())
    check("详情窗口紧凑不显眼",
          dialog.width() <= 460 and dialog.height() <= 280
          and not (dialog.windowFlags() & Qt.WindowType.WindowCloseButtonHint)
          and bool(dialog.windowFlags() & Qt.WindowType.FramelessWindowHint),
          f"{dialog.width()}x{dialog.height()} flags={dialog.windowFlags()}")
    check("详情窗口无图标按钮",
          not [w for w in dialog.findChildren(QWidget)
               if w.objectName() == "IconButton"],
          "detail dialog contains icon buttons")
    check("详情窗口无关闭按钮",
          not [w for w in dialog.findChildren(QWidget)
               if w.objectName() == "PriceDetailClose"])

    # 暂停自动关闭轮询，稳定验证内容、图表平移与状态刷新
    with patch.object(dialog, "_poll_hover", lambda: None):
        _pos_before = dialog.pos()
        QTest.mousePress(dialog.chart, Qt.MouseButton.LeftButton, pos=QPoint(100, 60))
        check("按住图表进入平移态", dialog.chart._panning)
        QTest.mouseMove(dialog.chart, pos=QPoint(220, 60))
        check("拖动只平移图表内容，窗口不动",
              dialog.pos() == _pos_before
              and 0 < dialog.chart._pan_offset < 60,
              f"pos={dialog.pos()} before={_pos_before} pan={dialog.chart._pan_offset}")
        QTest.mouseRelease(dialog.chart, Qt.MouseButton.LeftButton,
                           pos=QPoint(220, 60))
        check("松开后平移态复位", not dialog.chart._panning)

        _points_before = dialog.chart._visible_points
        _wheel(dialog.chart, 120)
        check("滚轮向上放大图表（可见点数减少）",
              dialog.chart._visible_points < _points_before
              and dialog.isVisible(),
              f"{_points_before} -> {dialog.chart._visible_points}")
        _wheel(dialog.chart, -120)
        check("滚轮向下缩小图表（可见点数恢复）",
              dialog.chart._visible_points == _points_before,
              f"{dialog.chart._visible_points} vs {_points_before}")

        # 十字线滑动时右上角价格与涨跌幅跟随选中点位，移出绘图区恢复最新价
        from PyQt6.QtGui import QMouseEvent as _QMouseEvent
        from app.windows.price_detail_dialog import PAD_L, PAD_R as _PAD_R
        _dec = dialog.card.inst.get("decimals", 2)
        _ch = dialog.chart
        _pw = _ch.width() - PAD_L - _PAD_R

        def _hover_at(x: int) -> None:
            ev = _QMouseEvent(QEvent.Type.MouseMove, QPointF(x, 60),
                              QPointF(_ch.mapToGlobal(QPoint(x, 60))),
                              Qt.MouseButton.NoButton, Qt.MouseButton.NoButton,
                              Qt.KeyboardModifier.NoModifier)
            QApplication.sendEvent(_ch, ev)

        for _frac in (0.2, 0.65):
            _hx = int(PAD_L + _pw * _frac)
            _hover_at(_hx)
            app.processEvents()
            _pt = _ch.hovered_point()
            check(f"悬停点非空(frac={_frac})", _pt is not None)
            if _pt is not None:
                _exp_chg = (f"{_pt[2]:+.{2}f}%" if _pt[2] and _pt[2] > 0
                            else (f"{_pt[2]:.2f}%" if _pt[2] is not None else "--"))
                check(f"右上角价格/涨跌幅跟随悬停点(frac={_frac})",
                      dialog.lbl_price.text() == f"{_pt[1]:.{_dec}f}"
                      and dialog.lbl_change.text() == _exp_chg,
                      f"got {dialog.lbl_price.text()} {dialog.lbl_change.text()} "
                      f"expect {_pt[1]:.{_dec}f} {_exp_chg}")
        # 移出绘图区左边界（仍在图表控件内）恢复最新价
        _hover_at(2)
        app.processEvents()
        check("十字线离开绘图区后恢复最新价",
              dialog.lbl_price.text() == f"{dialog.card._last_price:.{_dec}f}")

        # 真实场景回归：只有 28 个采样点时，默认一屏放得下，缩放后仍可拖动平移
        short_code = INSTRUMENTS[1]["code"]
        short_card = mini.price_cards[short_code]
        for i in range(28):
            mini.update_prices({short_code: {"price": 3600 + i * 0.3,
                                             "change_pct": 0.1,
                                             "timestamp": ts + timedelta(seconds=i)}})
        short_card.spark.resize(120, 30)
        QTest.mousePress(short_card.spark, Qt.MouseButton.LeftButton, pos=QPoint(10, 10))
        QTest.mouseRelease(short_card.spark, Qt.MouseButton.LeftButton, pos=QPoint(10, 10))
        app.processEvents()
        short_dialog = mini._price_dialogs.get(short_code)
        check("少量采样点时也能打开详情图",
              isinstance(short_dialog, PriceDetailDialog) and short_dialog.isVisible())
        _short_pos = short_dialog.pos()
        _wheel(short_dialog.chart, 120)
        check("少量采样点滚轮放大后进入可平移区间",
              short_dialog.chart._visible_points < 28
              and short_dialog.chart._pan_offset > 0,
              f"visible={short_dialog.chart._visible_points} "
              f"offset={short_dialog.chart._pan_offset}")
        QTest.mousePress(short_dialog.chart, Qt.MouseButton.LeftButton, pos=QPoint(100, 60))
        QTest.mouseMove(short_dialog.chart, pos=QPoint(220, 60))
        check("少量采样点放大后拖动可平移且窗口不动",
              short_dialog.pos() == _short_pos
              and short_dialog.chart._pan_offset < 28 - short_dialog.chart._visible_points,
              f"pos={short_dialog.pos()} offset={short_dialog.chart._pan_offset}")
        QTest.mouseRelease(short_dialog.chart, Qt.MouseButton.LeftButton,
                           pos=QPoint(220, 60))
        short_dialog.close()
        app.processEvents()

        # 原生轮询回归：详情浮层盖在迷你窗上方时，拖动图表不能带动迷你窗
        mini.show()
        mini.move(dialog.frameGeometry().center() - QPoint(50, 40))
        app.processEvents()
        _orig_async = mini_mod.ctypes.windll.user32.GetAsyncKeyState
        _orig_cursor = mini_mod.QCursor.pos
        try:
            _ms = {"down": True, "pos": dialog.chart.mapToGlobal(QPoint(120, 60))}
            mini_mod.ctypes.windll.user32.GetAsyncKeyState = (
                lambda k: 0x8000 if _ms["down"] and k == 0x01 else 0)
            mini_mod.QCursor.pos = staticmethod(lambda: _ms["pos"])
            _mini_pos_before = mini.pos()
            mini._poll_native_drag()
            _ms["pos"] = _ms["pos"] + QPoint(60, 30)
            mini._poll_native_drag()
            check("拖动详情图时迷你窗不跟着移动",
                  mini.pos() == _mini_pos_before and not mini._lp_dragging,
                  f"mini={mini.pos()} before={_mini_pos_before} "
                  f"detail={dialog.frameGeometry()} cursor={_ms['pos']}")
        finally:
            mini_mod.ctypes.windll.user32.GetAsyncKeyState = _orig_async
            mini_mod.QCursor.pos = _orig_cursor
            mini._end_long_press()

        _dlg_id = id(dialog)
        mini._open_price_detail(pc)
        check("重复点击复用同一详情窗口",
              id(mini._price_dialogs.get(code)) == _dlg_id)

        pc.last_received_at -= 100
        mini._refresh_price_staleness()
        dialog.refresh()
        check("超过阈值无新报价标记停滞",
              pc.is_stale and dialog.chart._stale
              and "数据停滞" in dialog.lbl_stats.text(),
              dialog.lbl_stats.text())

        mini.update_prices({code: {"price": 3510.0, "change_pct": 0.35,
                                   "timestamp": ts + timedelta(seconds=60)}})
        dialog.refresh()
        check("新报价到达后停滞态与详情同步恢复",
              not pc.is_stale and not dialog.chart._stale
              and "实时" in dialog.lbl_stats.text(),
              dialog.lbl_stats.text())

    # 鼠标在组件上保持可见，移出即自动关闭，且不改变原视图状态
    mini_state_before = (mini.isVisible(), mini.current_view)
    dialog._shown_at = time.monotonic() - 1
    with patch("app.windows.price_detail_dialog.QCursor.pos",
               return_value=dialog.frameGeometry().center()):
        dialog._poll_hover()
        check("鼠标在组件上时保持可见", dialog.isVisible())
    with patch("app.windows.price_detail_dialog.QCursor.pos",
               return_value=QPoint(0, 0)):
        dialog._poll_hover()
        check("鼠标移出组件后自动关闭", not dialog.isVisible(),
              f"frame={dialog.frameGeometry()} panning={dialog.chart._panning}")
    check("收起详情不改变原视图状态",
          (mini.isVisible(), mini.current_view) == mini_state_before,
          f"before={mini_state_before}, after={(mini.isVisible(), mini.current_view)}")
    dialog.close()
    app.processEvents()
except Exception as exc:
    check("实盘折线图详情", False, str(exc))
    traceback.print_exc()

# ── 13. 设置对话框 ─────────────────────────────────────────────────── #
section("[13] 设置对话框")
try:
    dlg = mod.SettingsDialog(mw, config=config_mod.AppConfig(focus_only=True))
    check("对话框创建成功", dlg is not None)
    check("设置窗口足够宽（默认 >= 620）", dlg.width() >= 620, f"got {dlg.width()}")
    check("设置窗口无原生标题栏（无左上角图标）",
          bool(dlg.windowFlags() & Qt.WindowType.FramelessWindowHint))
    check("设置窗口有自绘关闭按钮", hasattr(dlg, "btn_close"))
    dlg.show()
    app.processEvents()
    from PyQt6.QtWidgets import QLabel as _QLabel
    hints = [h for h in dlg.findChildren(_QLabel)
             if h.objectName() == "SettingsHint" and not h.wordWrap()]
    check("所有单行说明文字完整显示不被裁",
          bool(hints) and all(h.width() >= h.sizeHint().width() for h in hints),
          [(h.text()[:16], h.width(), h.sizeHint().width()) for h in hints])
    # 自绘头部可拖动（局部坐标与全局坐标保持一致的位移）
    dlg.move(200, 150)
    app.processEvents()
    dlg.mousePressEvent(_mouse(QEvent.Type.MouseButtonPress, QPoint(20, 10)))
    dlg.mouseMoveEvent(_mouse(QEvent.Type.MouseMove, QPoint(50, 30)))
    dlg.mouseReleaseEvent(_mouse(QEvent.Type.MouseButtonRelease, QPoint(50, 30),
                                 buttons=Qt.MouseButton.NoButton))
    check("设置窗口头部可拖动", dlg.pos() == QPoint(230, 170), f"got {dlg.pos()}")
    for attr in ("spin_max_cards", "spin_opacity", "spin_interval",
                 "spin_price_interval", "spin_price_nodes", "list_order"):
        check(f"存在 {attr}", hasattr(dlg, attr))
    check("顺序列表含 9 项", dlg.list_order.count() == 9, f"got {dlg.list_order.count()}")

    dlg.list_order.setCurrentRow(1)
    dlg._move_card_item(-1)
    check("上移生效", dlg.list_order.currentRow() == 0)
    dlg._move_card_item(-1)
    check("已在顶部时不再上移", dlg.list_order.currentRow() == 0)
    dlg._move_card_item(1)
    check("下移生效", dlg.list_order.currentRow() == 1)

    dlg.spin_max_cards.setValue(2000)
    dlg.spin_interval.setValue(120)
    dlg.spin_price_interval.setValue(8)
    dlg.spin_price_nodes.setValue(45)
    dlg.spin_opacity.setValue(0.5)
    cfg = dlg.collected_config()
    check("收集到新配置", cfg.max_cards == 2000 and cfg.fetch_interval == 120)
    check("盯盘配置正确", cfg.price_interval == 8 and cfg.price_node_count == 45)
    check("透明度正确", cfg.mini_opacity == 0.5)
    check("顺序为 9 项", len(cfg.price_card_order) == 9)

    applied = dlg.apply_settings()
    check("apply_settings 返回配置", applied.max_cards == 2000)
    check("主窗口 max_cards 已更新", mw.max_cards == 2000)
    check("抓取间隔已下发到线程", mw.fetcher_thread.fetch_interval == 120)
    check("行情间隔已下发到线程", mw.price_fetcher_thread.interval == 8)
    check("迷你窗节点数已更新", mw.mini_window.price_node_count == 45)
    check("迷你窗透明度已更新", mw.mini_window.default_opacity == 0.5)
    check("迷你窗 max_cards 随设置同步为 2000", mw.mini_window.max_cards == 2000)

    # 回归：max_cards=2000 时迷你窗不再被硬编码 1000 截断，位置分母可超过 1000
    _mw = mw.mini_window
    _saved_all, _saved_focus = list(_mw.all_news_history), _mw.focus_only
    _saved_idx = _mw.current_index
    try:
        _mw.set_focus_only(False)
        _mw.set_max_cards(2000)
        _mw.set_news_history([])
        _bulk = [{"id": f"mc-{i}", "time": f"2026-12-29 00:{i % 60:02d}:{i % 60:02d}",
                  "plain": f"历史{i}", "tags": [], "is_focus": False}
                 for i in range(1500)]
        _mw.add_news_batch(_bulk)
        check("max_cards=2000 时迷你窗可保留超过 1000 条历史",
              len(_mw.all_news_history) == 1500 and len(_mw.news_history) == 1500,
              f"got {len(_mw.all_news_history)}")
        check("位置指示分母按实际历史显示而非封顶 1000",
              _mw.lbl_position.text().endswith("/1500"),
              f"got {_mw.lbl_position.text()}")
        _mw.set_max_cards(1000)
        check("上限调回 1000 后迷你窗按新上限裁剪",
              len(_mw.all_news_history) == 1000 and _mw.max_cards == 1000)
    finally:
        _mw.set_focus_only(_saved_focus)
        _mw.set_max_cards(2000)
        _mw.set_news_history(_saved_all)
        _mw.current_index = min(_saved_idx, max(0, len(_mw.news_history) - 1))
        if _mw.news_history:
            _mw._display_at_index()
        else:
            _mw._clear_card_area()
            _mw._show_empty_placeholder()
            _mw._update_nav_buttons()

    from PyQt6.QtCore import QSettings
    saved = QSettings(config_mod.ORG_NAME, config_mod.APP_NAME)
    check("配置已持久化", saved.value("max_cards", type=int) == 2000)
    check("设置窗口含「只显示焦点快讯」勾选框且默认勾选",
          hasattr(dlg, "check_focus_only") and dlg.check_focus_only.isChecked())
    saved.setValue("max_cards", 1000)
    saved.setValue("mini_opacity", 0.0)
    saved.setValue("fetch_interval", 600)
    saved.setValue("price_interval", 5)
    saved.setValue("price_node_count", 30)
    saved.sync()
    dlg.close()
    dlg.deleteLater()
    app.processEvents()
except Exception as exc:
    check("设置对话框", False, str(exc))
    traceback.print_exc()

# ── 14. 主窗口右键菜单（真实弹窗 + 真实点击）────────────────────────── #
section("[14] 主窗口右键菜单（真实 popup + QTest 点击）")
try:
    mw.clear_all_news(confirm=False)
    mw.add_news([make_news(1, 2, images=True)])
    app.processEvents()

    shown = {}

    def popup_instead_of_exec(self, *args, **kwargs):
        pos = args[0] if args else QPoint(200, 200)
        self.popup(pos)
        shown["menu"] = self
        return None

    with ExitStack() as stack:
        stack.enter_context(patch.object(mod.QMenu, "exec", popup_instead_of_exec))
        stack.enter_context(patch.object(mod.QMessageBox, "question",
                                          return_value=mod.QMessageBox.StandardButton.Yes))

        card = mw.news_list.ensure_card(0)
        QApplication.sendEvent(card, QContextMenuEvent(
            QContextMenuEvent.Reason.Mouse, QPoint(5, 5),
            card.mapToGlobal(QPoint(5, 5))))
        QTest.qWait(60)

        menu = shown.get("menu")
        check("卡片右键真的弹出菜单", menu is not None and menu.isVisible())
        texts = [a.text() for a in menu.actions() if a.text()]
        check("菜单含「立即抓取一次」", any("立即抓取" in t for t in texts), f"{texts}")
        check("菜单含「清空全部新闻」", any("清空" in t for t in texts), f"{texts}")
        check("菜单含「复制整条快讯」", any("复制整条" in t for t in texts), f"{texts}")
        check("有图片时含「在浏览器查看图片」", any("查看图片" in t for t in texts), f"{texts}")

        act = next((a for a in menu.actions() if "清空" in a.text()), None)
        rect = menu.actionGeometry(act)
        check("菜单项有可点击区域", rect.isValid() and not rect.isEmpty())
        QTest.mouseClick(menu, Qt.MouseButton.LeftButton, pos=rect.center())
        QTest.qWait(60)
        check("真实点击菜单项后列表清空", mw.news_list.count() == 0,
              f"got {mw.news_list.count()}")
        check("点击后菜单自动收起", not menu.isVisible())
except Exception as exc:
    check("主窗口右键菜单", False, str(exc))
    traceback.print_exc()

# ── 15. 清空确认框（真实弹窗 + 真实点击「是」）──────────────────────── #
section("[15] 清空确认框（真实弹窗 + 真实点击）")
try:
    mw.clear_all_news(confirm=False)
    mw.add_news([make_news(1, 2)])
    app.processEvents()

    state = {"clicked": False, "attempts": 0}

    def click_yes():
        state["attempts"] += 1
        for w in QApplication.topLevelWidgets():
            if isinstance(w, mod.QMessageBox) and w.isVisible():
                yes = w.button(mod.QMessageBox.StandardButton.Yes)
                if yes is not None:
                    QTest.mouseClick(yes, Qt.MouseButton.LeftButton)
                    state["clicked"] = True
                    return
        if state["attempts"] < 300:
            QTimer.singleShot(100, click_yes)

    def force_close():
        for w in QApplication.topLevelWidgets():
            if isinstance(w, mod.QMessageBox) and w.isVisible():
                w.reject()

    QTimer.singleShot(200, click_yes)
    QTimer.singleShot(30000, force_close)
    diag = (f"列表数={mw.news_list.count()} 历史数={len(mw.mini_window.news_history)} "
            f"mini_mode_active={mw.mini_mode_active}")
    ok = mw.clear_all_news(confirm=True)
    check("确认框被真实点击「是」", state["clicked"] is True,
          f"attempts={state['attempts']} ok={ok} {diag}")
    check("点「是」后执行清空", ok is True and mw.news_list.count() == 0)
except Exception as exc:
    check("清空确认框", False, str(exc))
    traceback.print_exc()

# ── 15b. 标签与焦点筛选：默认仅焦点 / 快速切换 / 同步与持久化 ────────── #
section("[15b] 标签展示与焦点快讯筛选")
from PyQt6.QtCore import QSettings as _QS  # noqa: E402
_qs_focus = _QS(config_mod.ORG_NAME, config_mod.APP_NAME)
_orig_focus_setting = _qs_focus.value("focus_only", True)
try:
    from PyQt6.QtCore import QSettings as _QSLocal
    mw.clear_all_news(confirm=False)
    mw.set_focus_only(True, save=False)
    mixed = []
    for i in range(1, 11):
        raw = make_news(i, 1)
        if i % 5 == 0:  # i=5,10 为焦点
            raw = dict(raw, tags=["焦点", "宏观"], is_focus=True)
        else:
            raw = dict(raw, tags=["国际", "市场"], is_focus=False)
        mixed.append(raw)
    mw.add_news(mixed)  # 旧→新
    app.processEvents()
    check("默认只显示焦点快讯（10 条里只有 2 条焦点）",
          mw.focus_only is True and mw.news_list.count() == 2,
          f"count={mw.news_list.count()}")
    check("焦点列表全是 is_focus=True",
          all(n["is_focus"] for n in mw.news_list.items()))
    check("主窗口全量历史保留全部 10 条", len(mw.all_news_history) == 10)
    check("迷你窗默认也只保留焦点历史",
          len(mw.mini_window.news_history) == 2
          and all(n["is_focus"] for n in mw.mini_window.news_history),
          f"mini={len(mw.mini_window.news_history)}")
    check("标题栏焦点开关处于选中态", mw.title_bar.btn_focus.isChecked())

    # 快速切换：主窗口按钮
    QTest.mouseClick(mw.title_bar.btn_focus, Qt.MouseButton.LeftButton)
    app.processEvents()
    check("点击标题栏按钮切到全部（10 条都出来）",
          mw.focus_only is False and mw.news_list.count() == 10,
          f"got focus_only={mw.focus_only} count={mw.news_list.count()}")
    check("切到全部后按钮取消选中且文案变「全部」",
          not mw.title_bar.btn_focus.isChecked() and mw.title_bar.btn_focus.text() == "全部")
    check("切到全部后配置已持久化",
          _QS(config_mod.ORG_NAME, config_mod.APP_NAME).value("focus_only", type=bool) is False)
    check("切到全部后迷你窗同步为 10 条", len(mw.mini_window.news_history) == 10)

    # 快速切换：迷你窗按钮（切回仅焦点）
    mini._hovered = True
    mini._sync_bar_contents()
    check("迷你窗按钮栏有「焦点/全部」开关且可见",
          not mini.btn_focus.isHidden() and mini.btn_focus.text() == "全部",
          f"hidden={mini.btn_focus.isHidden()} text={mini.btn_focus.text()!r}")
    QTest.mouseClick(mini.btn_focus, Qt.MouseButton.LeftButton)
    app.processEvents()
    check("点击迷你窗「全部」切回仅焦点（主列表与迷你窗同步变 2 条）",
          mw.focus_only is True and mw.news_list.count() == 2
          and len(mini.news_history) == 2)

    # 位置指示：最旧一条应为 1/2，最新为 2/2
    mini.show_older()
    check("最旧一条位置指示为 1/2（越靠后越大）",
          mini.lbl_position.text() == "1/2", f"got {mini.lbl_position.text()!r}")

    # 仅焦点模式下新来非焦点快讯不应打断当前浏览
    _before_idx = mini.current_index
    nonfocus_new = dict(make_news(99), id="nf-new", tags=["公司"], is_focus=False)
    mw.add_news([nonfocus_new])
    check("仅焦点模式下新来非焦点快讯不进列表也不重置迷你窗位置",
          mw.news_list.count() == 2 and mini.current_index == _before_idx
          and len(mw.all_news_history) == 11)

    # 右键菜单含焦点切换入口
    _cap = {}

    def _fake_exec2(self, *args, **kwargs):
        _cap["texts"] = [a.text() for a in self.actions() if a.text()]
        return None

    with patch.object(mod.QMenu, "exec", _fake_exec2):
        QApplication.sendEvent(mini, QContextMenuEvent(
            QContextMenuEvent.Reason.Mouse, QPoint(5, 5), QPoint(300, 300)))
    check("迷你窗右键菜单含「显示全部快讯」",
          any("显示全部快讯" in t for t in _cap.get("texts", [])),
          f"{_cap.get('texts')}")

    mw.clear_all_news(confirm=False)
finally:
    _qs_focus.setValue("focus_only", _orig_focus_setting)
    _qs_focus.sync()

# ── 15c. 每轮拉 50 条 + 手动点击「加载更早」分页 ────────────────────── #
section("[15c] 默认 50 条抓取与手动点击「加载更早」分页")
try:
    from app.net import DEFAULT_PAGE_SIZE
    from app.workers import OlderNewsLoaderThread

    check("默认抓取单页条数为 50", DEFAULT_PAGE_SIZE == 50)

    # NewsClient.fetch 默认 URL 带 page_size=50，fetch_page 返回 page_info
    _captured_urls = []

    class _FakeResp:
        status_code = 200

        def json(self):
            return {"result": {"data": {"feed": {
                "list": [{"id": "u1", "rich_text": "URL测试",
                          "create_time": "2026-12-25 10:00:00"}],
                "page_info": {"totalPage": 7, "totalNum": 330},
            }}}}

    class _FakeSession:
        def get(self, url, timeout=None):
            _captured_urls.append(url)
            return _FakeResp()

    nc = net_mod.NewsClient(session=_FakeSession())
    _items1 = nc.fetch()
    _items2, _pinfo2 = nc.fetch_page(page=3)
    check("NewsClient.fetch 默认请求 page_size=50",
          "page_size=50" in _captured_urls[0], _captured_urls[0])
    check("fetch_page 指定页码并返回分页信息",
          "page=3" in _captured_urls[1] and _pinfo2.get("totalPage") == 7,
          f"{_captured_urls[1]} {_pinfo2}")

    # 实时线程调用 fetch 时显式传 page_size=50
    FakeNewsClient.last_fetch_args = None
    ft_live = workers_mod.NewsFetcherThread(fetch_interval=600)
    ft_live.start()
    _t0 = time.time()
    while FakeNewsClient.last_fetch_args is None and time.time() - _t0 < 3:
        app.processEvents()
        time.sleep(0.02)
    ft_live.stop()
    check("实时抓取线程按 page=1, page_size=50 请求",
          FakeNewsClient.last_fetch_args == (1, 50),
          f"got {FakeNewsClient.last_fetch_args}")

    # 主窗口分页加载集成测试
    mw.clear_all_news(confirm=False)
    mw.set_focus_only(True, save=False)
    mw.add_news([make_news(500, 1), make_news(501, 1)])
    app.processEvents()
    _top_id_before = mw.news_list.item(0)["id"]
    _latest_before = mw.latest_news["id"]
    _unread_before = set(mw._unread_ids)

    def _older_raw(i, focus=False):
        raw = make_news(i, 1)
        raw["id"] = f"old{i}"
        raw["time"] = f"2026-12-23 10:{i % 60:02d}:00"
        raw["tags"] = ["焦点"] if focus else ["市场"]
        raw["is_focus"] = focus
        return raw

    # 第 2 页含 2 条与当前重复 + 3 条新更早（1 条焦点、2 条非焦点），共 50 条里的样本
    FakeNewsClient.shared_pages = {
        2: [_older_raw(1, True), _older_raw(2, False), _older_raw(3, False),
            dict(make_news(500, 1)), dict(make_news(501, 1))],
        3: [_older_raw(4, False)],  # 非焦点，仅焦点下追加 0 条
    }
    FakeNewsClient.shared_page_infos = {
        2: {"totalPage": 3, "totalNum": 150},
        3: {"totalPage": 3, "totalNum": 150},
    }

    check("手动触发加载第 2 页返回 True", mw.load_older_news() is True)
    check("加载进行中拒绝重复并发触发", mw.load_older_news() is False)
    _t0 = time.time()
    while mw._loading_older and time.time() - _t0 < 5:
        app.processEvents()
        time.sleep(0.02)
    app.processEvents()
    check("加载更早后台线程正常完成", mw._loading_older is False)
    check("更早条目追加在尾部而不是顶部",
          mw.news_list.item(0)["id"] == _top_id_before
          and mw.news_list.count() == 3
          and mw.news_list.item(2)["id"] == "old1",
          f"ids={[n['id'] for n in mw.news_list.items()]}")
    check("仅焦点模式下更早的非焦点快讯只进全量历史不进视图",
          len(mw.all_news_history) == 5
          and all(n["id"] not in {x["id"] for x in mw.news_list.items()}
                  for n in mw.all_news_history if not n["is_focus"]))
    check("加载更早不改变 latest_news 也不产生未读标记",
          mw.latest_news["id"] == _latest_before
          and mw._unread_ids == _unread_before
          and mw.news_list.unread_count() == len(_unread_before))
    check("更早页码推进到第 3 页", mw.older_page == 3, f"{mw.older_page}")

    # 滚动到底（包括手动把滚动条拉到底）绝不自动触发加载
    bar = mw.news_list.verticalScrollBar()
    with patch.object(bar, "maximum", return_value=500):
        bar.valueChanged.emit(500)
    app.processEvents()
    check("主窗口滚到底不自动触发加载（页码仍为 3 且未在加载）",
          mw.older_page == 3 and mw._loading_older is False
          and mw.news_list.count() == 3,
          f"page={mw.older_page} loading={mw._loading_older} count={mw.news_list.count()}")

    # 点击底部「加载更早快讯」按钮才加载第 3 页（totalPage=3 → 到底）
    bar = mw.news_list.verticalScrollBar()
    with patch.object(bar, "maximum", return_value=500), patch.object(bar, "value", return_value=100):
        mw._sync_older_button()
        check("未滚到最后时整个「加载更早」条隐藏",
              mw.older_bar.isHidden())
    with patch.object(bar, "maximum", return_value=500), patch.object(bar, "value", return_value=500):
        mw._sync_older_button()
        check("滚到最后时整个「加载更早」条才出现且可点",
              not mw.older_bar.isHidden()
              and mw.btn_load_older.isEnabled()
              and mw.btn_load_older.text() == "加载更早快讯")

    # 真实滚到底：最后一张卡片必须完整停在悬浮条上方，不被「加载更早」条遮挡
    bar.setValue(bar.maximum())
    app.processEvents()
    mw._sync_older_button()
    last_card = mw.news_list.card_at(mw.news_list.count() - 1)
    card_bottom = last_card.mapTo(mw.centralWidget(),
                                  QPoint(0, last_card.height())).y()
    check("滚到底时最后一条卡片不被「加载更早」条遮挡",
          not mw.older_bar.isHidden() and card_bottom <= mw.older_bar.geometry().top(),
          f"card_bottom={card_bottom}, bar_top={mw.older_bar.geometry().top()}")
    mw.btn_load_older.click()
    app.processEvents()
    check("点击加载后按钮立即禁用并显示加载中",
          not mw.btn_load_older.isEnabled() and "正在加载" in mw.btn_load_older.text())
    _t0 = time.time()
    while mw._loading_older and time.time() - _t0 < 5:
        app.processEvents()
        time.sleep(0.02)
    app.processEvents()
    check("点击加载第 3 页且非焦点不追加可见条目",
          mw.older_page == 4 and mw.news_list.count() == 3
          and len(mw.all_news_history) == 6,
          f"count={mw.news_list.count()} hist={len(mw.all_news_history)}")
    check("到达 totalPage 后标记没有更多更早数据", mw._has_more_older is False)
    check("到底后按钮禁用且显示已到最早",
          not mw.btn_load_older.isEnabled() and mw.btn_load_older.text() == "已到最早快讯")
    check("到底后继续触发不再发请求", mw.load_older_news() is False)

    # 清空新闻后分页状态重置，按钮恢复可点
    FakeNewsClient.shared_pages = {2: [_older_raw(9, True)]}
    FakeNewsClient.shared_page_infos = {2: {"totalPage": 10, "totalNum": 500}}
    mw.add_news([make_news(502, 1)])  # 保证有内容可清空
    mw.clear_all_news(confirm=False)
    check("清空后分页状态重置且按钮恢复可点",
          mw.older_page == 2 and mw._has_more_older is True
          and mw.btn_load_older.isEnabled()
          and mw.btn_load_older.text() == "加载更早快讯")

    # 右键菜单含「加载更早快讯」入口
    _cap2 = {}
    with patch.object(mod.QMenu, "exec",
                      lambda self, *a, **k: _cap2.setdefault(
                          "texts", [x.text() for x in self.actions() if x.text()])):
        QApplication.sendEvent(mw, QContextMenuEvent(
            QContextMenuEvent.Reason.Mouse, QPoint(5, 5), QPoint(200, 200)))
    check("主窗口右键菜单含「加载更早快讯」",
          "加载更早快讯" in _cap2.get("texts", []), f"{_cap2.get('texts')}")

    FakeNewsClient.shared_pages = {}
    FakeNewsClient.shared_page_infos = {}
    mw.clear_all_news(confirm=False)
finally:
    FakeNewsClient.shared_pages = {}
    FakeNewsClient.shared_page_infos = {}

# ── 15d. 迷你窗手动加载更早与关闭按钮 ──────────────────────────────── #
section("[15d] 迷你窗▲到最旧确认加载更早、无更早按钮与关闭按钮")
try:
    import app.windows.mini_window as mini_mod

    def _mini_page_raw(tag, focus, t):
        return {
            "id": tag,
            "rich_text": f"迷你分页测试 {tag}",
            "plain": f"迷你分页测试 {tag}",
            "time": t,
            "create_time": t,
            "images": [],
            "source": "新浪7x24财经",
            "tags": ["焦点"] if focus else ["市场"],
            "is_focus": focus,
        }

    mini_cfg = config_mod.AppConfig(focus_only=True)
    mm = mini_mod.MiniNewsWindow(config=mini_cfg)
    base_items = [
        normalize_news(_mini_page_raw(f"mb{i}", True, f"2026-12-25 10:00:0{i}"))
        for i in (3, 2, 1)  # 新→旧：mb3 最新，mb1 最旧
    ]
    mm.set_news_history(base_items)
    mm.show()
    mm._hovered = True
    mm._sync_bar_contents()
    app.processEvents()
    check("迷你窗底部无「更早」按钮", not hasattr(mm, "btn_load_older"))

    # 本地按 ▲ 翻到最旧（mb1，index=2）的过程中不弹确认、不发请求
    from PyQt6.QtWidgets import QMessageBox as _QMB
    mm.show_latest()
    with patch.object(_QMB, "question", return_value=_QMB.StandardButton.Yes) as ask_local:
        mm.btn_up.pressed.emit()
        mm._stop_auto()
        mm.btn_up.pressed.emit()
        mm._stop_auto()
        check("▲ 翻到最旧的过程中只做本地翻页，不弹确认不发请求",
              mm.current_index == 2 and mm.lbl_position.text() == "1/3"
              and ask_local.call_count == 0)
    check("到最旧后 ▲ 仍保持可点且位置为 1/3",
          mm.btn_up.isEnabled() and mm.lbl_position.text() == "1/3")

    # 已到最旧后再点 ▲，取消确认则不加载，位置与数据都不变
    with patch.object(_QMB, "question",
                      return_value=_QMB.StandardButton.No) as ask_no:
        mm.btn_up.pressed.emit()
        mm.btn_up.released.emit()
        check("到最旧再点 ▲ 弹出确认框，选否后不加载且停在原位",
              ask_no.call_count == 1 and mm._loading_older is False
              and mm.current_index == 2 and mm.older_page == 2
              and not mm._auto_timer.isActive()
              and not mm._initial_delay.isActive())

    FakeNewsClient.shared_pages = {
        2: [_mini_page_raw("m_old_focus", True, "2026-12-25 09:59:00"),
            _mini_page_raw("m_old_plain", False, "2026-12-25 09:58:00")],
        3: [_mini_page_raw("m_last_focus", True, "2026-12-25 09:50:00")],
    }
    FakeNewsClient.shared_page_infos = {
        2: {"totalPage": 3, "totalNum": 150},
        3: {"totalPage": 3, "totalNum": 150},
    }
    # 到最旧再点 ▲，确认「是」后拉取第 2 页，且不启动连翻定时器
    with patch.object(_QMB, "question",
                      return_value=_QMB.StandardButton.Yes) as ask_yes:
        mm.btn_up.pressed.emit()
        mm.btn_up.released.emit()
        check("到最旧点 ▲ 选是后触发加载且不开连翻定时器",
              ask_yes.call_count == 1 and mm._loading_older is True
              and not mm._auto_timer.isActive() and not mm._initial_delay.isActive()
              and mm.lbl_position.text() == "加载中")
    _t0 = time.time()
    while mm._loading_older and time.time() - _t0 < 5:
        app.processEvents()
        time.sleep(0.02)
    app.processEvents()
    visible_ids = [n["id"] for n in mm.news_history]
    check("迷你窗加载更早后按焦点过滤并跳到新加载的第一条",
          visible_ids == ["mb3", "mb2", "mb1", "m_old_focus"]
          and mm.news_history[mm.current_index]["id"] == "m_old_focus",
          f"ids={visible_ids} cur={mm.current_index}")
    check("新加载的第一条也是可见更早点讯且页码推进到 3",
          mm.older_page == 3 and mm.lbl_position.text() == "1/4"
          and mm.btn_up.isEnabled())

    # 右键菜单含「加载更早快讯」入口，到最后一条才可点
    menu = mm._build_news_menu()
    texts = [a.text() for a in menu.actions() if a.text()]
    check("迷你窗右键菜单含「加载更早快讯」且到最后一条时可点",
          "加载更早快讯" in texts
          and all(a.isEnabled() for a in menu.actions()
                  if a.text() == "加载更早快讯"))
    menu.deleteLater()
    mm.show_newer()
    check("往新的一条翻后 ▲ 正常可用且本地还有更早",
          mm.btn_up.isEnabled() and mm.current_index == 2)
    menu_not_last = mm._build_news_menu()
    check("未到最后一条时右键「加载更早快讯」禁用",
          all(not a.isEnabled() for a in menu_not_last.actions()
              if a.text() == "加载更早快讯"))
    menu_not_last.deleteLater()
    mm.show_older()  # 纯本地回到最旧 index=3，不弹确认

    # 确认后再次加载第 3 页（到达 totalPage）→ 最旧处 ▲ 禁用且不再弹确认
    with patch.object(_QMB, "question",
                      return_value=_QMB.StandardButton.Yes) as ask_p3:
        mm._request_load_older()
        check("最旧处 _request_load_older 经确认发起第 3 页请求",
              ask_p3.call_count == 1 and mm._loading_older is True)
    _t0 = time.time()
    while mm._loading_older and time.time() - _t0 < 5:
        app.processEvents()
        time.sleep(0.02)
    app.processEvents()
    check("迷你窗到达 totalPage 后标记到底且最旧处 ▲ 禁用",
          mm._has_more_older is False and mm.load_older_news() is False
          and not mm.btn_up.isEnabled()
          and mm.news_history[mm.current_index]["id"] == "m_last_focus",
          f"has_more={mm._has_more_older} idx={mm.current_index}")

    # 用主窗口真实的 mini_window 验证「迷你窗加载更早 → 主窗口同步合并」信号链路
    mw.clear_all_news(confirm=False)
    mini_real = mw.mini_window
    FakeNewsClient.shared_pages = {
        2: [_mini_page_raw("shared_older_1", True, "2026-12-20 08:00:00")],
    }
    FakeNewsClient.shared_page_infos = {2: {"totalPage": 2}}
    check("主窗口内置迷你窗手动触发加载更早",
          mini_real.older_page == 2 and mini_real.load_older_news() is True)
    _t0 = time.time()
    while mini_real._loading_older and time.time() - _t0 < 5:
        app.processEvents()
        time.sleep(0.02)
    app.processEvents()
    check("迷你窗加载更早同步进主窗口 all_news_history 与主列表",
          "shared_older_1" in {n["id"] for n in mw.all_news_history}
          and any(n["id"] == "shared_older_1" for n in mw.news_list.items()))
    mw.clear_all_news(confirm=False)
    FakeNewsClient.shared_pages = {}
    FakeNewsClient.shared_page_infos = {}

    # 顶部一行放大/关闭图标：悬停浮出、位于时间行右侧、点击生效
    mm._hovered = True
    mm._sync_bar_contents()
    check("顶部一行有放大/关闭图标且悬停可见",
          not mm.top_bar.isHidden() and not mm.btn_expand.isHidden()
          and not mm.btn_close.isHidden()
          and mm.btn_expand.property("label") == "放大"
          and mm.btn_close.property("label") == "关闭")
    check("顶部图标位于窗口上方右侧而非底部栏",
          mm.top_bar.geometry().top() < mm.btn_bar.geometry().top()
          and mm.top_bar.geometry().right() >= mm.root.width() - 10,
          f"top={mm.top_bar.geometry()} bar_top={mm.btn_bar.geometry().top()}")
    _returned = []
    mm.return_to_normal_mode.connect(lambda: _returned.append(True))
    mm.btn_expand.click()
    app.processEvents()
    check("点放大图标触发返回正常模式", _returned == [True])
    mm.btn_close.click()
    app.processEvents()
    check("点关闭图标后悬浮窗隐藏", not mm.isVisible())
    mm._older_thread = None
finally:
    FakeNewsClient.shared_pages = {}
    FakeNewsClient.shared_page_infos = {}

# ── 15e. 迷你窗空态返回正常模式 ────────────────────────────────────── #
section("[15e] 迷你窗空态：点击提示 / 右键菜单均可返回正常模式")
try:
    from PyQt6.QtCore import QPointF as _QPointF
    from PyQt6.QtGui import QMouseEvent as _QMouseEvent

    mw.enter_mini_mode()
    mw.clear_all_news(confirm=False)
    app.processEvents()
    mm2 = mw.mini_window
    check("空态提示含点击返回入口",
          mm2.empty_label is not None and "点击" in mm2.empty_label.text()
          and "正常模式" in mm2.empty_label.text())
    _ev = _QMouseEvent(QEvent.Type.MouseButtonPress, _QPointF(5, 5),
                       _QPointF(mm2.empty_label.mapToGlobal(QPoint(5, 5))),
                       Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
                       Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(mm2.empty_label, _ev)
    app.processEvents()
    check("点击空态提示返回正常模式",
          not mw.mini_mode_active and not mm2.isVisible() and mw.isVisible(),
          f"active={mw.mini_mode_active} mini={mm2.isVisible()} main={mw.isVisible()}")

    mw.enter_mini_mode()
    mw.clear_all_news(confirm=False)
    app.processEvents()
    _menu = mm2._build_news_menu()
    _act = [a for a in _menu.actions() if a.text() == "正常模式"][0]
    _act.trigger()
    app.processEvents()
    check("空态右键菜单「正常模式」返回成功",
          not mw.mini_mode_active and not mm2.isVisible() and mw.isVisible(),
          f"active={mw.mini_mode_active} mini={mm2.isVisible()} main={mw.isVisible()}")

    # 模式标志与可见状态不同步时，也不该卡在迷你窗
    mw.enter_mini_mode()
    mw.mini_mode_active = False
    app.processEvents()
    mw.exit_mini_mode()
    app.processEvents()
    check("标志不同步时仍能从可见迷你窗返回",
          not mm2.isVisible() and mw.isVisible())
except Exception as exc:
    check("迷你窗空态返回正常模式", False, str(exc))
    traceback.print_exc()

# ── 15f. 正常模式顶部标签多选筛选 ──────────────────────────────────── #
section("[15f] 正常模式卡片顶部标签多选筛选")
try:
    mw.clear_all_news(confirm=False)
    mw.set_focus_only(False, save=False)
    app.processEvents()
    bar = mw.tag_filter_bar
    check("空态时标签条隐藏", not bar.isVisible() and bar.tags() == [])

    tagged = []
    for idx, tags, focus in [
        (1, ["公司"], False),
        (2, ["国际"], False),
        (3, ["公司", "宏观"], True),
        (4, ["市场"], False),
        (5, ["国际", "宏观"], True),
        (6, ["焦点", "公司"], True),
    ]:
        tagged.append(dict(make_news(idx), tags=tags, is_focus=focus))
    mw.add_news(tagged)
    app.processEvents()

    check("有标签时筛选条显示在列表上方（按频次降序）",
          bar.isVisible() and bar.tags() == ["公司", "国际", "宏观", "焦点", "市场"]
          and bar.geometry().bottom() <= mw.news_list.geometry().top(),
          f"tags={bar.tags()} bar={bar.geometry()} list={mw.news_list.geometry()}")
    check("胶囊展示对应标签数量且按数量降序",
          bar.counts() == {"公司": 3, "国际": 2, "宏观": 2, "焦点": 1, "市场": 1}
          and bar._chips["公司"].text() == "公司  3"
          and bar._chips["市场"].text() == "市场  1"
          and [bar.counts()[t] for t in bar.tags()] == [3, 2, 2, 1, 1],
          f"counts={bar.counts()} texts={[c.text() for c in bar._chip_order()]}")
    check("初始「全部」选中且 6 条全展示",
          bar.btn_all.isChecked() and bar.selected_tags() == set()
          and mw.news_list.count() == 6,
          f"count={mw.news_list.count()}")
    _chips = bar._chip_order()
    _hbar = bar.scroll.horizontalScrollBar()
    check("胶囊更大且单行排布",
          min(c.height() for c in _chips) >= 26
          and len({c.geometry().top() for c in _chips}) == 1
          and _hbar.isVisible(),
          f"heights={[c.height() for c in _chips]} tops={[c.geometry().top() for c in _chips]} "
          f"hbar={_hbar.isVisible()}")
    # 标签较多时单行横向滚动（不换行、不撑高窗口）
    _many = [(f"标签{i:02d}", 20 - i) for i in range(1, 13)]
    _height_before = bar.height()
    bar.set_available_tags(_many)
    app.processEvents()
    check("标签超出宽度时单行横向滚动且不增高",
          _hbar.maximum() > 0 and bar.height() == _height_before,
          f"max={_hbar.maximum()} h={bar.height()} before={_height_before}")
    _hbar.setValue(40)
    app.processEvents()
    check("横向滚动条可左右移动浏览更多标签", _hbar.value() == 40,
          f"val={_hbar.value()}")
    _hbar.setValue(0)
    from PyQt6.QtGui import QWheelEvent as _QWheelEvent
    _wev = _QWheelEvent(QPointF(10, 10),
                        QPointF(bar.scroll.viewport().mapToGlobal(QPoint(10, 10))),
                        QPoint(0, 0), QPoint(0, -120),
                        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                        Qt.ScrollPhase.NoScrollPhase, False)
    QApplication.sendEvent(bar.scroll.viewport(), _wev)
    app.processEvents()
    check("鼠标滚轮映射为标签条左右滚动", _hbar.value() > 0, f"val={_hbar.value()}")
    mw._sync_tag_bar()
    app.processEvents()

    # 单选
    QTest.mouseClick(bar._chips["公司"], Qt.MouseButton.LeftButton)
    app.processEvents()
    check("单选「公司」仅显示命中 3 条",
          bar.selected_tags() == {"公司"}
          and mw.news_list.count() == 3
          and {n["id"] for n in mw.news_list.items()} == {"n1", "n3", "n6"},
          f"ids={[n['id'] for n in mw.news_list.items()]}")

    # 多选并集
    QTest.mouseClick(bar._chips["国际"], Qt.MouseButton.LeftButton)
    app.processEvents()
    check("再选「国际」按并集显示 5 条",
          bar.selected_tags() == {"公司", "国际"}
          and mw.news_list.count() == 5
          and {n["id"] for n in mw.news_list.items()} == {"n1", "n2", "n3", "n5", "n6"},
          f"ids={[n['id'] for n in mw.news_list.items()]}")

    # 「全部」清空
    QTest.mouseClick(bar.btn_all, Qt.MouseButton.LeftButton)
    app.processEvents()
    check("点「全部」清空选中并恢复 6 条",
          bar.selected_tags() == set() and bar.btn_all.isChecked()
          and mw.news_list.count() == 6)

    # 与仅焦点叠加
    mw.set_focus_only(True, save=False)
    QTest.mouseClick(bar._chips["公司"], Qt.MouseButton.LeftButton)
    app.processEvents()
    check("标签筛选与仅焦点叠加（仅焦点∩公司 = 2 条）",
          mw.news_list.count() == 2
          and {n["id"] for n in mw.news_list.items()} == {"n3", "n6"},
          f"ids={[n['id'] for n in mw.news_list.items()]}")
    QTest.mouseClick(bar._chips["国际"], Qt.MouseButton.LeftButton)
    app.processEvents()
    check("仅焦点下多选并集（公司∪国际 = 3 条焦点）",
          mw.news_list.count() == 3
          and {n["id"] for n in mw.news_list.items()} == {"n3", "n5", "n6"})
    mw.set_focus_only(False, save=False)
    bar.set_selected_tags(["公司"])
    app.processEvents()

    # 新快讯动态补充标签并按当前筛选过滤
    mw.add_news([
        dict(make_news(7), tags=["能源"], is_focus=False),
        dict(make_news(8), tags=["公司", "能源"], is_focus=False),
    ])
    app.processEvents()
    check("新标签动态出现在筛选条中且数量实时更新",
          "能源" in bar.tags() and len(mw.all_news_history) == 8
          and bar.counts()["公司"] == 4 and bar.counts()["能源"] == 2
          and bar._chips["公司"].text() == "公司  4"
          and [bar.counts()[t] for t in bar.tags()] == sorted(
              bar.counts().values(), reverse=True),
          f"tags={bar.tags()} counts={bar.counts()}")
    check("新快讯按当前标签筛选进入主列表",
          mw.news_list.count() == 4 and "n8" in {n["id"] for n in mw.news_list.items()}
          and "n7" not in {n["id"] for n in mw.news_list.items()},
          f"ids={[n['id'] for n in mw.news_list.items()]}")

    # 加载更早追加同样遵守标签筛选
    older = [
        dict(make_news(91), id="o91", time="2026-12-22 09:00:00",
             tags=["市场"], is_focus=False),
        dict(make_news(92), id="o92", time="2026-12-22 08:00:00",
             tags=["公司"], is_focus=False),
    ]
    mw._on_older_loaded(2, older, {"total_page": 2}, mw._data_gen)
    app.processEvents()
    check("加载更早仅追加命中当前标签的条目",
          mw.news_list.count() == 5 and "o92" in {n["id"] for n in mw.news_list.items()}
          and "o91" not in {n["id"] for n in mw.news_list.items()},
          f"ids={[n['id'] for n in mw.news_list.items()]}")

    # 无命中空态提示引导清除筛选（仅焦点 + 「市场」无命中）
    mw.set_focus_only(True, save=False)
    bar.set_selected_tags(["市场"])
    app.processEvents()
    check("所选标签下无匹配时给出清空引导",
          mw.news_list.count() == 0
          and "全部" in mw.news_list._empty_label.text(),
          mw.news_list._empty_label.text())
    mw.set_focus_only(False, save=False)
    bar.clear_selection()
    app.processEvents()
    check("清空选择后恢复全量展示", mw.news_list.count() == 10,
          f"count={mw.news_list.count()}")

    # 清空新闻时标签条同步收起
    mw.clear_all_news(confirm=False)
    app.processEvents()
    check("清空新闻后标签条同步隐藏且无残留选中",
          not bar.isVisible() and bar.tags() == [] and bar.selected_tags() == set())
except Exception as exc:
    check("正常模式标签多选筛选", False, str(exc))
    traceback.print_exc()

# ── 16. 网络层错误分类 ─────────────────────────────────────────────── #
section("[16] 网络层：错误分类与重试配置")
try:
    from app.net import NewsClient, PriceClient
    import requests

    client = NewsClient()
    adapter = client._session.get_adapter("http://x")
    retry = adapter.max_retries
    check("Session 挂载了重试策略", retry.total == 2, f"total={retry.total}")
    check("重试含指数退避", retry.backoff_factor > 0)
    check("连接与读取超时分离", len(net_mod.TIMEOUT) == 2 and net_mod.TIMEOUT[0] < net_mod.TIMEOUT[1])

    class Boom:
        def get(self, *a, **k):
            raise requests.ConnectionError("boom")

    bad = NewsClient(session=Boom())
    try:
        bad.fetch()
        check("网络异常转 NetworkError", False, "未抛错")
    except NetworkError:
        check("网络异常转 NetworkError", True)

    class NotJson:
        status_code = 200
        text = "not json"

        def get(self, *a, **k):
            return self

        def json(self):
            raise ValueError("bad json")

    nj = NewsClient(session=NotJson())
    try:
        nj.fetch()
        check("非 JSON 响应转 FeedParseError", False, "未抛错")
    except FeedParseError:
        check("非 JSON 响应转 FeedParseError", True)

    class Http500:
        status_code = 500
        text = ""

        def get(self, *a, **k):
            return self

        def json(self):
            return {}

    try:
        NewsClient(session=Http500()).fetch()
        check("HTTP 500 转 NetworkError", False, "未抛错")
    except NetworkError:
        check("HTTP 500 转 NetworkError", True)
except Exception as exc:
    check("网络层", False, str(exc))
    traceback.print_exc()

# ── 16b. 代理兜底：疑似代理拒绝时降级直连 ───────────────────────────── #
section("[16b] 网络层：代理异常降级直连")
try:
    import json as _json

    class FakeResp:
        def __init__(self, code, payload=None):
            self.status_code = code
            self.text = "" if payload is None else _json.dumps(payload)
            self.encoding = None

        def json(self):
            return _json.loads(self.text)

    class StubSession:
        """充当"代理会话"或"直连会话"的假 Session。"""

        def __init__(self, code, payload=None, proxies=None):
            self.code = code
            self.payload = payload
            self.proxies = proxies or {}
            self.trust_env = True
            self.headers = {}
            self.calls = 0
            self.closed = False

        def get(self, url, timeout=None, **kw):
            self.calls += 1
            return FakeResp(self.code, self.payload)

        def close(self):
            self.closed = True

    real_build = net_mod._build_session

    def with_direct(direct_session, proxy_session, *, allow_fallback=True):
        net_mod._build_session = lambda: direct_session
        try:
            rs = net_mod.ResilientSession(proxy_session, allow_fallback=allow_fallback)
            return rs, rs.get("http://hq.sinajs.cn/list=hf_GC", net_mod.TIMEOUT)
        finally:
            net_mod._build_session = real_build

    # 1) 代理回 400、直连回 200 → 降级成功并记住
    proxy = StubSession(400, proxies={"http": "http://127.0.0.1:1"})
    direct = StubSession(200, payload={"ok": True})
    rs, resp = with_direct(direct, proxy)
    check("代理 400 时降级直连", resp.status_code == 200, f"got {resp.status_code}")
    check("降级后固定走直连", rs.pinned_direct is True)
    check("降级时直连确实被调用", direct.calls == 1, f"calls={direct.calls}")
    proxy_calls_before = proxy.calls
    rs.get("http://hq.sinajs.cn/list=hf_GC", net_mod.TIMEOUT)
    check("固定后不再打扰代理", proxy.calls == proxy_calls_before,
          f"before={proxy_calls_before} after={proxy.calls}")
    check("固定后直连承担后续请求", direct.calls == 2, f"calls={direct.calls}")

    # 2) 代理正常（200）→ 不触发降级
    proxy2 = StubSession(200, payload={"ok": True}, proxies={"http": "http://127.0.0.1:1"})
    direct2 = StubSession(200, payload={"ok": True})
    rs2, resp2 = with_direct(direct2, proxy2)
    check("代理正常时不降级", resp2.status_code == 200 and rs2.pinned_direct is False)
    check("代理正常时不建直连会话", direct2.calls == 0, f"calls={direct2.calls}")

    # 3) 直连也失败 → 原样返回代理响应，不固定
    proxy3 = StubSession(400, proxies={"http": "http://127.0.0.1:1"})
    direct3 = StubSession(500)
    rs3, resp3 = with_direct(direct3, proxy3)
    check("直连也失败时保留代理响应", resp3.status_code == 400, f"got {resp3.status_code}")
    check("直连也失败时不固定", rs3.pinned_direct is False)

    # 4) 根本没走代理 → 400 就是上游的 400，不降级
    proxy4 = StubSession(400, proxies={})
    direct4 = StubSession(200)
    net_mod._build_session = lambda: direct4
    try:
        rs4 = net_mod.ResilientSession(proxy4)
        rs4._session.trust_env = False   # 关掉环境代理继承，模拟"无代理"
        resp4 = rs4.get("http://hq.sinajs.cn/list=hf_GC", net_mod.TIMEOUT)
    finally:
        net_mod._build_session = real_build
    check("未走代理时 400 不降级", resp4.status_code == 400, f"got {resp4.status_code}")
    check("未走代理时不建直连会话", direct4.calls == 0, f"calls={direct4.calls}")

    # 5) 注入外部 session → 禁用降级
    injected = StubSession(400, proxies={"http": "http://127.0.0.1:1"})
    rs5 = net_mod.ResilientSession(injected, allow_fallback=False)
    resp5 = rs5.get("http://hq.sinajs.cn/list=hf_GC", net_mod.TIMEOUT)
    check("注入 session 时禁用降级", resp5.status_code == 400, f"got {resp5.status_code}")

    # 6) 客户端默认开启降级、注入时关闭
    check("客户端默认启用降级", NewsClient()._transport._allow_fallback is True)
    check("客户端注入 session 时关闭降级",
          NewsClient(session=StubSession(200))._transport._allow_fallback is False)
    check("行情客户端带上 Referer",
          PriceClient()._session.headers.get("Referer") == "https://finance.sina.com.cn/")

    # 7) close 会关掉两条会话
    proxy6 = StubSession(400, proxies={"http": "http://127.0.0.1:1"})
    direct6 = StubSession(200, payload={"ok": True})
    rs6, _ = with_direct(direct6, proxy6)
    rs6.close()
    check("close 关闭代理与直连会话", proxy6.closed and direct6.closed)
except Exception as exc:
    check("代理降级", False, str(exc))
    traceback.print_exc()

# ── 17. 单实例锁 ───────────────────────────────────────────────────── #
section("[17] 单实例锁")
try:
    import tempfile as _tempfile
    import xinlang_news_fetcher as entry
    # 隔离锁文件目录：避免用户本机正开着 XinlangNews（或 WatchDOG 自动拉起实例）时
    # 占住 %TEMP% 下的共享锁文件导致测试误报。tempfile.tempdir 需同步覆盖缓存值。
    _old_tempdir = _tempfile.tempdir
    _iso_dir = _tempfile.mkdtemp(prefix="xl_lock_test_")
    _tempfile.tempdir = _iso_dir
    try:
        lock1 = entry._acquire_single_instance_lock()
        check("首个实例拿到锁", lock1 is not None)
        if lock1 is not None:
            lock2 = entry._acquire_single_instance_lock()
            check("第二个实例被拒绝", lock2 is None)
            lock1.unlock()
    finally:
        _tempfile.tempdir = _old_tempdir
except Exception as exc:
    check("单实例锁", False, str(exc))
    traceback.print_exc()

# ── 清理 ───────────────────────────────────────────────────────────── #
try:
    mw.quit_app()
except Exception:
    pass

print("\n" + "=" * 62)
print(f"结果: {PASS} passed, {FAIL} failed")
if FAILURES:
    print("失败项:")
    for name in FAILURES:
        print(f"  - {name}")
print("=" * 62)
sys.exit(0 if FAIL == 0 else 1)
