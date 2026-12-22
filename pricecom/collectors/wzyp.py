"""链动小铺（wzyp.cn）公开店铺 API 适配器。

riseming.me（小铭 AI 铺）公开首页被 Cloudflare 人机验证拦截，但页面上的每个商品
都链接到 https://wzyp.cn/item/<goods_key>，属于同一店铺（token=WKGX1NT7）。
本适配器直接读取链动小铺公开店铺接口：
- POST /shopApi/Shop/info
- POST /shopApi/Shop/categoryList
- POST /shopApi/Shop/goodsList（goods_type=card）
"""

from __future__ import annotations

from typing import Any

from ..config import SiteConfig
from ..errors import SchemaError
from ..net import post_json
from ..util import clean_text, to_float
from .base import CollectContext, CollectResult


def collect(site: SiteConfig, ctx: CollectContext) -> CollectResult:
    opts = site.options
    base = str(opts.get("api_base") or "https://wzyp.cn").rstrip("/")
    token = str(opts.get("shop_token") or "")
    if not token:
        raise SchemaError("wzyp 适配器缺少 options.shop_token")
    goods_type = str(opts.get("goods_type") or "card")
    category_id = opts.get("category_id", 0)
    page_size = int(opts.get("page_size", 100))
    max_pages = int(opts.get("max_pages", 20))
    headers = {
        "Origin": base,
        "Referer": str(opts.get("shop_url") or site.homepage),
        "Accept": "application/json, text/plain, */*",
        "Content-Type": "application/json",
    }
    req = opts.get("request")

    def call(path: str, payload: dict[str, Any]) -> tuple[Any, Any]:
        data, response = post_json(base + path, payload, ctx.settings, request=req, headers=headers, sleep_fn=ctx.sleep_fn)
        if not isinstance(data, dict) or data.get("code") not in (1, "1"):
            raise SchemaError(f"链动小铺接口 {path} 返回异常：{clean_text((data or {}).get('msg')) if isinstance(data, dict) else data!r}")
        return data, response

    info, _ = call("/shopApi/Shop/info", {"token": token})
    shop_info = info.get("data") if isinstance(info.get("data"), dict) else {}
    categories_raw: Any = []
    categories: list[Any] = []
    try:
        category_resp, _ = call("/shopApi/Shop/categoryList", {"token": token, "goods_type": goods_type})
        categories_raw = category_resp
        categories = category_resp.get("data") if isinstance(category_resp.get("data"), list) else []
    except Exception:
        categories = []
    category_names = {str(c.get("id")): clean_text(c.get("name")) for c in categories if isinstance(c, dict)}

    raw_pages: list[Any] = []
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    declared_total: int | None = None
    warnings: list[str] = []
    last_url = ""
    page = 1
    while page <= max_pages:
        data, response = call(
            "/shopApi/Shop/goodsList",
            {
                "token": token,
                "keywords": "",
                "category_id": category_id,
                "goods_type": goods_type,
                "current": page,
                "pageSize": page_size,
            },
        )
        last_url = response.url
        raw_pages.append(data)
        payload = data.get("data") if isinstance(data.get("data"), dict) else {}
        rows = payload.get("list") if isinstance(payload.get("list"), list) else []
        if isinstance(payload.get("total"), (int, float)):
            declared_total = int(payload["total"])
        if page == 1 and not rows:
            raise SchemaError("链动小铺商品列表为空，未更新在售状态")
        new_count = 0
        for row in rows:
            if not isinstance(row, dict):
                continue
            key = clean_text(row.get("goods_key"))
            if not key or key in seen:
                continue
            seen.add(key)
            items.append(row)
            new_count += 1
        if not rows or new_count == 0:
            break
        if declared_total is not None and len(items) >= declared_total:
            break
        if len(rows) < page_size and declared_total is None:
            break
        page += 1
    else:
        warnings.append(f"达到最大翻页数 {max_pages}，可能未取完")

    offers: list[dict[str, Any]] = []
    for item in items:
        key = clean_text(item.get("goods_key"))
        name = clean_text(item.get("name"))
        price = to_float(item.get("price"))
        if not name or price is None:
            warnings.append(f"跳过缺少名称/价格的商品：{key or '?'}")
            continue
        cat = item.get("category") if isinstance(item.get("category"), dict) else {}
        raw_category = clean_text(cat.get("name")) or category_names.get(str(cat.get("id")), "")
        # 链动小铺的分类名常混写多个品牌（“Gork/Claude”“gmail邮箱/gemini”）；仅取第一段做品牌兜底，
        # 避免把所有 Claude 或 Gemini 类目下的无关商品串成同一品牌；展示仍保留原始分类名。
        classification_category = raw_category.replace("｜", "|").replace("／", "/").split("|")[0].split("/")[0].strip()
        ext = item.get("extend") if isinstance(item.get("extend"), dict) else {}
        stock_count = to_float(ext.get("stock_count"))
        if stock_count is None:
            available = None
            stock = "库存未知"
        elif stock_count > 0:
            available = True
            stock = f"有货 {int(stock_count)} 件"
        else:
            available = False
            stock = "缺货/待补货"
        extra = {
            "goods_type": item.get("goods_type"),
            "category_id": cat.get("id"),
            "shop_token": token,
            "shop_nickname": (item.get("user") or {}).get("nickname") if isinstance(item.get("user"), dict) else "",
            "stock_count": ext.get("stock_count"),
            "show_stock_type": ext.get("show_stock_type"),
            "limit_count": ext.get("limit_count"),
            "source": "链动小铺公开店铺接口",
        }
        offer = ctx.normalizer.build_listing_offer(
            external_id=key,
            name=name,
            category=classification_category or raw_category,
            price=price,
            currency="CNY",
            url=clean_text(item.get("link")) or str(opts.get("shop_url") or site.homepage),
            available=available,
            stock=stock,
            extra=extra,
        )
        offer["category"] = raw_category
        offer["extra"]["raw_category"] = raw_category
        offers.append(offer)
    if not offers:
        raise SchemaError("链动小铺没有可用商品记录")
    meta = {
        "source_url": last_url,
        "shop_nickname": clean_text(shop_info.get("nickname")),
        "shop_link": clean_text(shop_info.get("link")),
        "declared_goods_count": shop_info.get("goods_count"),
        "declared_total": declared_total,
        "visible_count": len(offers),
        "page_count": len(raw_pages),
        "categories_count": len(categories),
        "warnings": warnings,
    }
    return CollectResult(offers=offers, raw={"shop": info, "categories": categories_raw, "pages": raw_pages}, meta=meta)
