import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from pricecom.collectors import newapi
from pricecom.errors import SchemaError
from pricecom.normalize import Normalizer


class NewApiTests(unittest.TestCase):
    def collect(self, rows, currency="CNY"):
        ctx = SimpleNamespace(settings={}, normalizer=Normalizer({}), sleep_fn=None)
        catalog = dict(success=True, group_ratio={"default": 1, "vip": 0.5},
                       data=[dict(model_name=str(i), enable_groups=["default", "vip"], **r)
                             for i, r in enumerate(rows)])
        status = dict(data=dict(quota_display_type=currency, usd_exchange_rate=7))
        responses = [SimpleNamespace(text=json.dumps(x)) for x in (catalog, status)]
        with patch.object(newapi, "request_text", side_effect=responses) as get:
            result = newapi.discover("https://demo.example/pricing", ctx)
            self.assertEqual(get.call_args_list[0].args[0], "https://demo.example/api/pricing")
            return result

    def test_units(self):
        text, call, image = self.collect([
            dict(quota_type=0, model_ratio=1, completion_ratio=3),
            dict(quota_type=1, model_price=0.2),
            dict(quota_type=0, billing_expr='tier("image", fixed(0.06)) * image_count')
        ]).offers
        self.assertEqual(text["group_name"], "vip")
        self.assertEqual(text["pricing"]["output_per_1m"], 21)
        self.assertEqual((call["price_unit"], call["price"]), ("per_request", 0.7))
        self.assertEqual((image["price_unit"], image["price"]), ("per_image", 0.21))

    def test_tiers_and_invalid_rows(self):
        result = self.collect([
            dict(quota_type=0, billing_expr='len < 100 ? tier("short", p*2+c*4) : tier("long", p*3+c*6)'),
            dict(quota_type=0, billing_expr='unknown()', model_ratio=1, completion_ratio=2),
            dict(quota_type=1, model_price=-1)
        ], "USD")
        self.assertEqual(result.meta["skipped"], [2, 3])
        first, second = result.offers[0]["tiers"]
        self.assertEqual(first["max_tokens"], 99)
        self.assertEqual(second["pricing"]["output_per_1m"], 3)

    def test_no_currency_guess(self):
        with self.assertRaises(SchemaError):
            self.collect([dict(quota_type=1, model_price=1)], "CUSTOM")
