"""LaoZhang API：公开模型注册表适配器。"""

from __future__ import annotations

from typing import Any

from ..config import SiteConfig
from ..errors import SchemaError
from ..net import get_json
from ..normalize import TOKEN_FIELDS
from ..util import clean_text, safe_round, to_float
from .base import CollectContext, CollectResult


def _choose_group(groups: list[dict[str, Any]]) -> dict[str, Any]:
    return sorted(
        groups,
        key=lambda g: (
            g["multiplier"],
            0 if str(g.get("name", "")).lower() == "default" else 1,
            str(g.get("name", "")),
        ),
    )[0]


def _build_model(model: dict[str, Any], norm, catalog_page: str) -> dict[str, Any] | None:
    model_id = clean_text(model.get("id"))
    if not model_id:
        return None
    vendor = clean_text(model.get("vendor")) or "Unknown"
    model_type = clean_text(model.get("type")) or "unknown"
    billing = clean_text(model.get("billing")) or ""
    vendor_label = norm.vendor_label(vendor)

    offer: dict[str, Any] = {
        "external_id": f"model:{model_id}",
        "name": model_id,
        "category": vendor_label,
        "kind": "api_other",
        "url": catalog_page,
        "currency": "USD",
        "price": None,
        "list_price": None,
        "price_unit": "other",
        "available": True,
        "stock": "在列",
        "tags": [],
        "vendor": vendor,
        "vendor_label": vendor_label,
        "model_id": model_id,
        "model_type": model_type,
        "billing": billing,
        "mainstream": norm.is_mainstream_model(vendor, model_id, model_type),
        "extra": {
            "listed_on": model.get("listed_on"),
            "model_type": model_type,
            "billing": billing,
            "endpoints": model.get("endpoints") or [],
            "billing_by_group": model.get("billing_by_group"),
            "tiers": model.get("tiers"),
        },
    }

    price = model.get("price") if isinstance(model.get("price"), dict) else {}
    can_compare_tokens = model_type == "text" and billing == "usage" and "billing_by_group" not in model
    if not can_compare_tokens:
        reason = "非文本/非按量计费模型，仅收录"
        offer["tags"] = ["其他类型"]
        offer["extra"]["note"] = reason
        offer["price_unit"] = billing or "other"
        return offer

    raw_groups = model.get("groups") if isinstance(model.get("groups"), list) else []
    groups: list[dict[str, Any]] = []
    for g in raw_groups:
        if not isinstance(g, dict):
            continue
        mult = to_float(g.get("multiplier"))
        if mult is None or mult <= 0:
            continue
        groups.append({"name": clean_text(g.get("name")) or "未命名分组", "multiplier": mult})
    if not groups:
        groups = [{"name": "default（注册表未标注，按 1 倍处理）", "multiplier": 1.0}]
    chosen = _choose_group(groups)
    multiplier = chosen["multiplier"]

    list_prices = {k: to_float(price.get(k)) for k in TOKEN_FIELDS}
    effective = norm.effective_prices(list_prices, multiplier)

    tiers_raw = model.get("tiers") if isinstance(model.get("tiers"), list) else []
    tiers: list[dict[str, Any]] = []
    for tier in tiers_raw:
        if not isinstance(tier, dict):
            continue
        tp = {k: to_float(tier.get(k)) for k in TOKEN_FIELDS}
        if all(v is None for v in tp.values()):
            continue
        tiers.append(
            {
                "min_tokens": tier.get("min_tokens"),
                "max_tokens": tier.get("max_tokens"),
                "list_pricing": tp,
                "pricing": norm.effective_prices(tp, multiplier),
            }
        )
    tiers.sort(key=lambda t: (t["min_tokens"] is None, t["min_tokens"] or 0))
    if tiers:
        list_prices = tiers[0]["list_pricing"]
        effective = tiers[0]["pricing"]

    tags: list[str] = []
    if not offer["mainstream"]:
        tags.append("非主榜")
    if len(groups) > 1:
        tags.append(f"{len(groups)} 个分组")
    if len(tiers) > 1:
        tags.append(f"阶梯价 {len(tiers)} 档")
    if effective.get("input_per_1m") is None or effective.get("output_per_1m") is None:
        tags.append("价格不完整")
    offer.update(
        {
            "kind": "api_model",
            "price_unit": "per_1m_tokens",
            "pricing": effective,
            "list_pricing": list_prices,
            "multiplier": multiplier,
            "group_name": chosen["name"],
            "groups": groups,
            "min_multiplier": min(g["multiplier"] for g in groups),
            "max_multiplier": max(g["multiplier"] for g in groups),
            "tier_count": len(tiers) or 1,
            "tiers": tiers,
            "tags": tags,
        }
    )
    return offer


def collect(site: SiteConfig, ctx: CollectContext) -> CollectResult:
    opts = site.options
    registry_url = opts.get("registry_url")
    if not registry_url:
        raise SchemaError("laozhang 适配器缺少 options.registry_url")
    data, response = get_json(
        str(registry_url), ctx.settings, request=opts.get("request"), sleep_fn=ctx.sleep_fn
    )
    if not isinstance(data, dict):
        raise SchemaError("模型注册表顶层不是对象")
    models = data.get("models")
    if not isinstance(models, list) or not models:
        raise SchemaError("模型注册表缺少非空的 models 列表")

    catalog_page = clean_text(opts.get("catalog_page") or data.get("catalog_page") or site.homepage)
    offers: list[dict[str, Any]] = []
    warnings: list[str] = []
    for raw in models:
        if not isinstance(raw, dict):
            warnings.append("跳过一条非对象模型记录")
            continue
        offer = _build_model(raw, ctx.normalizer, catalog_page)
        if offer is None:
            warnings.append("跳过缺少 id 的模型记录")
            continue
        offers.append(offer)
    if not offers:
        raise SchemaError("模型注册表中没有可解析的模型")

    meta = {
        "source_url": response.url,
        "source_generated_at": data.get("generated_at"),
        "schema": data.get("schema"),
        "registry_source": data.get("source"),
        "catalog_page": catalog_page,
        "notes": data.get("notes") or [],
        "warnings": warnings,
        "model_count": len(offers),
        "text_model_count": sum(1 for o in offers if o["kind"] == "api_model"),
        "mainstream_model_count": sum(
            1 for o in offers if o["kind"] == "api_model" and o.get("mainstream")
        ),
    }
    return CollectResult(offers=offers, raw=data, meta=meta)
