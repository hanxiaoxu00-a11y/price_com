from __future__ import annotations

import unittest
from pathlib import Path
from unittest import mock

from pricecom.collectors import stariver, wzyp, xiaocao, yi16688
from pricecom.collectors.base import CollectContext
from pricecom.config import SiteConfig, load_config
from pricecom.normalize import Normalizer
from pricecom.net import HttpResponse

ROOT = Path(__file__).resolve().parent.parent


def ctx(tmp: str) -> CollectContext:
    cfg = load_config(ROOT)
    settings = dict(cfg.settings)
    settings["retries"] = 0
    settings["site_delay_seconds"] = 0
    return CollectContext(settings=settings, normalizer=Normalizer(cfg.catalog), root=Path(tmp), sleep_fn=lambda s: None)


class StariverAdapterTests(unittest.TestCase):
    def test_token_pricing_cny_and_image_other(self):
        data = {
            "code": 0,
            "message": "success",
            "data": {
                "currency": {"code": "CNY", "usd_rate": 6.8},
                "groups": [
                    {
                        "id": 5, "name": "GPT", "platform": "openai", "rate_multiplier": 0.2,
                        "models": [
                            {"name": "gpt-6.3-astra", "platform": "openai", "pricing": {"billing_mode": "token", "input_price": 8e-06, "output_price": 4e-05, "cache_read_price": 4e-07, "cache_write_price": 1e-05, "cache_read_1h_price": None}},
                            {"name": "gpt-image-2", "platform": "openai", "pricing": {"billing_mode": "image", "per_request_price": 0.134}},
                        ],
                    },
                    {
                        "id": 4, "name": "Claude", "platform": "anthropic", "rate_multiplier": 0.3,
                        "models": [
                            {"name": "claude-opus-5", "platform": "anthropic", "pricing": {"billing_mode": "token", "input_price": 5e-06, "output_price": 2.5e-05, "cache_read_price": 5e-07, "cache_write_price": 6.25e-06}},
                        ],
                    },
                    {
                        "id": 99, "name": "备用组", "platform": "openai", "rate_multiplier": 0.5,
                        "models": [
                            {"name": "gpt-6.3-astra", "platform": "openai", "pricing": {"billing_mode": "token", "input_price": 8e-06, "output_price": 4e-05}},
                        ],
                    },
                ],
            },
        }
        site = SiteConfig("stariver", "Stariver", "https://stariver.top/", "stariver", options={"api_url": "https://stariver.top/api/v1/model-plaza"})
        with tempfile_ctx() as td, mock.patch.object(stariver, "get_json", return_value=(data, HttpResponse(200, "https://stariver.top/api/v1/model-plaza", ""))):
            result = stariver.collect(site, ctx(td))
        by_name = {o["name"]: o for o in result.offers}
        self.assertEqual(set(by_name), {"gpt-6.3-astra", "gpt-image-2", "claude-opus-5"})
        gpt = by_name["gpt-6.3-astra"]
        self.assertEqual(gpt["kind"], "api_model")
        self.assertEqual(gpt["currency"], "CNY")
        self.assertEqual(gpt["vendor"], "OpenAI")
        self.assertTrue(gpt["mainstream"])
        self.assertAlmostEqual(gpt["pricing"]["input_per_1m"], 10.88)
        self.assertAlmostEqual(gpt["pricing"]["output_per_1m"], 54.4)
        self.assertAlmostEqual(gpt["pricing"]["cache_read_per_1m"], 0.544)
        self.assertAlmostEqual(gpt["pricing"]["cache_write_per_1m"], 13.6)
        self.assertAlmostEqual(gpt["list_pricing"]["input_per_1m"], 54.4)
        self.assertEqual(gpt["multiplier"], 0.2)
        self.assertEqual(len(gpt["groups"]), 2)
        self.assertEqual(by_name["gpt-image-2"]["kind"], "api_other")
        claude = by_name["claude-opus-5"]
        self.assertEqual(claude["vendor"], "Anthropic")
        self.assertAlmostEqual(claude["pricing"]["input_per_1m"], 10.2)
        self.assertAlmostEqual(claude["pricing"]["output_per_1m"], 51.0)
        self.assertEqual(result.meta["text_token_models"], 2)
        self.assertEqual(result.meta["usd_rate"], 6.8)


class tempfile_ctx:
    def __enter__(self):
        import tempfile
        self._td = tempfile.TemporaryDirectory()
        return self._td.name

    def __exit__(self, *exc):
        self._td.cleanup()


class ListingAdapterTests(unittest.TestCase):
    def test_xiaocao_localized_products(self):
        payload = {
            "status_code": 0, "msg": "success",
            "pagination": {"page": 1, "page_size": 50, "total": 2, "total_page": 1},
            "data": [
                {"id": 62, "slug": "gemini-pro-monthly", "title": {"zh-CN": "Gemini Pro 月卡", "en-US": "Gemini Pro"}, "price_amount": 139.0, "stock_status": "in_stock", "is_sold_out": False, "fulfillment_type": "auto", "category": {"slug": "Gemini", "name": {"zh-CN": "Gemini"}}, "tags": ["卡充"]},
                {"id": 48, "slug": "claude-kyc-persona", "title": {"zh-CN": "Claude KYC 认证服务", "en-US": "Claude KYC"}, "price_amount": 59.0, "stock_status": "in_stock", "is_sold_out": False, "fulfillment_type": "manual", "category": {"slug": "claude", "name": {"zh-CN": "Claude"}}, "tags": ["Claude"]},
            ],
        }
        site = SiteConfig("xiaocaoai", "xiaocao", "https://xiaocaoai.vip/", "xiaocao", options={"api_url": "https://xiaocaoai.vip/api/v1/public/products"})
        with tempfile_ctx() as td, mock.patch.object(xiaocao, "get_json", return_value=(payload, HttpResponse(200, "https://xiaocaoai.vip/api/v1/public/products", ""))):
            result = xiaocao.collect(site, ctx(td))
        self.assertEqual(len(result.offers), 2)
        first, second = result.offers
        self.assertEqual(first["name"], "Gemini Pro 月卡")
        self.assertEqual(first["kind"], "account")
        self.assertEqual(first["family_key"], "google")
        self.assertEqual(first["url"], "https://xiaocaoai.vip/products/gemini-pro-monthly")
        self.assertEqual(second["kind"], "service")
        self.assertEqual(result.meta["declared_total"], 2)

    def test_16688_category_map_and_earliest_plan(self):
        shop_resp = {"code": 1, "msg": "success", "data": {"shop_no": "S611757", "shop_alias": "FENGZI", "name": "倪风AI源头网", "announcement": "公告"}}
        goods_resp = {
            "code": 1, "msg": "success",
            "data": {"list": [
                {"goods_no": "G1", "name": "🔥【官网正价直充】GO会员【官方直充】✅Codex支持未用卡密退款plus", "price": 41.36, "stock_available_quantity": 77, "stock_available_status": "high", "goods_category_no": "C122677", "delivery_method": 1, "promo_tags": []},
                {"goods_no": "G2", "name": "G!P!T-Plus独享30天成品号，质保一小时内首登，支持登录网页，未接Codex", "price": 10.8, "stock_available_quantity": 25, "stock_available_status": "high", "goods_category_no": "C233135", "delivery_method": 1, "promo_tags": []},
                {"goods_no": "G3", "name": "Gemini Pro 20刀【IOS渠道】月套餐月卡【独享正价】(充你的号 不是成品号)", "price": 103.0, "stock_available_quantity": 36, "stock_available_status": "high", "goods_category_no": "C269614", "delivery_method": 1, "promo_tags": []},
            ]},
        }

        def fake_post(url, payload, *a, **kw):
            data = shop_resp if url.endswith("/shopApi/shop/detail") else goods_resp
            return data, HttpResponse(200, url, "")

        site = SiteConfig("16688", "16688", "https://www.16688.com.cn/shop/FENGZI", "yi16688", options={"api_base": "https://www.16688.com.cn", "shop_no": "FENGZI", "category_map": {"C233135": "GPT成品", "C122677": "GPT代充", "C269614": "Google"}})
        with tempfile_ctx() as td, mock.patch.object(yi16688, "post_json", side_effect=fake_post):
            result = yi16688.collect(site, ctx(td))
        by_no = {o["external_id"]: o for o in result.offers}
        self.assertEqual(by_no["G1"]["category"], "GPT代充")
        self.assertEqual(by_no["G1"]["kind"], "account")
        self.assertEqual(by_no["G1"]["plan_key"], "go")
        self.assertEqual(by_no["G1"]["family_key"], "openai")
        self.assertEqual(by_no["G2"]["plan_key"], "plus")
        self.assertEqual(by_no["G2"]["form_key"], "finished")
        self.assertIsNone(by_no["G2"]["duration_months"])  # “一小时内首登”不是 1 小时商品时长
        g3 = by_no["G3"]
        self.assertEqual(g3["family_key"], "google")
        self.assertEqual(g3["plan_key"], "pro")
        self.assertEqual(g3["form_key"], "topup")  # “不是成品号”不应判成品号
        self.assertEqual(g3["duration_months"], 1.0)
        self.assertEqual(result.meta["shop_name"], "倪风AI源头网")

    def test_wzyp_category_cleaning_and_grok(self):
        info_resp = {"code": 1, "data": {"nickname": "小铭的Ai铺", "goods_count": 3, "link": "https://wzyp.cn/shop/WKGX1NT7"}}
        cat_resp = {"code": 1, "data": [{"id": 1, "name": "全部"}, {"id": 305132, "name": "Gemini 和 反重力"}]}
        list_resp = {"code": 1, "data": {"total": 3, "list": [
            {"goods_key": "grook1", "name": "Gro. premium 官方1个月卡付直充【30天质保订阅】", "price": "309.6", "category": {"id": 289281, "name": "Gork/Claude"}, "extend": {"stock_count": 18}, "goods_type": "card", "link": "https://wzyp.cn/item/grook1"},
            {"goods_key": "gmail1", "name": "Gmail谷歌企业邮箱（可用油管）【正版非教育】", "price": "1.33", "category": {"id": 295346, "name": "gmail邮箱/gemini"}, "extend": {"stock_count": 23}, "goods_type": "card", "link": "https://wzyp.cn/item/gmail1"},
            {"goods_key": "stu1", "name": "学生认证成品号｜认证已过·自己绑卡开通", "price": "136", "category": {"id": 289270, "name": "gemini学生认证卡密"}, "extend": {"stock_count": 58}, "goods_type": "card", "link": "https://wzyp.cn/item/stu1"},
        ]}}

        def fake_post(url, payload, *a, **kw):
            if url.endswith("/Shop/info"):
                data = info_resp
            elif url.endswith("/Shop/categoryList"):
                data = cat_resp
            else:
                data = list_resp
            return data, HttpResponse(200, url, "")

        site = SiteConfig("riseming", "riseming", "https://riseming.me/", "wzyp", options={"api_base": "https://wzyp.cn", "shop_token": "WKGX1NT7"})
        with tempfile_ctx() as td, mock.patch.object(wzyp, "post_json", new=fake_post):
            result = wzyp.collect(site, ctx(td))
        by_key = {o["external_id"]: o for o in result.offers}
        grok = by_key["grook1"]
        self.assertEqual(grok["family_key"], "xai")
        self.assertEqual(grok["plan_key"], "premium")
        self.assertEqual(grok["form_key"], "topup")
        self.assertEqual(grok["duration_months"], 1.0)
        self.assertEqual(grok["category"], "Gork/Claude")
        kw = [k["key"] for k in grok["keywords"]]
        self.assertIn("brand:grok", kw)
        self.assertNotIn("brand:claude", kw)
        # 非关注品牌（Gmail/邮箱）归 other，不进账号比价
        self.assertEqual(by_key["gmail1"]["kind"], "other")
        # 标题无品牌时用分类 Gemini 兜底；有“成品号”信号，不被学生认证 soft service 误杀
        self.assertEqual(by_key["stu1"]["family_key"], "google")
        self.assertEqual(by_key["stu1"]["kind"], "account")
        self.assertEqual(by_key["stu1"]["form_key"], "finished")


class ExtraNormalizeRulesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.norm = Normalizer(load_config(ROOT).catalog)

    def test_retention_duration_not_product_duration(self):
        offer = self.norm.build_listing_offer(
            external_id="x",
            name="（源头）独享plus成品--30天长效邮箱 | 活满1个月大概率有7-28天挽留期 | 质保30天",
            category="GPT成品",
            price=58.75,
        )
        self.assertEqual(offer["family_key"], "openai")
        self.assertIsNone(offer["duration_months"])
        self.assertNotIn("duration:1", [k["key"] for k in offer["keywords"]])

        normal = self.norm.build_listing_offer(external_id="y", name="ChatGPT Plus 一个月成品号", category="ChatGPT Plus", price=30)
        self.assertEqual(normal["duration_months"], 1.0)

    def test_non_focus_and_muse(self):
        gmail = self.norm.build_listing_offer(external_id="g", name="Gmail 邮箱｜新号与年份号｜首登质保 3 小时", category="Gmail", price=24)
        self.assertEqual(gmail["kind"], "other")
        muse = self.norm.build_listing_offer(external_id="m", name="Muse AI 成品号｜自带 310 亿 Token【质保12小时】", category="Muse", price=38)
        self.assertEqual(muse["kind"], "account")
        self.assertEqual(muse["family_key"], "muse")
        self.assertFalse(muse["comparable"])


if __name__ == "__main__":
    unittest.main()
