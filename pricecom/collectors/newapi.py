"""New API 公开标准价。只解析明确的线性单价，不执行站点表达式。"""

import json
import math
import re
from urllib.parse import urljoin

from ..errors import FetchError, SchemaError
from ..net import request_text
from ..util import safe_round, to_float
from .base import CollectResult


def number(value):
    n = to_float(value)
    if n is None or not math.isfinite(n) or n < 0:
        raise ValueError("无效价格或倍率")
    return n


def token_prices(row, fx):
    expr = row.get("billing_expr")
    if expr or row.get("billing_mode") == "tiered_expr":
        tiers = re.findall(r'tier\(\s*"([^"]+)"\s*,\s*([^()]+)\)', expr or "")
        if not tiers or len(tiers) != expr.count("tier("):
            raise ValueError("无法识别档位")
        for label, body in tiers:
            values = {}
            for term in body.split("+"):
                match = re.fullmatch(r"\s*(p|c|cr|cc|cc1h)\s*\*\s*([\d.]+)\s*", term)
                if not match or match[1] in values:
                    raise ValueError("无法识别单价")
                values[match[1]] = number(match[2]) * fx
            yield label, values
    else:
        base = number(row.get("model_ratio")) * 2 * fx
        values = {"p": base, "c": base * number(row.get("completion_ratio"))}
        for key, field in (("cr", "cache_ratio"), ("cc", "create_cache_ratio")):
            if row.get(field) is not None:
                values[key] = base * number(row[field])
        yield "standard", values


def build(row, vendors, ratios, currency, fx, page, norm):
    name = row["model_name"].strip()
    groups = [{"name": g, "multiplier": number(ratios[g])}
              for g in row["enable_groups"] if g in ratios]
    if not name or not groups or row["quota_type"] not in (0, 1):
        raise ValueError("缺少模型、分组或计费类型")
    groups.sort(key=lambda g: (g["multiplier"], g["name"] != "default"))
    rate = groups[0]["multiplier"]
    vendor = vendors.get(row.get("vendor_id")) or row.get("owner_by") or "Unknown"
    label = norm.vendor_label(vendor)
    offer = dict(external_id="model:" + name, name=name, model_id=name, vendor=vendor,
                 vendor_label=label, category=label, url=page, currency=currency,
                 available=True, stock="在列", tags=[], kind="api_other", mainstream=False,
                 model_type="other", groups=groups, group_name=groups[0]["name"],
                 multiplier=rate, min_multiplier=rate, max_multiplier=groups[-1]["multiplier"],
                 extra={"billing_expr": row.get("billing_expr"), "exchange_rate": fx})
    expr = row.get("billing_expr") or ""
    image = re.fullmatch(r'tier\("image",\s*fixed\(([\d.]+)\)\)\s*\*\s*image_count', expr)
    if image or (row["quota_type"] == 1 and not expr):
        price = number(image[1] if image else row.get("model_price")) * fx
        unit = "per_image" if image else "per_request"
        return dict(offer, billing=unit, price_unit=unit,
                    price=safe_round(price * rate), list_price=safe_round(price))

    tiers = []
    for title, values in token_prices(row, fx):
        prices = dict(input_per_1m=values["p"], output_per_1m=values["c"],
                      cache_read_per_1m=values.get("cr"), cache_write_per_1m=values.get("cc"))
        tiers.append(dict(label=title, list_pricing=prices, pricing=norm.effective_prices(prices, rate)))
    limit = re.search(r"len\s*(<=?)\s*(\d+)", expr)
    if limit and len(tiers) == 2:
        end = int(limit[2]) - int(limit[1] == "<")
        tiers[0]["max_tokens"] = end
        tiers[1]["min_tokens"] = end + 1
    if expr:
        offer["tags"].append("首档 " + tiers[0]["label"])
    if not re.search(r"image|embedding|rerank|audio|video|tts|whisper", name, re.I):
        offer.update(kind="api_model", model_type="text",
                     mainstream=norm.is_mainstream_model(vendor, name, "text"))
    return dict(offer, price=None, list_price=None, price_unit="per_1m_tokens", billing="usage",
                tier_count=len(tiers), tiers=tiers, pricing=tiers[0]["pricing"],
                list_pricing=tiers[0]["list_pricing"])


def discover(url, ctx):
    def fetch(path):
        response = request_text(urljoin(url, path), ctx.settings,
                                request={"retries": 0}, sleep_fn=ctx.sleep_fn)
        return json.loads(response.text)

    try:
        catalog = fetch("/api/pricing")
    except (FetchError, json.JSONDecodeError):
        return None
    if not isinstance(catalog, dict) or catalog.get("success") is not True:
        return None
    rows, ratios = catalog.get("data"), catalog.get("group_ratio")
    if not isinstance(rows, list) or not rows or not isinstance(ratios, dict):
        return None
    try:
        status = fetch("/api/status")["data"]
        currency = status["quota_display_type"]
        fx = number(status["usd_exchange_rate"]) if currency == "CNY" else 1
        if currency not in ("USD", "CNY") or not fx:
            raise ValueError
    except (KeyError, TypeError, ValueError) as exc:
        raise SchemaError("New API 无法确认显示币种或汇率") from exc
    vendors = {v["id"]: v["name"] for v in catalog.get("vendors") or []
               if isinstance(v, dict) and "id" in v and "name" in v}
    offers = []
    skipped = []
    for index, row in enumerate(rows):
        try:
            offers.append(build(row, vendors, ratios, currency, fx,
                                urljoin(url, "/pricing"), ctx.normalizer))
        except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
            skipped.append(index + 1)
    if not offers:
        raise SchemaError("New API 未发现可识别的模型价格")
    return CollectResult(offers, raw=catalog, meta={"source": "newapi", "skipped": skipped,
                                                    "source_url": urljoin(url, "/api/pricing")})
