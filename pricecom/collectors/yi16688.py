"""16688 平台店铺公开 API 适配器（侃风/倪风 AI 源头网，shop_no=FENGZI）。"""

from __future__ import annotations

from typing import Any

from ..config import SiteConfig
from ..errors import SchemaError
from ..net import post_json
from ..util import clean_text, to_float
from .base import CollectContext, CollectResult


def collect(site: SiteConfig, ctx: CollectContext) -> CollectResult:
    opts = site.options
    base = str(opts.get("api_base") or "https://www.16688.com.cn").rstrip("/")
    shop_no = str(opts.get("shop_no") or "FENGZI")
    page_size = int(opts.get("page_size", 100))
    headers = {"Origin": base, "Referer": site.homepage}
    detail, detail_resp = post_json(
        base + "/shopApi/shop/detail", {"shop_no": shop_no}, ctx.settings, request=opts.get("request"), headers=headers, sleep_fn=ctx.sleep_fn
    )
    if not isinstance(detail, dict) or detail.get("code") not in (1, "1"):
        raise SchemaError(f"16688 店铺详情接口失败：{clean_text((detail or {}).get('msg')) if isinstance(detail, dict) else detail!r}")
    shop = detail.get("data") if isinstance(detail.get("data"), dict) else {}
    goods, goods_resp = post_json(
        base + "/shopApi/goods/list",
        {"shop_no": shop_no, "page": 1, "page_size": page_size},
        ctx.settings,
        request=opts.get("request"),
        headers=headers,
        sleep_fn=ctx.sleep_fn,
    )
    if not isinstance(goods, dict) or goods.get("code") not in (1, "1"):
        raise SchemaError(f"16688 商品列表接口失败：{clean_text((goods or {}).get('msg')) if isinstance(goods, dict) else goods!r}")
    data = goods.get("data") if isinstance(goods.get("data"), dict) else {}
    rows = data.get("list")
    if not isinstance(rows, list) or not rows:
        raise SchemaError("16688 商品列表接口返回空列表，未更新在售状态")
    category_map = opts.get("category_map") if isinstance(opts.get("category_map"), dict) else {}
    warnings: list[str] = []
    offers: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        goods_no = clean_text(row.get("goods_no"))
        name = clean_text(row.get("name"))
        price = to_float(row.get("price"))
        if not goods_no or not name or price is None:
            warnings.append(f"跳过缺少编号/名称/价格的商品：{goods_no or '?'}")
            continue
        category_no = clean_text(row.get("goods_category_no"))
        category = clean_text(category_map.get(category_no)) or clean_text(row.get("category_name"))
        qty = to_float(row.get("stock_available_quantity"))
        status = clean_text(row.get("stock_available_status"))
        if qty is None:
            available = None
        else:
            available = (qty > 0 or qty == -1) and status not in ("out", "sold_out", "off")
        if qty is not None and qty < 0:
            stock = "充足/不限"
        elif qty is not None and qty == 0:
            stock = "缺货"
        elif qty is not None:
            stock = f"有货 {int(qty)} 件"
        else:
            stock = status or ""
        extra = {
            "goods_category_no": category_no,
            "stock_available_quantity": row.get("stock_available_quantity"),
            "stock_available_status": status,
            "delivery_method": row.get("delivery_method"),
            "limit_quantity": row.get("limit_quantity"),
            "promo_tags": row.get("promo_tags"),
            "promo_tags_desc": row.get("promo_tags_desc"),
            "sales_count_text": row.get("sales_count_text"),
            "shop_no": shop.get("shop_no"),
            "shop_alias": shop.get("shop_alias"),
        }
        offer = ctx.normalizer.build_listing_offer(
            external_id=goods_no,
            name=name,
            category=category,
            price=price,
            currency="CNY",
            url=site.homepage,
            available=available,
            stock=stock,
            extra=extra,
        )
        offers.append(offer)
    if not offers:
        raise SchemaError("16688 商品列表没有可用记录")
    meta = {
        "source_url": goods_resp.url,
        "shop_name": clean_text(shop.get("name")),
        "shop_no": shop.get("shop_no"),
        "shop_alias": shop.get("shop_alias"),
        "declared_total": data.get("total"),
        "visible_count": len(offers),
        "announcement": clean_text(shop.get("announcement")),
        "warnings": warnings,
    }
    return CollectResult(offers=offers, raw={"shop": detail, "goods": goods}, meta=meta)
