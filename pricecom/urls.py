"""网址清单、站点匹配与人工报价。"""
from __future__ import annotations

import csv
import hashlib
import math
import re
from dataclasses import replace
from urllib.parse import urlsplit

from .config import SiteConfig
from .errors import ConfigError


def canonical(value):
    value = value.strip()
    try:
        parts = urlsplit(value)
        host = parts.hostname
        port = parts.port
        if (parts.scheme not in ("http", "https") or not host or parts.username is not None
                or "\\" in value or any(c.isspace() for c in value)):
            raise ValueError
    except ValueError:
        raise ConfigError("请填写完整的公开 http(s) 网址，不含账号、密码或空格") from None
    netloc = f"[{host}]" if ":" in host else host
    if port is not None and (parts.scheme, port) not in (("http", 80), ("https", 443)):
        netloc += f":{port}"
    return parts._replace(netloc=netloc, path=parts.path or "/", fragment="").geturl()


def identity(url):
    parts = urlsplit(url)
    if parts.netloc == "www.16688.com.cn":
        match = re.match(r"^/shop/([a-zA-Z0-9_-]+)(?:/|$)", parts.path)
        if match:
            return parts.netloc, match[1]
    return parts.netloc, ""


def resolve_sites(path, templates):
    known = {identity(canonical(s.homepage)): s for s in templates}
    if len(known) != len(templates):
        raise ConfigError("sites.yaml 中存在重复站点模板")
    groups = {}
    for n, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        line = line.strip()
        paused = line.startswith("#")
        if paused:
            line = line[1:].strip()
            if not line.lower().startswith(("http:", "https:")):
                if "://" in line:
                    raise ConfigError(f"urls.txt 第 {n} 行暂停网址格式错误")
                continue
        if not line:
            continue
        try:
            url = canonical(line)
        except ConfigError as exc:
            raise ConfigError(f"urls.txt 第 {n} 行：{exc}") from exc
        pages = groups.setdefault(identity(url), {})
        if url in pages and pages[url] != paused:
            raise ConfigError(f"urls.txt 第 {n} 行与同一网址的启停状态冲突")
        pages[url] = paused

    sites = []
    for key, pages in groups.items():
        host, shop = key
        active = tuple(u for u in pages if not pages[u])
        paused = tuple(u for u in pages if pages[u])
        site = known.get(key)
        if not site:
            sid = "web_" + hashlib.sha256(repr(key).encode()).hexdigest()[:16]
            site = SiteConfig(sid, host + ("/" + shop if shop else ""), (active or paused)[0],
                              "yi16688" if shop else "probe",
                              options={"shop_no": shop} if shop else {})
        sites.append(replace(site, enabled=bool(active), pages=active, paused=paused))
    if len({s.id for s in sites}) != len(sites):
        raise ConfigError("网址生成的站点 ID 与已有站点冲突")
    return sites


def read_prices(root):
    path = root / "manual" / "prices.csv"
    prices = {}
    if not path.exists():
        return prices
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f, strict=True)
        if not {"网址", "商品名称", "价格"}.issubset(reader.fieldnames or []):
            raise ConfigError("prices.csv 表头需要网址、商品名称、价格")
        for row in reader:
            if not any(row.values()):
                continue
            try:
                if None in row:
                    raise ValueError
                fields = {k: (v or "").strip() for k, v in row.items()}
                url = canonical(fields["网址"])
                name = fields["商品名称"]
                price = float(fields["价格"])
                currency = fields.get("币种", "").upper() or "CNY"
                if not name or not math.isfinite(price) or price < 0 or currency not in ("USD", "CNY"):
                    raise ValueError
                ext = fields.get("商品ID") or "csv:" + name
                target = prices.setdefault(url, {})
                if ext in target:
                    raise ValueError
                target[ext] = dict(external_id=ext, name=name, price=price, currency=currency,
                                   category=fields.get("分类", ""), url=url,
                                   extra={"manual": True, "note": fields.get("备注", "")})
            except (ValueError, ConfigError) as exc:
                raise ConfigError(f"prices.csv 第 {reader.line_num} 行网址、商品、价格、币种或重复 ID 有误") from exc
    return prices
