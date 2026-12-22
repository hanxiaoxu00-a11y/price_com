from __future__ import annotations

import json
import re
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from pricecom.collectors.base import CollectResult
from pricecom.config import SiteConfig, load_config
from pricecom.db import Store
from pricecom.errors import SourceUnavailable
from pricecom.service import _apply_snapshot, collect_all, diff_offer

ROOT = Path(__file__).resolve().parent.parent


def listing(eid: str, price: float, *, name: str | None = None, kind: str = "account", currency: str = "CNY", **extra) -> dict:
    offer = {
        "external_id": eid,
        "name": name or f"商品 {eid}",
        "category": "测试",
        "kind": kind,
        "currency": currency,
        "price": price,
        "price_unit": "per_account" if kind == "account" else "per_item",
        "available": True,
        "stock": "充足",
        "tags": [],
    }
    offer.update(extra)
    return offer


def api_offer(eid: str, input_price: float, output_price: float, *, multiplier: float = 1.0, tiers: list | None = None, **extra) -> dict:
    pricing = {"input_per_1m": input_price, "output_per_1m": output_price, "cache_read_per_1m": None, "cache_write_per_1m": None}
    offer = {
        "external_id": f"model:{eid}",
        "name": eid,
        "kind": "api_model",
        "currency": "USD",
        "price": None,
        "list_price": None,
        "price_unit": "per_1m_tokens",
        "pricing": pricing,
        "list_pricing": dict(pricing),
        "multiplier": multiplier,
        "group_name": "default",
        "groups": [{"name": "default", "multiplier": multiplier}],
        "min_multiplier": multiplier,
        "max_multiplier": multiplier,
        "tier_count": len(tiers) if tiers else 1,
        "tiers": tiers or [],
        "vendor": "OpenAI",
        "vendor_label": "OpenAI",
        "model_id": eid,
        "model_type": "text",
        "billing": "usage",
        "mainstream": True,
        "tags": [],
        "available": True,
    }
    offer.update(extra)
    return offer


class SnapshotEngineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name) / "test.db")
        self.site = SiteConfig("s", "测试站", "https://s.test/", "haocunai")
        self.store.sync_stations([self.site])
        self.cfg = SimpleNamespace(settings={"suspect_drop_ratio": 0.5, "suspect_min_previous": 5})
        self.counter = 0

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def apply(self, offers, at="2026-12-21T00:00:00Z"):
        self.counter += 1
        run_id = self.store.create_run("s", at)
        stats, suspect = _apply_snapshot(self.store, self.cfg, self.site, offers, run_id, at, [])
        self.store.finish_run(
            run_id, finished_at=at, status="suspect" if suspect else "ok", item_count=len(offers), stats=stats
        )
        return stats, suspect

    def event_types(self):
        return [e["type"] for e in reversed(self.store.events())]

    def test_baseline_and_price_and_new(self):
        a = listing("A", 10)
        b = listing("B", 20)
        stats, suspect = self.apply([a, b])
        self.assertTrue(stats["baseline"])
        self.assertFalse(suspect)
        self.assertEqual(self.store.events(), [])

        a2 = dict(a, price=12)
        c = listing("C", 5)
        stats, _ = self.apply([a2, b, c], "2026-12-21T01:00:00Z")
        self.assertFalse(stats["baseline"])
        self.assertEqual(stats["price_up"], 1)
        self.assertEqual(stats["new"], 1)
        self.assertEqual(stats["price_down"], 0)
        self.assertEqual(self.event_types(), ["price_up", "new"])
        events = {e["offer_name"]: e for e in self.store.events()}
        self.assertIn("10", events["商品 A"]["summary"])
        self.assertIn("12", events["商品 A"]["summary"])
        self.assertIn("上新", events["商品 C"]["summary"])

    def test_down_delist_relist_and_rename(self):
        a, b = listing("A", 10), listing("B", 20)
        self.apply([a, b])
        self.apply([dict(a, price=8)], "2026-12-21T01:00:00Z")
        self.assertEqual(self.event_types(), ["price_down", "delisted"])
        active = self.store.get_active_offers("s")
        self.assertNotIn("B", active)
        self.assertEqual(self.store.get_offer("s", "B")["status"], "delisted")

        # B 重新出现且比最后在售价格上涨；A 改名
        self.apply([dict(a, name="商品 A（新版）", price=8), dict(b, price=22)], "2026-12-21T02:00:00Z")
        self.assertEqual(self.event_types(), ["price_down", "delisted", "renamed", "relisted", "price_up"])
        self.assertEqual(self.store.get_offer("s", "B")["status"], "active")
        self.assertIsNone(self.store.get_offer("s", "B")["delisted_at"])

    def test_failed_run_does_not_delist(self):
        a, b = listing("A", 10), listing("B", 20)
        self.apply([a, b])
        # 模拟一次失败：只创建/结束失败运行，不调用 _apply_snapshot
        run_id = self.store.create_run("s", "2026-12-21T01:00:00Z")
        self.store.finish_run(run_id, finished_at="2026-12-21T01:00:05Z", status="failed", item_count=0, error="HTTP 500")
        active = self.store.get_active_offers("s")
        self.assertEqual(set(active), {"A", "B"})
        self.assertEqual(self.store.events(), [])
        # 下次成功仍以 A、B 为上次基线，A 涨价；不会把 B 当新上架
        stats, _ = self.apply([dict(a, price=11), b], "2026-12-21T02:00:00Z")
        self.assertEqual(stats["new"], 0)
        self.assertEqual(stats["delisted"], 0)
        self.assertEqual(stats["price_up"], 1)

    def test_suspected_drop_skips_delist(self):
        offers = [listing(str(i), 10 * i) for i in range(1, 6)]
        self.apply(offers)
        stats, suspect = self.apply([dict(offers[0], price=11)], "2026-12-21T01:00:00Z")
        self.assertTrue(suspect)
        self.assertEqual(stats["delisted"], 0)
        self.assertEqual(stats["suspect_skipped_delist"], 4)
        self.assertEqual(stats["price_up"], 1)
        self.assertNotIn("delisted", self.event_types())
        self.assertEqual(set(self.store.get_active_offers("s")), {"1", "2", "3", "4", "5"})
        # 下一次恢复正常数量：没有 relisted，也不误报新上架
        stats2, suspect2 = self.apply(offers, "2026-12-21T02:00:00Z")
        self.assertFalse(suspect2)
        self.assertEqual(stats2["relisted"], 0)
        self.assertEqual(stats2["new"], 0)
        self.assertEqual(stats2["delisted"], 0)

    def test_tiny_float_noise_not_price_change(self):
        a = listing("A", 10)
        self.apply([a])
        self.apply([dict(a, price=10.0000000001)], "2026-12-21T01:00:00Z")
        self.assertEqual(self.store.events(), [])

    def test_availability_change(self):
        a = listing("A", 10, available=True)
        self.apply([a])
        self.apply([dict(a, available=False)], "2026-12-21T01:00:00Z")
        self.assertEqual(self.event_types(), ["stock_change"])


class DiffOfferTests(unittest.TestCase):
    def test_api_price_up_down_and_tier(self):
        old = api_offer("m", 2, 10)
        new = api_offer("m", 1.5, 8)
        change = diff_offer(old, new)
        self.assertEqual(change["type"], "price_down")
        self.assertEqual(change["old_value"], 2)
        self.assertEqual(change["new_value"], 1.5)
        self.assertIn("输入 2 → 1.5", change["summary"])
        self.assertEqual(diff_offer(old, dict(old)), None)

        # 输入降、输出升 -> price_mixed
        mixed = diff_offer(old, api_offer("m", 1.5, 12))
        self.assertEqual(mixed["type"], "price_mixed")

        # 仅高阶阶梯变化也要检测
        old_t = api_offer("m", 2, 10, tiers=[
            {"min_tokens": 0, "max_tokens": 1000, "pricing": {"input_per_1m": 2, "output_per_1m": 10, "cache_read_per_1m": None, "cache_write_per_1m": None}},
            {"min_tokens": 1001, "max_tokens": None, "pricing": {"input_per_1m": 4, "output_per_1m": 20, "cache_read_per_1m": None, "cache_write_per_1m": None}},
        ])
        new_t = api_offer("m", 2, 10, tiers=[
            {"min_tokens": 0, "max_tokens": 1000, "pricing": {"input_per_1m": 2, "output_per_1m": 10, "cache_read_per_1m": None, "cache_write_per_1m": None}},
            {"min_tokens": 1001, "max_tokens": None, "pricing": {"input_per_1m": 5, "output_per_1m": 25, "cache_read_per_1m": None, "cache_write_per_1m": None}},
        ])
        tier_change = diff_offer(old_t, new_t)
        self.assertEqual(tier_change["type"], "price_up")
        self.assertIn("第2档", tier_change["summary"])
        self.assertTrue(any("第2档" in c["field"] for c in tier_change["details"]["changed"]))

    def test_effective_price_same_no_event_despite_multiplier_change(self):
        old = api_offer("m", 2, 10, multiplier=1)
        new = api_offer("m", 2, 10, multiplier=0.5)
        self.assertIsNone(diff_offer(old, new))

    def test_currency_and_unit_change(self):
        old = listing("A", 10, currency="CNY")
        new = listing("A", 10, currency="USD")
        change = diff_offer(old, new)
        self.assertEqual(change["type"], "price_mixed")
        self.assertIn("币种", change["summary"])
        # 仅因为规则调整导致 price_unit 改变，不应产生价格事件
        old2 = listing("A", 10, price_unit="per_account")
        new2 = listing("A", 10, price_unit="per_item")
        self.assertIsNone(diff_offer(old2, new2))

    def test_price_removed_or_added_is_detected(self):
        removed = diff_offer(api_offer("m", 2, 10), api_offer("m", None, 10))
        self.assertIsNotNone(removed)
        self.assertEqual(removed["type"], "price_mixed")
        self.assertIn("移除", removed["summary"])
        added = diff_offer(api_offer("m", None, 10), api_offer("m", 1, 10))
        self.assertEqual(added["type"], "price_mixed")
        self.assertIn("新增", added["summary"])
        scalar = diff_offer(listing("A", 10), listing("A", None))
        self.assertIsNotNone(scalar)
        self.assertEqual(scalar["type"], "price_mixed")
        self.assertIn("未公开", scalar["summary"])


class EndToEndTests(unittest.TestCase):
    def test_collect_all_failure_isolation_idempotence_and_render(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "config").mkdir()
            shutil.copy(ROOT / "config" / "catalog.yaml", root / "config" / "catalog.yaml")
            (root / "config" / "sites.yaml").write_text(
                "\n".join(
                    [
                        "version: 1",
                        "settings:",
                        "  site_delay_seconds: 0",
                        "  retries: 0",
                        "  usd_cny_rate: 7.2",
                        "  request_timeout_seconds: 1",
                        "sites:",
                        "  - id: good",
                        "    name: 正常站",
                        "    homepage: https://good.test/",
                        "    adapter: fake_ok",
                        "  - id: bad",
                        "    name: 失败站",
                        "    homepage: https://bad.test/",
                        "    adapter: fake_fail",
                    ]
                ),
                encoding="utf-8",
            )

            def ok_collector(site, ctx):
                return CollectResult(
                    offers=[
                        api_offer("gpt-test", 2.5, 10.0, url="https://good.test/models", extra={}),
                        {
                            **listing("101", 30, name="ChatGPT Plus 一个月成品号（独享已接码质保首登）"),
                            "category": "ChatGPT Plus",
                            "family_key": "openai",
                            "family_label": "OpenAI / ChatGPT",
                            "plan_key": "plus",
                            "plan_label": "Plus",
                            "form_key": "finished",
                            "form_label": "成品号",
                            "duration_months": 1.0,
                            "comparable": True,
                            "bucket": "openai|plus|finished|1m|std",
                            "variant_key": "",
                            "variant_label": "",
                        },
                    ],
                    raw={"ok": True},
                    meta={"source_url": "https://good.test/api"},
                )

            def fail_collector(site, ctx):
                raise SourceUnavailable("公开首页返回 403（测试）")

            collectors = {"fake_ok": ok_collector, "fake_fail": fail_collector}
            with mock.patch("pricecom.service.get_collector", side_effect=lambda name: collectors[name]):
                s1 = collect_all(root, build=True, out=lambda m: None, sleep_fn=lambda s: None)
                s2 = collect_all(root, build=True, out=lambda m: None, sleep_fn=lambda s: None)
            self.assertEqual([o["status"] for o in s1.outcomes], ["ok", "failed"])
            self.assertIn("403", s1.outcomes[1]["error"])
            self.assertEqual([o["status"] for o in s2.outcomes], ["ok", "failed"])
            self.assertEqual(s2.outcomes[0]["stats"]["new"], 0)
            self.assertEqual(s2.outcomes[0]["stats"]["delisted"], 0)
            self.assertEqual(s2.outcomes[0]["stats"]["price_up"], 0)
            self.assertEqual(s2.outcomes[0]["stats"]["price_down"], 0)

            with Store(root / "data" / "price_history.db") as store:
                self.assertEqual(store.events(), [])
                self.assertEqual(len(store.get_active_offers("good")), 2)
                self.assertIsNone(store.get_station("bad")["last_success_at"])
                self.assertIn("403", store.get_station("bad")["last_error"])
            self.assertTrue((root / "data" / "raw").exists())
            self.assertGreaterEqual(len(list((root / "data" / "raw").glob("*.json"))), 2)

            html_path = root / "dist" / "index.html"
            self.assertTrue(html_path.exists())
            html = html_path.read_text(encoding="utf-8")
            self.assertNotIn("__PRICECOM_DATA__", html)
            self.assertNotRegex(html, r"<script[^>]+src=")
            m = re.search(r'<script id="app-data" type="application/json">(.*?)</script>', html, re.S)
            self.assertIsNotNone(m)
            view = json.loads(m.group(1))
            self.assertEqual(view["metrics"]["stations_total"], 2)
            self.assertEqual(view["metrics"]["stations_ok"], 1)
            self.assertEqual(view["metrics"]["stations_failed"], 1)
            self.assertEqual(len(view["api_models"]), 1)
            self.assertEqual(len(view["accounts"]), 1)
            self.assertEqual(view["api_models"][0]["vendor_label"], "OpenAI")
            self.assertEqual(view["accounts"][0]["monthly_cny"], 30.0)
            self.assertEqual(len(view["api_models"][0]["history"]), 2)
            self.assertEqual(view["events"], [])
            self.assertEqual(len(view["meta"]["compare_presets"]), 6)
            self.assertEqual(view["meta"]["compare_presets"][0]["brand"], "openai")
            self.assertEqual(view["meta"]["compare_presets"][0]["mode"], "finished")
            self.assertEqual(view["meta"]["compare_presets"][0]["duration"], "1")


if __name__ == "__main__":
    unittest.main()
