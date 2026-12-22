"""haocunai（hao 存 AI）卡密商城公开商品列表适配器。

已核实使用该系统的站点：banxian.xyz、shop.chongjiai.top、ai1hc.com、zhanghao66.com。
接口：GET {base}/user/api/index/commodity?limit=100&page=N，返回 JSON（code/msg/data/total）。
"""

from __future__ import annotations

from typing import Any

from ..config import SiteConfig
from ..errors import SchemaError
from ..net import get_json
from ..util import clean_text, to_float
from .base import CollectContext, CollectResult

PAGE_LIMIT = 100
MAX_PAGES = 50


def _bool_available(item: dict[str, Any]) -> bool | None:
    state = to_float(item.get("stock_state"))
    if state is None:
        return None
    return state != 0


def collect(site: SiteConfig, ctx: CollectContext) -> CollectResult:
    opts = site.options
    api_url = opts.get("api_url")
    if not api_url:
        raise SchemaError("haocunai 适配器缺少 options.api_url")
    headers = {
        "Accept": "application/json, text/plain, */*",
        "X-Requested-With": "XMLHttpRequest",
        "Referer": site.homepage,
    }
    path, sep, base_query = str(api_url).partition("?")
    pages_raw: list[Any] = []
    items: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    declared_total: int | None = None
    warnings: list[str] = []
    last_url = str(api_url)
    for page in range(1, MAX_PAGES + 1):
        query = f"limit={PAGE_LIMIT}&page={page}"
        url = f"{path}?{base_query + '&' if base_query else ''}{query}"
        data, response = get_json(
            url, ctx.settings, request=opts.get("request"), headers=headers, sleep_fn=ctx.sleep_fn
        )
        last_url = response.url
        pages_raw.append(data)
        if not isinstance(data, dict):
            if page == 1:
                raise SchemaError("商品接口响应不是 JSON 对象")
            warnings.append(f"第 {page} 页响应不是对象，已停止翻页")
            break
        code = data.get("code")
        if code not in (200, "200", 0, "0"):
            raise SchemaError(f"商品接口返回 code={code!r} msg={clean_text(data.get('msg'))[:120]}")
        rows = data.get("data")
        if not isinstance(rows, list):
            raise SchemaError("商品接口 data 字段不是列表")
        if isinstance(data.get("total"), (int, float)):
            declared_total = int(data["total"])
        new_count = 0
        for row in rows:
            if not isinstance(row, dict):
                continue
            ext_id = row.get("id")
            if ext_id is None:
                continue
            key = str(ext_id)
            if key in seen_ids:
                continue
            seen_ids.add(key)
            items.append(row)
            new_count += 1
        if not rows or new_count == 0:
            break
        if declared_total is not None and len(items) >= declared_total:
            break
        if len(rows) < PAGE_LIMIT and declared_total is None:
            break
    else:
        warnings.append(f"达到最大翻页数 {MAX_PAGES}，可能未取完")
    if not items:
        raise SchemaError("商品接口返回空列表，未更新在售状态")

    offers: list[dict[str, Any]] = []
    for item in items:
        ext_id = item.get("id")
        name = clean_text(item.get("name"))
        if ext_id is None or not name:
            warnings.append("跳过缺少 id 或名称的商品")
            continue
        price = to_float(item.get("price"))
        if price is None:
            price = to_float(item.get("user_price"))
        if price is None:
            warnings.append(f"跳过缺少价格的商品 {ext_id}")
            continue
        category = item.get("category") if isinstance(item.get("category"), dict) else {}
        category_name = category.get("name") or item.get("category_name") or ""
        extra = {
            "stock_state": item.get("stock_state"),
            "status": item.get("status"),
            "user_price": item.get("user_price"),
            "delivery_way": item.get("delivery_way"),
            "order_sold": item.get("order_sold"),
            "seckill_active": item.get("seckill_active"),
            "has_wholesale": item.get("has_wholesale"),
            "recommend": item.get("recommend"),
            "inventory_hidden": item.get("inventory_hidden"),
        }
        offer = ctx.normalizer.build_listing_offer(
            external_id=str(ext_id),
            name=name,
            category=category_name,
            price=price,
            currency="CNY",
            url=site.homepage,
            available=_bool_available(item),
            stock=str(item.get("stock") or ""),
            extra=extra,
        )
        offer["extra"]["category_id"] = item.get("category_id")
        offers.append(offer)
    if not offers:
        raise SchemaError("商品接口没有可用的商品记录（全部缺少必要字段）")

    if declared_total is not None and declared_total > len(items):
        warnings.append(
            f"接口声明 total={declared_total}，实际公开返回 {len(items)} 条（差额可能是隐藏/不可售商品）"
        )
    meta = {
        "source_url": last_url,
        "declared_total": declared_total,
        "visible_count": len(offers),
        "page_count": len(pages_raw),
        "warnings": warnings,
    }
    return CollectResult(offers=offers, raw={"pages": pages_raw}, meta=meta)
