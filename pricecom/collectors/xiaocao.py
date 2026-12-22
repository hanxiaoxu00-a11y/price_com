"""xiaocaoai.vip 公开商品接口适配器。

GET https://xiaocaoai.vip/api/v1/public/products?page=1&page_size=50
返回 status_code=0、data 列表与 pagination。价格单位为人民币。
"""

from __future__ import annotations

from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from ..config import SiteConfig
from ..errors import SchemaError
from ..net import get_json
from ..util import clean_text, to_float
from .base import CollectContext, CollectResult


def _localized(value: Any) -> str:
    if isinstance(value, str):
        return clean_text(value)
    if isinstance(value, dict):
        for key in ("zh-CN", "zh-TW", "en-US"):
            text = clean_text(value.get(key))
            if text:
                return text
        for text in value.values():
            text = clean_text(text)
            if text:
                return text
    return ""


def _page_url(base_url: str, page: int, page_size: int) -> str:
    parts = urlsplit(base_url)
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    query["page"] = str(page)
    query["page_size"] = str(page_size)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), ""))


def collect(site: SiteConfig, ctx: CollectContext) -> CollectResult:
    opts = site.options
    base_url = str(opts.get("api_url") or "https://xiaocaoai.vip/api/v1/public/products")
    site_base = str(opts.get("site_url") or site.homepage).rstrip("/")
    page_size = int(opts.get("page_size", 50))
    headers = {"Accept": "application/json, text/plain, */*", "Referer": site.homepage}
    max_pages = int(opts.get("max_pages", 20))
    raw_pages: list[Any] = []
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    declared_total: int | None = None
    warnings: list[str] = []
    last_url = base_url
    page = 1
    while page <= max_pages:
        url = _page_url(base_url, page, page_size)
        data, response = get_json(url, ctx.settings, request=opts.get("request"), headers=headers, sleep_fn=ctx.sleep_fn)
        last_url = response.url
        if not isinstance(data, dict):
            raise SchemaError("xiaocao 商品接口响应不是对象")
        if data.get("status_code") not in (0, "0"):
            raise SchemaError(f"xiaocao 接口返回 status_code={data.get('status_code')!r} msg={clean_text(data.get('msg'))[:120]}")
        rows = data.get("data")
        if not isinstance(rows, list):
            raise SchemaError("xiaocao 接口 data 不是列表")
        raw_pages.append(data)
        if page == 1 and not rows:
            raise SchemaError("xiaocao 商品接口返回空列表")
        new_count = 0
        for row in rows:
            if not isinstance(row, dict) or row.get("id") is None:
                continue
            key = str(row["id"])
            if key in seen:
                continue
            seen.add(key)
            items.append(row)
            new_count += 1
        pagination = data.get("pagination") if isinstance(data.get("pagination"), dict) else {}
        if isinstance(pagination.get("total"), (int, float)):
            declared_total = int(pagination["total"])
        total_page = int(pagination.get("total_page") or 1)
        if not rows or new_count == 0 or page >= total_page:
            break
        page += 1
    else:
        warnings.append(f"达到最大翻页数 {max_pages}，可能未取完")

    offers: list[dict[str, Any]] = []
    for item in items:
        name = _localized(item.get("title")) or _localized(item.get("home_short_title")) or clean_text(item.get("slug"))
        price = to_float(item.get("price_amount"))
        if not name or price is None:
            warnings.append(f"跳过缺少标题或价格的商品 id={item.get('id')}")
            continue
        category = item.get("category") if isinstance(item.get("category"), dict) else {}
        category_name = _localized(category.get("name")) or clean_text(category.get("slug"))
        slug = clean_text(item.get("slug"))
        available = (not bool(item.get("is_sold_out"))) and clean_text(item.get("stock_status") or "in_stock") not in (
            "out_of_stock",
            "sold_out",
            "unavailable",
        )
        stock = "有货" if available else "缺货/售罄"
        extra = {
            "slug": slug,
            "category_slug": clean_text(category.get("slug")),
            "tags": item.get("tags") or [],
            "fulfillment_type": item.get("fulfillment_type"),
            "purchase_type": item.get("purchase_type"),
            "stock_status": item.get("stock_status"),
            "promotion_price_amount": item.get("promotion_price_amount"),
            "min_purchase_quantity": item.get("min_purchase_quantity"),
            "max_purchase_quantity": item.get("max_purchase_quantity"),
        }
        offer = ctx.normalizer.build_listing_offer(
            external_id=str(item.get("id")),
            name=name,
            category=category_name,
            price=price,
            currency="CNY",
            url=f"{site_base}/products/{slug}" if slug else site.homepage,
            available=available,
            stock=stock,
            extra=extra,
            hint_tags=list(item.get("tags") or []),
        )
        # 手工填写的原始标签补充到额外信息，便于追溯。
        offer["extra"]["raw_tags"] = item.get("tags") or []
        offers.append(offer)
    if not offers:
        raise SchemaError("xiaocao 接口没有可用商品记录")
    meta = {
        "source_url": last_url,
        "declared_total": declared_total,
        "visible_count": len(offers),
        "page_count": len(raw_pages),
        "warnings": warnings,
    }
    return CollectResult(offers=offers, raw={"pages": raw_pages}, meta=meta)
