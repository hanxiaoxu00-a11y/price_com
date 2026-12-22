from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from pricecom.collectors import haocunai, laozhang, probe
from pricecom.collectors.base import CollectContext, CollectResult
from pricecom.config import SiteConfig, load_config
from pricecom.errors import SourceUnavailable
from pricecom.normalize import Normalizer
from pricecom.net import HttpResponse

ROOT = Path(__file__).resolve().parent.parent


def make_ctx(root: Path) -> CollectContext:
    cfg = load_config(ROOT)
    settings = dict(cfg.settings)
    settings["site_delay_seconds"] = 0
    settings["retries"] = 0
    return CollectContext(settings=settings, normalizer=Normalizer(cfg.catalog), root=root, sleep_fn=lambda s: None)


class LaozhangParseTests(unittest.TestCase):
    def setUp(self):
        self.norm = Normalizer(load_config(ROOT).catalog)
        self.model = {
            "id": "claude-opus-5-5",
            "vendor": "Anthropic",
            "type": "text",
            "billing": "usage",
            "price": {"input_per_1m": 4, "output_per_1m": 20, "cache_read_per_1m": 0.2, "cache_write_per_1m": 5},
            "groups": [
                {"name": "Claude Code", "multiplier": 1},
                {"name": "Claude Code Discount", "multiplier": 0.5},
                {"name": "default", "multiplier": 1},
            ],
            "tiers": [
                {"min_tokens": 0, "max_tokens": 200000, "input_per_1m": 4, "output_per_1m": 20, "cache_read_per_1m": 0.2, "cache_write_per_1m": 5},
                {"min_tokens": 200001, "max_tokens": None, "input_per_1m": 8, "output_per_1m": 40, "cache_read_per_1m": 0.4, "cache_write_per_1m": 10},
            ],
        }

    def test_cheapest_group_and_tiers(self):
        offer = laozhang._build_model(self.model, self.norm, "https://docs.laozhang.ai/en/models")
        self.assertEqual(offer["kind"], "api_model")
        self.assertEqual(offer["group_name"], "Claude Code Discount")
        self.assertEqual(offer["multiplier"], 0.5)
        self.assertEqual(offer["min_multiplier"], 0.5)
        self.assertEqual(offer["max_multiplier"], 1.0)
        self.assertAlmostEqual(offer["pricing"]["input_per_1m"], 2.0)
        self.assertAlmostEqual(offer["pricing"]["output_per_1m"], 10.0)
        self.assertAlmostEqual(offer["list_pricing"]["input_per_1m"], 4.0)
        self.assertEqual(offer["tier_count"], 2)
        self.assertAlmostEqual(offer["tiers"][1]["pricing"]["output_per_1m"], 20.0)
        self.assertTrue(offer["mainstream"])
        self.assertIn("阶梯价 2 档", offer["tags"])
        self.assertIn("3 个分组", offer["tags"])

    def test_tie_prefers_default_group(self):
        self.model["groups"] = [{"name": "Claude Code", "multiplier": 1}, {"name": "default", "multiplier": 1}]
        offer = laozhang._build_model(self.model, self.norm, "https://example.test/models")
        self.assertEqual(offer["group_name"], "default")

    def test_non_text_and_preview_models_retained(self):
        image = dict(self.model, id="gpt-image-2", vendor="OpenAI", type="image", billing="per_call", price={})
        image.pop("tiers")
        off = laozhang._build_model(image, self.norm, "https://example.test/models")
        self.assertEqual(off["kind"], "api_other")
        self.assertFalse(off["mainstream"])

        preview = dict(self.model, id="gemini-3.1-pro-preview", vendor="Google")
        preview.pop("tiers")
        off2 = laozhang._build_model(preview, self.norm, "https://example.test/models")
        self.assertEqual(off2["kind"], "api_model")
        self.assertFalse(off2["mainstream"])
        self.assertIn("非主榜", off2["tags"])

    def test_text_model_with_missing_price_is_kept_as_unpublished(self):
        sparse = dict(self.model, id="claude-sparse")
        sparse["price"] = {"input_per_1m": 2, "output_per_1m": None, "cache_read_per_1m": None, "cache_write_per_1m": None}
        sparse.pop("tiers")
        offer = laozhang._build_model(sparse, self.norm, "https://example.test/models")
        self.assertEqual(offer["kind"], "api_model")
        self.assertIsNone(offer["pricing"]["output_per_1m"])
        self.assertEqual(offer["pricing"]["input_per_1m"], 1.0)  # 0.5 倍分组
        self.assertIn("价格不完整", offer["tags"])

    def test_registry_collect_meta(self):
        registry = {
            "schema": "laozhang-model-registry/1",
            "generated_at": "2026-12-20T16:12:37.667Z",
            "source": "https://api.laozhang.ai/api/pricing",
            "models": [self.model],
        }
        site = SiteConfig("laozhang", "LaoZhang", "https://www.laozhang.ai/", "laozhang", options={"registry_url": "https://docs.laozhang.ai/model-registry.json"})
        with tempfile.TemporaryDirectory() as td, mock.patch.object(
            laozhang, "get_json", return_value=(registry, HttpResponse(200, "https://docs.laozhang.ai/model-registry.json", ""))
        ):
            result = laozhang.collect(site, make_ctx(Path(td)))
        self.assertIsInstance(result, CollectResult)
        self.assertEqual(len(result.offers), 1)
        self.assertEqual(result.meta["source_generated_at"], "2026-12-20T16:12:37.667Z")
        self.assertEqual(result.meta["mainstream_model_count"], 1)
        self.assertEqual(result.raw, registry)


class HaocunaiTests(unittest.TestCase):
    def _row(self, i, name="ChatGPT Plus 一个月成品账号", price=30.0, category="ChatGPT Plus", stock_state=4):
        return {
            "id": i,
            "name": name,
            "price": price,
            "user_price": price,
            "stock": "充足",
            "stock_state": stock_state,
            "status": 1,
            "category": {"id": 1, "name": category},
            "delivery_way": 1,
        }

    def test_paged_collection(self):
        site = SiteConfig("shop", "Shop", "https://shop.test/", "haocunai", options={"api_url": "https://shop.test/user/api/index/commodity"})
        rows = [self._row(1), self._row(2, "Claude pro【官方直充｜月卡】", 158, "Claude 系列（含KYC）"), self._row(3, "半仙 API 充值卡 · 10 元", 10, "API 充值卡")]
        calls = []

        def fake_get_json(url, settings, **kwargs):
            calls.append(url)
            page = int(url.rsplit("page=", 1)[1])
            chunk = rows[:2] if page == 1 else rows[2:]
            data = {"code": 200, "msg": "success", "data": chunk, "total": 3}
            return data, HttpResponse(200, url, json.dumps(data, ensure_ascii=False))

        with tempfile.TemporaryDirectory() as td, mock.patch.object(haocunai, "get_json", side_effect=fake_get_json), mock.patch.object(haocunai, "PAGE_LIMIT", 2):
            result = haocunai.collect(site, make_ctx(Path(td)))
        self.assertEqual(len(calls), 2)
        self.assertEqual(len(result.offers), 3)
        self.assertEqual({o["external_id"] for o in result.offers}, {"1", "2", "3"})
        self.assertEqual(result.offers[2]["kind"], "api_credit")
        self.assertEqual(result.offers[2]["face_value"], 10.0)
        self.assertEqual(result.meta["declared_total"], 3)
        self.assertEqual(result.meta["page_count"], 2)
        self.assertEqual(result.offers[0]["available"], True)

    def test_bad_code_fails(self):
        site = SiteConfig("shop", "Shop", "https://shop.test/", "haocunai", options={"api_url": "https://shop.test/user/api/index/commodity"})
        with tempfile.TemporaryDirectory() as td, mock.patch.object(
            haocunai, "get_json", return_value=({"code": 500, "msg": "boom"}, HttpResponse(200, "https://shop.test/", ""))
        ):
            with self.assertRaises(Exception):
                haocunai.collect(site, make_ctx(Path(td)))

    def test_empty_list_fails(self):
        site = SiteConfig("shop", "Shop", "https://shop.test/", "haocunai", options={"api_url": "https://shop.test/user/api/index/commodity"})
        with tempfile.TemporaryDirectory() as td, mock.patch.object(
            haocunai, "get_json", return_value=({"code": 200, "data": [], "total": 0}, HttpResponse(200, "https://shop.test/", ""))
        ):
            with self.assertRaises(Exception):
                haocunai.collect(site, make_ctx(Path(td)))


class ProbeTests(unittest.TestCase):
    def test_jsonld_products(self):
        html = """
        <script type="application/ld+json">
        {"@context":"https://schema.org","@graph":[{"@type":"Product","name":"Plus 月卡","sku":"p1",
          "offers":{"@type":"Offer","price":"39.9","priceCurrency":"CNY","url":"https://x.test/p1"}}]}
        </script>
        """
        rows = probe._offers_from_jsonld(html, "https://x.test/")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["name"], "Plus 月卡")
        self.assertEqual(rows[0]["price"], 39.9)
        self.assertEqual(rows[0]["currency"], "CNY")

    def test_manual_snapshot_and_404(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cfg = load_config(ROOT)
            settings = dict(cfg.settings)
            settings["retries"] = 0
            settings["site_delay_seconds"] = 0
            ctx = CollectContext(settings=settings, normalizer=Normalizer(cfg.catalog), root=root, sleep_fn=lambda s: None)
            site = SiteConfig("stariver", "Stariver", "https://stariver.top/", "probe", options={"url": "https://stariver.top/"})
            manual_dir = root / "manual"
            manual_dir.mkdir()
            (manual_dir / "stariver.json").write_text(
                json.dumps(
                    {
                        "offers": [
                            {"name": "Claude Sonnet 月卡", "kind": "account", "price": 99, "currency": "CNY", "family": "anthropic"},
                            {"name": "GPT-5.4", "kind": "api_model", "vendor": "OpenAI", "model_id": "gpt-5.4", "currency": "USD", "pricing": {"input_per_1m": 1.25, "output_per_1m": 10}},
                        ]
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            result = probe.collect(site, ctx)
            self.assertEqual(len(result.offers), 2)
            self.assertEqual(result.offers[0]["kind"], "account")
            self.assertEqual(result.offers[1]["kind"], "api_model")
            self.assertTrue(result.offers[1]["mainstream"])
            self.assertEqual(result.meta["source"], "manual")

            # 无人工文件且页面 403 时，应明确报“公开数据不可得”，不编造价格。
            site2 = SiteConfig("blocked", "Blocked", "https://blocked.test/", "probe", options={"url": "https://blocked.test/", "note": "403 人机验证"})
            with mock.patch.object(probe, "request_text", side_effect=SourceUnavailable("公开访问被拒绝（HTTP 403）")):
                with self.assertRaises(SourceUnavailable) as cm:
                    probe.collect(site2, ctx)
            self.assertIn("403", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
