"""公开价格识别与人工快照兜底。"""

from __future__ import annotations

import json
import math
from typing import Any

from ..config import SiteConfig
from ..errors import FetchError, SchemaError, SourceUnavailable
from ..net import request_text
from ..util import clean_text, to_float
from .base import CollectContext, CollectResult
from .listings import cards, structured
from .newapi import discover
from .scan import from_template, scan


def _offers_from_jsonld(html, page_url):
    return structured(html, page_url)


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

    cached = ctx.rules.get(url)
    methods = ["template", "jsonld", "embedded", "cards", "newapi"]
    if cached in methods:
        methods.remove(cached)
        methods.insert(0, cached)
    elif cached and cached.startswith("template/"):
        methods.insert(0, cached)
    issues = []
    for method in methods:
        try:
            if method.startswith("template/"):
                result = from_template(site, ctx, response.url, method.split("/", 1)[1])
            elif method == "template":
                result = scan(site, ctx, response)
            elif method == "newapi":
                result = discover(url, ctx)
            else:
                result = _listings(method, response, ctx, note, issues)
        except (FetchError, SchemaError, ValueError) as exc:
            issues.append(f"{method} {exc}")
            continue
        if not result or not result.offers:
            continue
        if any(o.get("kind") not in ("api_model", "api_other")
               and not _valid_price(o.get("price")) for o in result.offers):
            issues.append(f"{method} 售价无效，待核实")
            continue
        rule = "template/" + result.meta["template"] if result.meta.get("template") else method
        result.meta.update(rule=rule, reused=(cached == method))
        if cached and cached != rule:
            result.meta["review"] = f"识别规则已从 {cached} 切换到 {rule}，本轮保留旧商品，待核实"
        return result

    detail = "；".join(issues + ([note] if note else []))
    raise SourceUnavailable(
        f"未找到可核实的公开售价。{detail} 可在 manual/prices.csv 或 manual/{site.id}.json 补价。"
    )


def _valid_price(value):
    return type(value) in (float, int) and math.isfinite(value) and value > 0


def _listings(method, response, ctx, note, issues):
    rejected = 0
    if method == "cards":
        rows, rejected = cards(response.text, response.url)
    else:
        invalid = []
        rows = structured(response.text, response.url, ld=method == "jsonld", errors=invalid)
        rejected = len(invalid)
    unique = {}
    conflicts = set()
    for row in rows:
        key = row["external_id"]
        old = unique.get(key)
        if old and any(old[k] != row[k] for k in ("price", "currency", "name")):
            conflicts.add(key)
        unique[key] = row
    for key in conflicts:
        unique.pop(key)
    rejected += len(conflicts)
    if rejected:
        issues.append(f"{method} 有 {rejected} 项价格或商品信息待核实")
    if not unique:
        return None
    built = [ctx.normalizer.build_listing_offer(**row, extra={method: True})
             for row in unique.values()]
    meta = dict(source=method, note=note, source_url=response.url)
    if rejected:
        meta["review"] = issues[-1]
    return CollectResult(built, raw={"html_length": len(response.text)}, meta=meta)
