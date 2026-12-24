import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pricecom.collectors.base import CollectContext, CollectResult
from pricecom.collectors.listings import cards, structured
from pricecom.collectors.probe import collect
from pricecom.config import SiteConfig, load_config
from pricecom.db import Store
from pricecom.errors import SchemaError
from pricecom.net import HttpResponse
from pricecom.normalize import Normalizer
from pricecom.service import collect_all

URL = "https://demo.example/"
JSON = """<script id="__NEXT_DATA__" type="application/json">
{"props":{"products":[{"id":1,"name":"ChatGPT Plus 月卡","price":199,"salePrice":39,"url":"/1"},
{"id":2,"name":"Claude Pro","price":"$9.50","stock":123}]}}</script>"""


def card(n, price, extra=""):
    return f"""<article class="product-card"><a href="/{n}"><h3>套餐 {n}</h3></a>
        <del class="price">¥999</del><span class="sold">已售 100</span>
        <div class="price">{price}</div>{extra}</article>"""


class DiscoveryTests(unittest.TestCase):
    def test_embedded(self):
        rows = structured(JSON, URL, False)
        self.assertEqual([(r["price"], r["currency"]) for r in rows], [(39, "CNY"), (9.5, "USD")])
        self.assertEqual(rows[0]["url"], URL + "1")
        self.assertFalse(structured('<script>window.products = [{"id":1,"name":"X","stock":99,"oldPrice":100}]</script>', URL, False))

    def test_cards(self):
        html = card(1, "<b>¥</b>39.00") + card(2, "$18") + card(3, "库存 90")
        html += card(4, "123") + card(5, "¥5", '<div class="price">¥99</div>')
        rows, skipped = cards(html, URL)
        self.assertEqual(skipped, 3)
        self.assertEqual([(r["name"], r["price"], r["url"]) for r in rows],
                         [("套餐 1", 39, URL + "1"), ("套餐 2", 18, URL + "2")])
        self.assertFalse(cards(card(1, "¥39"), URL)[0])

    def test_precedence_and_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            ctx = CollectContext({}, Normalizer({}), Path(tmp))
            site = SiteConfig("demo", "Demo", URL, "probe")
            result = CollectResult([dict(price=19)], meta=dict(template="haocunai"))
            with patch("pricecom.collectors.probe.request_text", return_value=HttpResponse(200, URL, JSON)), \
                 patch("pricecom.collectors.probe.scan", return_value=result) as scan:
                first = collect(site, ctx)
                self.assertEqual(first.meta["rule"], "template/haocunai")
                ctx.rules[URL] = first.meta["rule"]
                with patch("pricecom.collectors.probe.from_template", return_value=result):
                    self.assertTrue(collect(site, ctx).meta["reused"])
                self.assertEqual(scan.call_count, 1)
                scan.return_value = None
                with patch("pricecom.collectors.probe.from_template", side_effect=SchemaError("旧接口失效")):
                    self.assertEqual(collect(site, ctx).meta["rule"], "embedded")

    def test_custom_layout(self):
        html = "".join(f'<div class="tile"><a href="/p/{n}"><div class="productTitle">套餐 {n}</div></a>'
                       f'<div class="priceBox"><span class="oldPrice">¥888</span>'
                       f'<div class="salePrice">￥{n}.00</div></div></div>' for n in (10, 20))
        rows, rejected = cards(html, URL)
        self.assertEqual(rejected, 0)
        self.assertEqual([r["price"] for r in rows], [10, 20])

    def test_reuse_across_runs_and_rescan(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shutil.copytree(Path(__file__).resolve().parents[1] / "config", root / "config")
            (root / "config/urls.txt").write_text(URL, encoding="utf8")
            page = HttpResponse(200, URL, JSON)
            with patch("pricecom.collectors.probe.request_text", return_value=page), \
                 patch("pricecom.collectors.probe.scan", return_value=None) as scan:
                self.assertEqual(collect_all(root).outcomes[0]["count"], 2)
                page.text = JSON.replace("39", "49")
                self.assertEqual(collect_all(root).outcomes[0]["stats"]["price_up"], 1)
                self.assertEqual(scan.call_count, 1)
                page.text = card(1, "¥49") + card(2, "¥50")
                result = collect_all(root).outcomes[0]
                self.assertEqual(scan.call_count, 2)
                self.assertEqual(result["status"], "suspect")
                self.assertEqual(result["stats"]["delisted"], 0)
                with Store(load_config(root).db_path) as store:
                    latest = store.last_successful_run(result["station_id"])
                    self.assertEqual(json.loads(latest["meta_json"])["rules"][URL], "cards")
