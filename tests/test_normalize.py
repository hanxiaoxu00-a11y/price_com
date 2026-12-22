from __future__ import annotations

import unittest
from pathlib import Path

from pricecom.config import load_config
from pricecom.normalize import Normalizer, parse_number_like

ROOT = Path(__file__).resolve().parent.parent


class NormalizeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.norm = Normalizer(load_config(ROOT).catalog)

    def test_parse_chinese_numbers(self):
        self.assertEqual(parse_number_like("一"), 1)
        self.assertEqual(parse_number_like("两"), 2)
        self.assertEqual(parse_number_like("十"), 10)
        self.assertEqual(parse_number_like("十二"), 12)
        self.assertEqual(parse_number_like("二十三"), 23)
        self.assertEqual(parse_number_like("1.5"), 1.5)
        self.assertIsNone(parse_number_like("很多"))

    def test_effective_prices_apply_multiplier(self):
        base = {"input_per_1m": 8, "output_per_1m": 40, "cache_read_per_1m": 0.4, "cache_write_per_1m": 10}
        result = self.norm.effective_prices(base, 0.3)
        self.assertAlmostEqual(result["input_per_1m"], 2.4)
        self.assertAlmostEqual(result["output_per_1m"], 12.0)
        self.assertAlmostEqual(result["cache_read_per_1m"], 0.12)
        self.assertAlmostEqual(result["cache_write_per_1m"], 3.0)

    def test_mainstream_model_rules(self):
        self.assertTrue(self.norm.is_mainstream_model("OpenAI", "gpt-5.4", "text"))
        self.assertTrue(self.norm.is_mainstream_model("Anthropic", "claude-opus-5-5", "text"))
        self.assertFalse(self.norm.is_mainstream_model("OpenAI", "gpt-5.2-2025-12-11", "text"))
        self.assertFalse(self.norm.is_mainstream_model("Google", "gemini-3.1-pro-preview", "text"))
        self.assertFalse(self.norm.is_mainstream_model("MiniMax", "MiniMax-M2.5", "text"))
        self.assertFalse(self.norm.is_mainstream_model("OpenAI", "gpt-image-2.6-flare", "image"))
        self.assertFalse(self.norm.is_mainstream_model("OpenAI", "gpt-6.3-astra", "image"))

    def test_plus_plan_not_polluted_by_category_pro(self):
        offer = self.norm.build_listing_offer(
            external_id="115",
            name="GPT PLUS【官方直充｜月卡｜质保30天订阅】",
            category="GPT（pro额度全体翻倍）",
            price=115,
        )
        self.assertEqual(offer["kind"], "account")
        self.assertEqual(offer["family_key"], "openai")
        self.assertEqual(offer["plan_key"], "plus")
        self.assertEqual(offer["form_key"], "topup")
        self.assertEqual(offer["duration_months"], 1.0)
        self.assertTrue(offer["comparable"])
        self.assertEqual(offer["bucket"], "openai|plus|topup|1m|std")

    def test_plus_go_and_claude(self):
        go = self.norm.build_listing_offer(
            external_id="1",
            name="GPT GO 官方直充月卡【真实付费开通！保证正规充值】",
            category="GPT（pro额度全体翻倍）",
            price=32.13,
        )
        self.assertEqual(go["plan_key"], "go")
        self.assertEqual(go["form_key"], "topup")
        self.assertTrue(go["comparable"])

        claude = self.norm.build_listing_offer(
            external_id="2",
            name="Claude pro【官方直充｜月卡｜风控变低，但请看清楚商品介绍】",
            category="Claude 系列（含KYC）",
            price=158.01,
        )
        self.assertEqual(claude["kind"], "account")
        self.assertEqual(claude["family_key"], "anthropic")
        self.assertEqual(claude["plan_key"], "pro")
        self.assertEqual(claude["form_key"], "topup")
        self.assertEqual(claude["duration_months"], 1.0)
        self.assertTrue(claude["comparable"])

    def test_max_without_duration_not_comparable(self):
        offer = self.norm.build_listing_offer(
            external_id="3",
            name="Claude MAX5x/20x IOS 渠道官方订阅到你账号【 cdk自动充值】",
            category="Claude 系列（含KYC）",
            price=897.01,
        )
        self.assertEqual(offer["kind"], "account")
        self.assertEqual(offer["plan_key"], "max")
        self.assertEqual(offer["form_key"], "topup")
        self.assertIsNone(offer["duration_months"])
        self.assertFalse(offer["comparable"])

    def test_account_variants_and_duration(self):
        offer = self.norm.build_listing_offer(
            external_id="4",
            name="ChatGPT K12-2年Plus 教育版成品号（质保订阅28天）",
            category="ChatGPT Plus (全网最低成品号)",
            price=200,
        )
        self.assertEqual(offer["plan_key"], "plus")
        self.assertEqual(offer["form_key"], "finished")
        self.assertEqual(offer["variant_key"], "edu")
        self.assertEqual(offer["duration_months"], 24.0)
        self.assertTrue(offer["comparable"])
        self.assertEqual(offer["bucket"], "openai|plus|finished|24m|edu")

        annual = self.norm.build_listing_offer(
            external_id="5",
            name="ChatGPT 年PLUS会员 官方代充值",
            category="Chat GPT 官方直冲",
            price=1250,
        )
        self.assertEqual(annual["duration_months"], 12.0)
        self.assertEqual(annual["form_key"], "topup")
        self.assertTrue(annual["comparable"])

    def test_ambiguous_duration_not_guessed(self):
        offer = self.norm.build_listing_offer(
            external_id="6",
            name="Gemini正规充值pro1-3个月成品账号质保首登（可用最新模型）",
            category="Genimi 系列 （谷歌）",
            price=97.5,
        )
        self.assertEqual(offer["family_key"], "google")
        self.assertEqual(offer["plan_key"], "pro")
        self.assertIsNone(offer["duration_months"])
        self.assertFalse(offer["comparable"])

    def test_google_ultra_tiers_not_collapsed(self):
        a = self.norm.build_listing_offer(
            external_id="a",
            name="Gemini Ultra 5X 月卡【本人账号直充】",
            category="Genimi 系列 （谷歌）",
            price=720,
        )
        b = self.norm.build_listing_offer(
            external_id="b",
            name="Gemini Ultra 20X 月卡【本人账号直充】",
            category="Genimi 系列 （谷歌）",
            price=1400,
        )
        self.assertEqual(a["plan_key"], "ultra_5x")
        self.assertEqual(b["plan_key"], "ultra_20x")
        self.assertNotEqual(a["bucket"], b["bucket"])

    def test_services_and_credits(self):
        kyc = self.norm.build_listing_offer(
            external_id="k",
            name="Claude  KYC 非门户认证（10分钟封号退款）",
            category="Claude KYC认证",
            price=60,
        )
        self.assertEqual(kyc["kind"], "service")
        self.assertFalse(kyc.get("comparable", False))

        bundle = self.norm.build_listing_offer(
            external_id="b",
            name="Grok·X推特·Cursor 8 美刀三合一订阅 Plus 月卡",
            category="GROK-推特X-cursor",
            price=50,
        )
        self.assertEqual(bundle["kind"], "service")

        card = self.norm.build_listing_offer(
            external_id="c",
            name="半仙 API 充值卡 · 10 元",
            category="半仙 API 充值卡",
            price=10,
        )
        self.assertEqual(card["kind"], "api_credit")
        self.assertEqual(card["face_value"], 10.0)
        self.assertEqual(card["price_unit"], "per_card")

    def test_finished_account_with_sms_benefit_stays_account(self):
        offer = self.norm.build_listing_offer(
            external_id="30",
            name="ChatGPT Plus 一个月成品号（独享已接码质保首登）",
            category="ChatGPT Plus (全网最低成品号)",
            price=30,
        )
        self.assertEqual(offer["kind"], "account")
        self.assertTrue(offer["comparable"])
        keys = [k["key"] for k in offer["keywords"]]
        for key in ("brand:openai", "form:finished", "plan:plus", "duration:1", "trait:exclusive", "trait:sms"):
            self.assertIn(key, keys)
        self.assertNotIn("form:topup", keys)

        service = self.norm.build_listing_offer(
            external_id="s",
            name="CodeX 实卡接码｜20-80 天有效｜一码基本能绑 3 个｜不保证 100% 成功｜不退款",
            category="GPT（pro额度全体翻倍）",
            price=15,
        )
        self.assertEqual(service["kind"], "service")

    def test_keyword_extraction_for_samples(self):
        recharge = self.norm.build_listing_offer(
            external_id="r",
            name="ChatGPT 5X 100 美刀官方充值",
            category="GPT（pro额度全体翻倍）",
            price=630,
        )
        keys = [k["key"] for k in recharge["keywords"]]
        for key in ("brand:openai", "form:recharge", "form:topup", "form:credit", "trait:official"):
            self.assertIn(key, keys)
        self.assertNotIn("plan:pro", keys)  # 分类里的 pro 不应变标题关键词

        codex = self.norm.build_listing_offer(
            external_id="c",
            name="ChatGPT的Codex 点数充值（下单后卡密自助充值）",
            category="GPT（pro额度全体翻倍）",
            price=99,
        )
        keys = [k["key"] for k in codex["keywords"]]
        for key in ("brand:openai", "feature:codex", "form:recharge", "form:cdk", "form:credit"):
            self.assertIn(key, keys)

    def test_keyword_form_not_polluted_by_category(self):
        email = self.norm.build_listing_offer(
            external_id="e",
            name="GPT专属邮箱普号|非日抛，适合个人长期使用 | 美国家宽注册 | 质保首登",
            category="ChatGPT Plus (全网最低成品号)",
            price=14.9,
        )
        # 纯 GPT 专属邮箱号不是 ChatGPT 会员，归服务，不进账号比价。
        self.assertEqual(email["kind"], "service")

        finished = self.norm.build_listing_offer(
            external_id="f",
            name="🔥 超级低价--GPT Plus 一个月成品账号【质保全程订阅和封号】",
            category="GPT（pro额度全体翻倍）",
            price=75,
        )
        keys = [k["key"] for k in finished["keywords"]]
        self.assertIn("form:finished", keys)
        self.assertIn("plan:plus", keys)
        self.assertIn("duration:1", keys)
        self.assertNotIn("form:topup", keys)  # “订阅和封号”是售后描述，不是代充形态
        self.assertEqual(finished["form_key"], "finished")
        self.assertEqual(finished["delivery_mode"], "finished")

    def test_delivery_mode_separation_and_all_brands(self):
        finished_with_topup_word = self.norm.build_listing_offer(
            external_id="claude-ready",
            name="Claude Pro 1个月官方直充成品账号",
            category="Claude",
            price=240,
        )
        self.assertEqual(finished_with_topup_word["form_key"], "finished")
        self.assertEqual(finished_with_topup_word["delivery_mode"], "finished")
        self.assertEqual(finished_with_topup_word["family_key"], "anthropic")

        self_topup = self.norm.build_listing_offer(
            external_id="go",
            name="GPT GO 官方直充月卡【真实付费开通！保证正规充值】",
            category="GPT（pro额度全体翻倍）",
            price=34,
        )
        self.assertEqual(self_topup["form_key"], "topup")
        self.assertEqual(self_topup["delivery_mode"], "self_topup")

        card = self.norm.build_listing_offer(
            external_id="card",
            name="ChatGPT Go 月卡｜埃及 卡密自助兑换【质保30天】",
            category="Codex",
            price=49,
        )
        self.assertEqual(card["form_key"], "cdk")
        self.assertEqual(card["delivery_mode"], "self_topup")

        unknown = self.norm.build_listing_offer(
            external_id="u",
            name="某模型 月卡",
            category="",
            price=9,
        )
        self.assertEqual(unknown["kind"], "other")  # 无品牌无形态，不进比价

        kling = self.norm.build_listing_offer(
            external_id="kling",
            name="Kling可灵 AI Standard 账号 1 个月 — 660–1000 积分（质保 2 天）",
            category="可灵",
            price=39,
        )
        self.assertEqual(kling["kind"], "account")
        self.assertEqual(kling["family_key"], "kling")
        self.assertEqual(kling["plan_key"], "standard")
        self.assertEqual(kling["form_key"], "finished")
        self.assertEqual(kling["delivery_mode"], "finished")
        self.assertEqual(kling["duration_months"], 1.0)

        expected = {
            "Heygen Pro 1个月会员账号": ("heygen", "pro", "finished", "finished", 1.0),
            "CapCut（国际剪映）个人版 pro 账号 1 个月会员": ("capcut", "pro", "finished", "finished", 1.0),
            "CANVA PRO SLOT年费会员代开通（质保1年）": ("canva", "pro", "topup", "self_topup", 12.0),
            "Notion Business 商业版｜3个月订阅激活链接 | 可使用Opus 5.5 |": ("notion", "business", "cdk", "self_topup", 3.0),
            "Microsoft Office 365 plus 成品账号-12 个月": ("microsoft", "plus", "finished", "finished", 12.0),
        }
        for name, (brand, plan, form, mode, duration) in expected.items():
            o = self.norm.build_listing_offer(external_id=brand, name=name, category="", price=10)
            self.assertEqual((o["family_key"], o["plan_key"], o["form_key"], o["delivery_mode"], o["duration_months"]), (brand, plan, form, mode, duration), name)

    def test_category_fallback_and_hints(self):
        wzyp = self.norm.build_listing_offer(
            external_id="w",
            name="【稳】plus成品特殊gmail渠道订阅号|较稳定🔥|质保期内掉无限补",
            category="plus质保独享成品",
            price=33,
        )
        self.assertEqual(wzyp["family_key"], "openai")
        self.assertEqual(wzyp["kind"], "account")
        self.assertEqual(wzyp["form_key"], "finished")
        self.assertEqual(wzyp["delivery_mode"], "finished")

        hinted = self.norm.build_listing_offer(
            external_id="h",
            name="Gemini Pro 日区|美区|菲律宾 保订阅不保封号",
            category="Gemini",
            price=139,
            hint_tags=["卡充", "美区"],
        )
        self.assertEqual(hinted["family_key"], "google")
        self.assertEqual(hinted["form_key"], "topup")
        self.assertEqual(hinted["delivery_mode"], "self_topup")

        explicit_finished = self.norm.build_listing_offer(
            external_id="gm",
            name="Gemini Pro 20刀【IOS渠道】月套餐月卡【独享正价】(充你的号 不是成品号)",
            category="Google",
            price=103,
        )
        self.assertEqual(explicit_finished["form_key"], "topup")
        self.assertEqual(explicit_finished["delivery_mode"], "self_topup")


if __name__ == "__main__":
    unittest.main()
