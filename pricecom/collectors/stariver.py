"""Stariver API：模型广场公开接口适配器。

公开接口：GET https://stariver.top/api/v1/model-plaza
返回的分组与模型单元格中：
- group.rate_multiplier 是分组倍率；
- token 计费模型的 pricing.*_price 是官方目录的美元/单 token 标价（乘 1e6 即美元/百万 tokens）；
- data.currency.usd_rate 是站内美元兑人民币结算汇率（截图为 6.8）；
- 你的价格（人民币/百万 tokens）= 美元标价 × 分组倍率 × usd_rate。
同一模型可能出现在多个分组；看板选取倍率最低的公开分组，同时保留全部组。
"""

from __future__ import annotations

from typing import Any

from ..config import SiteConfig
from ..errors import SchemaError
from ..net import get_json
from ..util import clean_text, safe_round, to_float
from .base import CollectContext, CollectResult

PLATFORM_VENDORS = {
    "openai": "OpenAI",
    "anthropic": "Anthropic",
    "google": "Google",
    "deepseek": "DeepSeek",
    "xai": "xAI",
    "alibaba": "Alibaba",
    "moonshot": "Moonshot",
    "kimi": "Moonshot",
    "zhipu": "Zhipu AI",
    "bytedance": "ByteDance",
    "minimax": "MiniMax",
    "meta": "Meta",
}

FIELDS = ("input_price", "output_price", "cache_read_price", "cache_write_price")
OUT_FIELDS = ("input_per_1m", "output_per_1m", "cache_read_per_1m", "cache_write_per_1m")


def _base_usd_per_m(value: Any) -> float | None:
    v = to_float(value)
    return None if v is None else v * 1_000_000


def collect(site: SiteConfig, ctx: CollectContext) -> CollectResult:
    opts = site.options
    api_url = opts.get("api_url") or "https://stariver.top/api/v1/model-plaza"
    headers = {"Accept": "application/json, text/plain, */*", "Referer": opts.get("page_url") or site.homepage}
    data, response = get_json(str(api_url), ctx.settings, request=opts.get("request"), headers=headers, sleep_fn=ctx.sleep_fn)
    if not isinstance(data, dict):
        raise SchemaError("Stariver 模型广场响应不是对象")
    if data.get("code") not in (0, "0"):
        raise SchemaError(f"Stariver 模型广场返回 code={data.get('code')!r} message={clean_text(data.get('message'))[:120]}")
    payload = data.get("data")
    if not isinstance(payload, dict):
        raise SchemaError("Stariver 模型广场缺少 data")
    groups = payload.get("groups")
    if not isinstance(groups, list) or not groups:
        raise SchemaError("Stariver 模型广场没有分组")
    currency = payload.get("currency") if isinstance(payload.get("currency"), dict) else {}
    usd_rate = to_float(currency.get("usd_rate"))
    if usd_rate is None or usd_rate <= 0:
        raise SchemaError("Stariver 接口未返回有效 usd_rate")
    currency_code = clean_text(currency.get("code")) or "CNY"

    warnings: list[str] = []
    # 先按模型名聚合所有分组单元格，保留首次出现顺序。
    model_cells: dict[str, dict[str, Any]] = {}
    for g in groups:
        if not isinstance(g, dict):
            continue
        rate = to_float(g.get("rate_multiplier"))
        group_name = clean_text(g.get("name")) or "未命名分组"
        if rate is None or rate <= 0:
            warnings.append(f"跳过分组 {group_name}：invalid rate_multiplier")
            continue
        for m in g.get("models") or []:
            if not isinstance(m, dict):
                continue
            name = clean_text(m.get("name"))
            if not name:
                continue
            entry = model_cells.setdefault(
                name,
                {"name": name, "platform": clean_text(m.get("platform") or g.get("platform")).lower(), "cells": []},
            )
            entry["cells"].append(
                {
                    "group": group_name,
                    "rate": rate,
                    "pricing": m.get("pricing") if isinstance(m.get("pricing"), dict) else {},
                    "model": m,
                }
            )
    if not model_cells:
        raise SchemaError("Stariver 模型广场没有可用模型")

    norm = ctx.normalizer
    page_url = clean_text(opts.get("page_url") or "https://stariver.top/model-plaza")
    offers: list[dict[str, Any]] = []
    for name, entry in model_cells.items():
        cells = sorted(entry["cells"], key=lambda c: (c["rate"], 0 if c["group"].lower() in ("gpt", "claude", "default") else 1, c["group"]))
        chosen = cells[0]
        rate = chosen["rate"]
        pricing = chosen["pricing"]
        platform = entry["platform"]
        vendor = PLATFORM_VENDORS.get(platform, platform.title() if platform else "Unknown")
        vendor_label = norm.vendor_label(vendor)
        billing_mode = clean_text(pricing.get("billing_mode")) or "unknown"
        groups_norm = []
        for c in entry["cells"]:
            item = {"name": c["group"], "multiplier": c["rate"]}
            if item not in groups_norm:
                groups_norm.append(item)
        clearly_text_token = (
            billing_mode == "token"
            and "image" not in name.lower()
            and to_float(pricing.get("input_price")) is not None
            and to_float(pricing.get("output_price")) is not None
        )

        base_pricing_cny: dict[str, float | None] = {}
        effective_pricing_cny: dict[str, float | None] = {}
        for src, dst in zip(FIELDS, OUT_FIELDS):
            base_usd = _base_usd_per_m(pricing.get(src))
            if base_usd is None:
                base_pricing_cny[dst] = None
                effective_pricing_cny[dst] = None
            else:
                base_pricing_cny[dst] = safe_round(base_usd * usd_rate)
                effective_pricing_cny[dst] = safe_round(base_usd * rate * usd_rate)

        common_extra: dict[str, Any] = {
            "platform": platform,
            "billing_mode": billing_mode,
            "usd_rate": usd_rate,
            "source": "Stariver 模型广场公开接口（推荐分组）",
            "official_usd_per_1m": {
                OUT_FIELDS[i]: safe_round(_base_usd_per_m(pricing.get(FIELDS[i])))
                for i in range(len(FIELDS))
                if _base_usd_per_m(pricing.get(FIELDS[i])) is not None
            },
            "raw_pricing_mode": billing_mode,
            "note": (
                f"Stariver 模型广场『你的价格』：官方美元目录价 × 分组倍率 {rate:g} × 站内汇率 {usd_rate:g}。"
                "当前展示公开推荐分组中倍率最低的组，实际扣费以你的 API Key 所属分组为准。"
            ),
        }
        if not clearly_text_token:
            offers.append(
                {
                    "external_id": f"model:{name}",
                    "name": name,
                    "category": vendor_label,
                    "kind": "api_other",
                    "url": page_url,
                    "currency": currency_code if currency_code in ("CNY", "USD") else "CNY",
                    "price": None,
                    "list_price": None,
                    "price_unit": billing_mode or "other",
                    "available": True,
                    "stock": "在列",
                    "tags": ["非文本/按次计费"],
                    "vendor": vendor,
                    "vendor_label": vendor_label,
                    "model_id": name,
                    "model_type": "other",
                    "billing": billing_mode,
                    "mainstream": False,
                    "pricing": {},
                    "list_pricing": {},
                    "multiplier": rate,
                    "group_name": chosen["group"],
                    "groups": groups_norm,
                    "min_multiplier": min(c["rate"] for c in cells),
                    "max_multiplier": max(c["rate"] for c in cells),
                    "tier_count": 1,
                    "tiers": [],
                    "extra": common_extra,
                }
            )
            continue

        # Stariver 公开接口的 pricing.intervals 通常为空；官方参考价里的阶梯在 official_pricing.intervals。
        # 看板主表使用站点展示的『你的价格』；不自行推算未展示的阶梯价，避免与站点控制台不一致。
        offer_tags: list[str] = []
        mainstream = norm.is_mainstream_model(vendor, name, "text")
        if not mainstream:
            offer_tags.append("非主榜")
        if len(groups_norm) > 1:
            offer_tags.append(f"{len(groups_norm)} 个分组")
        offers.append(
            {
                "external_id": f"model:{name}",
                "name": name,
                "category": vendor_label,
                "kind": "api_model",
                "url": page_url,
                "currency": currency_code if currency_code in ("CNY", "USD") else "CNY",
                "price": None,
                "list_price": None,
                "price_unit": "per_1m_tokens",
                "available": True,
                "stock": "在列",
                "tags": offer_tags,
                "vendor": vendor,
                "vendor_label": vendor_label,
                "model_id": name,
                "model_type": "text",
                "billing": billing_mode,
                "mainstream": mainstream,
                "pricing": effective_pricing_cny,
                "list_pricing": base_pricing_cny,
                "multiplier": rate,
                "group_name": chosen["group"],
                "groups": groups_norm,
                "min_multiplier": min(c["rate"] for c in cells),
                "max_multiplier": max(c["rate"] for c in cells),
                "tier_count": 1,
                "tiers": [],
                "extra": common_extra,
            }
        )

    meta = {
        "source_url": response.url,
        "currency": currency,
        "usd_rate": usd_rate,
        "groups_count": len([g for g in groups if isinstance(g, dict)]),
        "declared_model_count": len(offers),
        "text_token_models": sum(1 for o in offers if o["kind"] == "api_model"),
        "other_models": sum(1 for o in offers if o["kind"] == "api_other"),
        "description": clean_text(payload.get("description")),
        "warnings": warnings,
    }
    return CollectResult(offers=offers, raw=data, meta=meta)
