"""数据模型与容错解析。

这一层是**纯函数**，不依赖 Qt，因此可以脱离 GUI 单独测试。

相比旧实现修掉的几个真实缺陷：

1. **ID 缺失导致静默丢新闻**。旧代码 ``str(item.get("id", ""))``，一旦上游某条
   缺 ``id``，它和其余缺 ``id`` 的条目会拿到同一个空字符串 ``""``；去重集合
   ``seen_ids`` 只放行第一条，其余全部被当成"已读"丢掉。这里改为缺 ID 时用
   ``时间 + 正文`` 生成稳定指纹兜底。
2. **裸 ``except:`` 吞掉一切**。旧解析把 JSON 结构异常、字段类型异常都吞成空
   列表，界面上表现为"没有新闻"，无法区分"真的没有"和"解析炸了"。这里区分
   ``FeedParseError`` 与"正常但为空"。
3. **图片字段类型不确定**。上游 ``multimedia`` 可能是字符串化 JSON、可能是
   dict、``img_url`` 可能是字符串或列表，旧代码只处理了部分组合。
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from datetime import datetime

log = logging.getLogger(__name__)


# ── 价格盯盘品种 ────────────────────────────────────────────────────── #
# category 决定新浪 hq 接口的字段布局（各品种字段位置不同）：
#   futures  外盘期货/伦敦金现货  fields[0]=现价  fields[7]=昨收  fields[13]=名称
#   s_index  上交所指数 fields[1]=现价  fields[3]=涨跌幅
#   global   海外指数   同上
#   fx       外汇       fields[1]=现价  fields[9]=名称（无涨跌幅，由历史首点自算）
INSTRUMENTS = [
    # 伦敦金现货 hf_XAU（接口原名「伦敦金（现货黄金）」，美元/盎司，沿用 futures 布局）
    {"code": "hf_XAU",     "name": "伦敦金",    "category": "futures", "decimals": 2},
    {"code": "hf_CL",      "name": "WTI原油",   "category": "futures", "decimals": 2},
    {"code": "s_sh000001", "name": "上证指数",   "category": "s_index", "decimals": 2},
    {"code": "s_sz399001", "name": "深证成指",   "category": "s_index", "decimals": 2},
    {"code": "int_nikkei", "name": "日经指数",   "category": "global",  "decimals": 2},
    {"code": "fx_susdcny", "name": "美元人民币", "category": "fx",      "decimals": 4},
    {"code": "fx_susdjpy", "name": "美元日元",   "category": "fx",      "decimals": 4},
    {"code": "hf_CAD",     "name": "伦铜",       "category": "futures", "decimals": 2},
    {"code": "hf_AHD",     "name": "伦铝",       "category": "futures", "decimals": 2},
]
INST_BY_CODE = {inst["code"]: inst for inst in INSTRUMENTS}


class FeedParseError(Exception):
    """上游返回了非预期结构（与"正常但没有新闻"是两回事）。"""


# ── 新闻 ────────────────────────────────────────────────────────────── #
_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")


def _stable_id(item: dict) -> str:
    """取上游 ID；缺失时用 ``时间 + 正文`` 生成稳定指纹兜底。

    不能退化成空字符串——否则多条缺 ID 的快讯会共享同一个 key，
    被去重逻辑误判成同一条而丢弃。
    """
    raw = item.get("id")
    if raw not in (None, ""):
        return str(raw)
    seed = f"{item.get('create_time', '')}|{item.get('rich_text', '')}"
    digest = hashlib.sha1(seed.encode("utf-8", "replace")).hexdigest()[:16]
    log.debug("快讯缺少 id，已生成指纹 %s", digest)
    return f"auto-{digest}"


def _extract_images(item: dict) -> list[str]:
    """把各种形态的 ``multimedia`` / ``img_url`` 统一成 URL 字符串列表。"""
    multimedia = item.get("multimedia")
    if isinstance(multimedia, str):
        try:
            multimedia = json.loads(multimedia)
        except (ValueError, TypeError):
            multimedia = None
    if not isinstance(multimedia, dict):
        return []

    images = multimedia.get("img_url")
    if images is None:
        return []
    if isinstance(images, str):
        images = [images]
    if not isinstance(images, (list, tuple)):
        return []

    urls: list[str] = []
    for entry in images:
        if isinstance(entry, str) and entry.strip():
            urls.append(entry.strip())
        elif isinstance(entry, dict):
            url = entry.get("url")
            if isinstance(url, str) and url.strip():
                urls.append(url.strip())
    return urls


def normalize_news(raw: dict) -> dict | None:
    """把任意映射规整成内部新闻结构；无法使用时返回 ``None``。

    保证输出一定含 ``id`` / ``time`` / ``rich_text`` / ``images`` / ``source`` /
    ``plain`` / ``tags`` / ``is_focus`` 八个键，调用方无需再做 ``.get`` 兜底。

    ``tags`` 来自上游 ``tag`` 数组（如「国际」「公司」「焦点」）；``is_focus``
    由 ``tag`` 中是否含「焦点」推导——实测上游 ``is_focus`` 与 ``top_value``
    恒为 0，只有 tag 里的「焦点」（id=9）真正标记焦点快讯。
    """
    if not isinstance(raw, dict):
        return None

    rich_text = raw.get("rich_text") or raw.get("title") or ""
    if not isinstance(rich_text, str):
        rich_text = str(rich_text)
    if not rich_text.strip():
        return None  # 空正文没有展示价值

    time_str = raw.get("time") or raw.get("create_time") or ""
    if not isinstance(time_str, str):
        time_str = str(time_str)

    tags: list[str] = []
    raw_tags = raw.get("tag")
    if isinstance(raw_tags, list):
        for item in raw_tags:
            name = item.get("name") if isinstance(item, dict) else item
            if isinstance(name, str) and name.strip() and name.strip() not in tags:
                tags.append(name.strip())
    tags = tags or _coerce_list(raw.get("tags"))
    # 上游 is_focus / top_value 实测恒为 0；唯一有效的焦点信号是 tag 里的「焦点」。
    is_focus = "焦点" in tags or bool(raw.get("is_focus"))

    return {
        "id": _stable_id({"id": raw.get("id"), "create_time": time_str, "rich_text": rich_text}),
        "time": time_str,
        "rich_text": rich_text,
        "images": _extract_images(raw) if "multimedia" in raw else _coerce_list(raw.get("images")),
        "source": raw.get("source") or "新浪7x24财经",
        # 纯文本副本：搜索匹配用它，避免被富文本标签干扰
        "plain": _WS_RE.sub(" ", _TAG_RE.sub("", rich_text)).strip(),
        "tags": tags,
        "is_focus": is_focus,
    }


def _coerce_list(value) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value] if value.strip() else []
    if isinstance(value, (list, tuple)):
        return [v for v in value if isinstance(v, str) and v.strip()]
    return []


def parse_feed(payload) -> list[dict]:
    """从新浪 zhibo feed 接口的 JSON 解析新闻列表。

    Raises:
        FeedParseError: 顶层结构不是预期的 dict / 缺少 feed 列表。
    """
    return parse_feed_page(payload)[0]


def parse_feed_page(payload) -> tuple[list[dict], dict]:
    """解析新闻列表及其 ``page_info`` 分页元信息（``totalPage`` / ``totalNum`` 等）。"""
    if not isinstance(payload, dict):
        raise FeedParseError(f"顶层不是对象: {type(payload).__name__}")

    result = payload.get("result")
    if not isinstance(result, dict):
        raise FeedParseError("缺少 result 对象")

    data = result.get("data")
    if not isinstance(data, dict):
        raise FeedParseError("缺少 result.data 对象")

    feed = data.get("feed")
    if not isinstance(feed, dict):
        raise FeedParseError("缺少 result.data.feed 对象")

    raw_page_info = feed.get("page_info")
    page_info = dict(raw_page_info) if isinstance(raw_page_info, dict) else {}

    raw_list = feed.get("list")
    if raw_list is None:
        # 上游偶尔返回 feed 但不带 list，视为"本轮没有新闻"而非错误
        return [], page_info
    if not isinstance(raw_list, list):
        raise FeedParseError(f"feed.list 不是数组: {type(raw_list).__name__}")

    items: list[dict] = []
    for raw in raw_list:
        try:
            news = normalize_news(raw)
        except Exception:  # 单条解析失败不应影响整批
            log.exception("单条快讯解析失败，已跳过")
            continue
        if news is not None:
            items.append(news)
    return items, page_info


# ── 行情 ────────────────────────────────────────────────────────────── #
_HQ_PREFIX = "var hq_str_"


def _to_float(text: str) -> float | None:
    try:
        value = float(text)
    except (TypeError, ValueError):
        return None
    # 上游用 0 表示"暂无报价"，不能当成真实价格
    return value if value != 0.0 else None


def parse_hq(text: str) -> dict[str, dict]:
    """解析新浪 hq 行情文本，返回 ``{code: {price, change_pct, name}}``。

    缺字段、类型异常的行直接跳过，不影响其他品种。
    """
    result: dict[str, dict] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith(_HQ_PREFIX):
            continue
        rest = line[len(_HQ_PREFIX):]
        code, sep, data_str = rest.partition("=")
        if not sep:
            continue
        code = code.strip()
        inst = INST_BY_CODE.get(code)
        if inst is None:
            continue
        data_str = data_str.strip().strip(";").strip('"')
        if not data_str:
            continue
        fields = data_str.split(",")
        parsed = _parse_by_category(inst, fields)
        if parsed is not None:
            parsed["timestamp"] = datetime.now()
            result[code] = parsed
    return result


def _parse_by_category(inst: dict, fields: list[str]) -> dict | None:
    cat = inst["category"]
    name_fallback = inst["name"]

    def at(idx: int) -> str:
        return fields[idx] if idx < len(fields) else ""

    try:
        if cat == "futures":
            price = _to_float(at(0))
            prev_close = _to_float(at(7))
            name = at(13) or name_fallback
            change_pct = None
            if price is not None and prev_close:
                change_pct = (price - prev_close) / prev_close * 100
            return {"price": price, "change_pct": change_pct, "name": name}

        if cat in ("s_index", "global"):
            name = at(0) or name_fallback
            price = _to_float(at(1))
            change_pct = _to_float(at(3))
            return {"price": price, "change_pct": change_pct, "name": name}

        if cat == "fx":
            price = _to_float(at(1))
            name = at(9) or name_fallback
            return {"price": price, "change_pct": None, "name": name}
    except (ValueError, IndexError):
        return None
    return None
