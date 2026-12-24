"""只解析网页中明示的商品与售价，不执行页面脚本。"""
import json
import math
import re
from collections import defaultdict
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

from ..util import clean_text


def amount(value, currency=None, *, require_unit=False):
    text = clean_text(value)
    match = re.fullmatch(
        r"(?:售价|现价|价格|Price)?\s*[:：]?\s*(CNY|RMB|USD|US\$|[¥￥$])?\s*"
        r"(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d+))?\s*(元|CNY|USD)?", text, re.I
    )
    if not match:
        return None
    prefix, integer, fraction, suffix = match.groups()
    units = {clean_text(u).upper() for u in (currency, prefix, suffix) if u}
    if require_unit and not units:
        return None
    if units <= {"CNY", "RMB", "¥", "￥", "元"}:
        code = "CNY"
    elif units <= {"USD", "$", "US$"}:
        code = "USD"
    else:
        return None
    price = float(integer.replace(",", "") + "." + (fraction or "0"))
    return (price, code) if math.isfinite(price) and price > 0 else None


def link(base, href):
    if not isinstance(href, str) or not href.strip() or href.strip().startswith("#"):
        return None
    try:
        target = urljoin(base, href.strip())
        parts = urlsplit(target)
        if parts.scheme in ("http", "https") and parts.hostname and parts.username is None:
            return target
    except ValueError:
        pass
    return None


def documents(html, ld):
    for match in re.finditer(r"<script\b([^>]*)>(.*?)</script\s*>", html, re.I | re.S):
        attrs, text = match.groups()
        if ("application/ld+json" in attrs.lower()) != ld:
            continue
        text = text.strip()
        if not ld:
            # 仅接受 JSON 字面量，跳过任意 JS 表达式。
            text = re.sub(r"^(?:window\.)?(?:__INITIAL_STATE__|__NEXT_DATA__|__NUXT__|products)\s*=\s*",
                          "", text).rstrip(";")
        if not text.startswith(("{", "[")):
            continue
        try:
            yield json.loads(text)
        except (ValueError, RecursionError):
            continue


PRODUCTS = {"product", "products", "productlist", "goods", "goodslist", "commodities", "items"}


def product_nodes(doc, ld):
    stack = [(doc, "")]
    while stack:
        obj, key = stack.pop()
        if isinstance(obj, list):
            stack.extend((value, key) for value in reversed(obj))
        elif isinstance(obj, dict):
            kind = obj.get("@type")
            product = kind == "Product" or isinstance(kind, list) and "Product" in kind
            candidate = product if ld else key in PRODUCTS or "sku" in obj or "productId" in obj
            if candidate:
                yield obj
            stack.extend((v, k.lower().replace("_", "")) for k, v in obj.items()
                         if isinstance(v, (list, dict)))


def structured(html, base, ld=True, errors=None):
    rows = []
    for doc in documents(html, ld):
        for node in product_nodes(doc, ld):
            name = node.get("name") or node.get("title") or node.get("productName")
            if not isinstance(name, str) or not name.strip():
                continue
            offers = node.get("offers") if ld else node
            if isinstance(offers, dict):
                offers = [offers]
            if not isinstance(offers, list):
                continue
            for i, offer in enumerate(offers):
                if not isinstance(offer, dict):
                    continue
                field = next((k for k in ("salePrice", "sale_price", "currentPrice", "price")
                              if k in offer), None)
                if not field:
                    continue
                currency = offer.get("priceCurrency") or offer.get("currency") or node.get("currency")
                money = amount(offer[field], currency)
                if not money:
                    if errors is not None:
                        errors.append(name)
                    continue
                href = link(base, offer.get("url") or node.get("url") or node.get("link"))
                sku = offer.get("sku") or node.get("sku") or node.get("productId") or node.get("id")
                if not ld and not (sku or href):
                    continue
                ident = str(sku or (href if not ld else None) or f"{name}#{i}")
                rows.append(dict(external_id=ident, name=clean_text(name),
                                 category=clean_text(node.get("category") or node.get("brand")),
                                 price=money[0], currency=money[1], url=href or base))
    return rows


VOID = set("area base br col embed hr img input link meta param source track wbr".split())
IGNORE = re.compile(r"(?:^|[-_ ])(?:old|original|list-price|market|compare|strike|sold|stock|inventory|sales|discount|hidden|was|msrp|cost|regular-price|line-through)(?:$|[-_ ])")
CARD = re.compile(r"^(?:(?:product|goods|commodity|item|sku)(?:[-_](?:item|card|box|cell))?|card)$")


class Cards(HTMLParser):
    """按同一父节点下重复出现的卡片分组，名称与价格只在卡片内配对。"""

    def __init__(self):
        super().__init__()
        self.stack = []
        self.groups = defaultdict(list)
        self.serial = 0

    def handle_starttag(self, tag, attrs):
        attr = dict(attrs)
        css = re.sub(r"([a-z])([A-Z])", r"\1-\2", attr.get("class") or "").lower()
        self.serial += 1
        parent = self.stack[-1] if self.stack else {}
        ignore = (parent.get("ignore") or tag in ("s", "del", "strike", "script", "style", "template")
                  or "hidden" in attr or IGNORE.search(css)
                  or re.search(r"line-through|display\s*:\s*none", attr.get("style") or "", re.I))
        card = parent.get("card")
        marker = next((x for x in css.split() if CARD.fullmatch(x)), None)
        if not ignore and (marker or tag in ("article", "li", "div", "section", "a")):
            # 先收集候选容器，闭合时将子元素的信息汇总给父级。
            card = dict(names=[], prices=[], links=[], sku=attr.get("data-product-id") or attr.get("data-id"))
            group = marker or (css.split() or [""])[0]
            self.groups[parent.get("serial"), tag, group].append(card)
        field = parent.get("field")
        if card and not ignore:
            if tag == "a" and attr.get("href"):
                card["links"].append(attr["href"])
            tokens = set(re.split(r"[-_\s]+", css))
            if ("price" in tokens and not {"box", "wrap", "row", "container"} & tokens) or attr.get("itemprop") == "price":
                field = "prices"
            elif tag in ("h1", "h2", "h3", "h4", "h5") or {"name", "title"} & tokens or attr.get("itemprop") == "name":
                field = "names"
            if field and (field != parent.get("field") or card is not parent.get("card")):
                card[field].append([attr.get("content") or ""])
        if tag not in VOID:
            self.stack.append(dict(tag=tag, ignore=ignore, field=field, card=card, serial=self.serial))

    def handle_data(self, data):
        if self.stack:
            frame = self.stack[-1]
            if not frame["ignore"] and frame["field"]:
                frame["card"][frame["field"]][-1].append(data)

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i]["tag"] == tag:
                while len(self.stack) > i:
                    child = self.stack.pop()
                    if not self.stack or child["ignore"]:
                        continue
                    parent = self.stack[-1]
                    outer, inner = parent["card"], child["card"]
                    if outer and inner and outer is not inner:
                        outer["links"].extend(inner["links"])
                        for key in ("names", "prices"):
                            if parent["field"] == key and inner[key]:
                                outer[key][-1].extend(inner[key][0])
                                outer[key].extend(inner[key][1:])
                            else:
                                outer[key].extend(inner[key])
                break


def cards(html, base):
    parser = Cards()
    parser.feed(html)
    rows = []
    rejected = 0
    for group in parser.groups.values():
        if len(group) < 2 or not any(c["prices"] and c["names"] and c["links"] for c in group):
            continue
        for card in group:
            names = {clean_text("".join(parts)) for parts in card["names"]} - {""}
            prices = {amount("".join(parts), require_unit=True) for parts in card["prices"]}
            links = {link(base, href) for href in card["links"]} - {None}
            if len(names) != 1 or len(prices) != 1 or None in prices or len(links) != 1:
                rejected += 1
                continue
            url = links.pop()
            price, currency = prices.pop()
            rows.append(dict(external_id=card["sku"] or url, name=names.pop(), price=price,
                             currency=currency, category="", url=url))
    return rows, rejected
