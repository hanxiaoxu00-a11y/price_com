"""公开页面探测与人工快照兜底。

适用于没有专用适配器的新站点：
1. 若存在 manual/{site_id}.json，则读取用户手工整理的快照并入库；
2. 否则请求首页，尝试从 JSON-LD 的 Product/Offer 解析明示价格；
3. 尝试同站 New API 公开价目，不猜测价格，不绕过验证。
"""

from __future__ import annotations

import json
from typing import Any
from urllib.parse import urljoin

from ..config import SiteConfig
from ..errors import SchemaError, SourceUnavailable
from ..net import request_text
from ..util import clean_text, to_float
from .base import CollectContext, CollectResult
from .newapi import discover


def _iter_jsonld_products(html: str):
    import re

    for match in re.finditer(
        r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', html, re.I | re.S
    ):
        block = match.group(1).strip()
        try:
            data = json.loads(block)
        except json.JSONDecodeError:
            continue
        stack = [data]
        while stack:
            node = stack.pop()
            if isinstance(node, list):
                stack.extend(node)
            elif isinstance(node, dict):
                if node.get("@graph"):
                    stack.append(node["@graph"])
                yield node


def _offers_from_jsonld(html: str, page_url: str) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    for node in _iter_jsonld_products(html):
        node_type = node.get("@type")
        types = node_type if isinstance(node_type, list) else [node_type]
        if "Product" not in types:
            continue
        name = clean_text(node.get("name"))
        offers = node.get("offers")
        if not name or not offers:
            continue
        if isinstance(offers, dict):
            offers = [offers]
        for i, offer in enumerate(offers if isinstance(offers, list) else []):
            if not isinstance(offer, dict):
                continue
            price = to_float(offer.get("price") or offer.get("lowPrice"))
            if price is None:
                continue
            currency = clean_text(offer.get("priceCurrency")) or "CNY"
            found.append(
                {
                    "external_id": str(node.get("sku") or offer.get("sku") or f"{name}#{i}"),
                    "name": name,
                    "category": clean_text(node.get("category") or node.get("brand") or ""),
                    "price": price,
                    "currency": currency,
                    "url": clean_text(offer.get("url")) or page_url,
                    "kind": "other",
                }
            )
    return found


def _load_manual(site: SiteConfig, ctx: CollectContext) -> list[dict[str, Any]] | None:
    template = (ctx.normalizer.catalog.get("manual") or {}).get("file_template") or "manual/{site_id}.json"
    path = ctx.root / template.format(site_id=site.id)
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SchemaError(f"人工快照无法读取：{path}：{exc}") from exc
    rows = data.get("offers") if isinstance(data, dict) else data
    if not isinstance(rows, list):
        raise SchemaError(f"人工快照格式错误：{path} 应为列表或含 offers 列表的对象")
    offers: list[dict[str, Any]] = []
    norm = ctx.normalizer
    for i, row in enumerate(rows):
        if not isinstance(row, dict):
            raise SchemaError(f"人工快照第 {i + 1} 条不是对象")
        name = clean_text(row.get("name"))
        if not name:
            raise SchemaError(f"人工快照第 {i + 1} 条缺少 name")
        ext = str(row.get("external_id") or row.get("id") or f"manual:{i + 1}:{name}")
        kind = row.get("kind")
        if kind in ("account", "api_credit", "service", "other"):
            price = to_float(row.get("price"))
            if price is None:
                raise SchemaError(f"人工快照第 {i + 1} 条缺少 price")
            offer = norm.build_listing_offer(
                external_id=ext,
                name=name,
                category=str(row.get("category") or ""),
                price=price,
                currency=str(row.get("currency") or "CNY"),
                url=str(row.get("url") or site.homepage),
                available=row.get("available"),
                stock=str(row.get("stock") or ""),
                extra={"manual": True, "note": row.get("note")},
            )
            if kind == "other":
                offer["kind"] = "other"
                offer["comparable"] = False
                offer["bucket"] = ""
            if kind == "account" and row.get("duration_months") is not None:
                offer["duration_months"] = float(row["duration_months"])
                offer["tags"] = [t for t in offer.get("tags", []) if not t.endswith("个月")]
                offer["tags"].append(f"{offer['duration_months']:g} 个月")
            if kind == "api_credit" and row.get("face_value") is not None:
                offer["face_value"] = float(row["face_value"])
            offers.append(offer)
        else:
            # 也允许人工填写 api_model 的每百万 tokens 价格（统一按美元录入）。
            if kind not in (None, "api_model"):
                raise SchemaError(f"人工快照第 {i + 1} 条 kind 不受支持：{kind!r}")
            pricing = row.get("pricing")
            if not isinstance(pricing, dict):
                raise SchemaError(f"人工快照第 {i + 1} 条 kind={kind!r} 需要 pricing 字典或使用 account/api_credit/service/other")
            currency = str(row.get("currency") or "USD").upper()
            if currency != "USD":
                raise SchemaError(
                    f"人工快照第 {i + 1} 条 api_model 的 currency 必须是 USD（当前模型价统一以美元录入，看板再按配置汇率折算）"
                )
            prices = norm.effective_prices(pricing, 1.0)
            if prices.get("input_per_1m") is None or prices.get("output_per_1m") is None:
                raise SchemaError(f"人工快照第 {i + 1} 条缺少 input_per_1m/output_per_1m")
            vendor = clean_text(row.get("vendor")) or "Unknown"
            offer = {
                "external_id": ext,
                "name": name,
                "category": norm.vendor_label(vendor),
                "kind": "api_model",
                "url": str(row.get("url") or site.homepage),
                "currency": currency,
                "price": None,
                "list_price": None,
                "price_unit": "per_1m_tokens",
                "available": True,
                "stock": "",
                "tags": ["人工快照"],
                "vendor": vendor,
                "vendor_label": norm.vendor_label(vendor),
                "model_id": clean_text(row.get("model_id")) or name,
                "model_type": "text",
                "billing": "usage",
                "mainstream": norm.is_mainstream_model(
                    vendor, clean_text(row.get("model_id")) or name, "text"
                ),
                "pricing": prices,
                "list_pricing": dict(prices),
                "multiplier": 1.0,
                "group_name": "人工快照",
                "groups": [{"name": "人工快照", "multiplier": 1.0}],
                "min_multiplier": 1.0,
                "max_multiplier": 1.0,
                "tier_count": 1,
                "tiers": [],
                "extra": {"manual": True, "note": row.get("note")},
            }
            offers.append(offer)
    if not offers:
        raise SchemaError(f"人工快照为空：{path}")
    return offers


def collect(site: SiteConfig, ctx: CollectContext) -> CollectResult:
    opts = site.options
    manual = None if site.pages and opts.get("url") else _load_manual(site, ctx)
    if manual is not None:
        return CollectResult(
            offers=manual,
            raw={"source": "manual", "count": len(manual)},
            meta={"source": "manual", "note": opts.get("note") or ""},
        )

    url = str(opts.get("url") or site.homepage)
    note = clean_text(opts.get("note"))
    try:
        response = request_text(
            url, ctx.settings, request=opts.get("request"), sleep_fn=ctx.sleep_fn
        )
    except SourceUnavailable as exc:
        detail = f"；{note}" if note else ""
        raise SourceUnavailable(f"{exc}{detail}") from exc

    offers = _offers_from_jsonld(response.text, response.url)
    if offers:
        built: list[dict[str, Any]] = []
        for row in offers:
            built.append(
                ctx.normalizer.build_listing_offer(
                    external_id=row["external_id"],
                    name=row["name"],
                    category=row["category"],
                    price=row["price"],
                    currency=row["currency"],
                    url=row["url"],
                    extra={"jsonld": True},
                )
            )
        return CollectResult(
            offers=built,
            raw={"html_length": len(response.text)},
            meta={"source": "jsonld", "note": note, "source_url": response.url},
        )

    result = discover(url, ctx)
    if result:
        return result
    detail = f"（{note}）" if note else ""
    raise SourceUnavailable(
        f"公开页面可访问，但未发现可直接解析的价格（可能是 JS 渲染、需登录或业务非零售）{detail}。"
        f"可在 manual/prices.csv 或 manual/{site.id}.json 提供人工整理的快照后重试。"
    )
