import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from types import SimpleNamespace

from pricecom.cli import main
from pricecom.config import load_config
from pricecom.db import Store
from pricecom.errors import ConfigError, SourceUnavailable
from pricecom.service import collect_all
from pricecom.sync import Busy, exclusive

ROOT = Path(__file__).resolve().parents[1]
A = "https://demo.example/a"
B = "https://demo.example/b"


def response(url, *args, **kwargs):
    html = """<script type="application/ld+json">{"@type":"Product","sku":"sku1",
    "name":"ChatGPT Plus 成品号 月卡","offers":{"price":99}}</script>"""
    return SimpleNamespace(url=url, text=html)


class UrlTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        shutil.copytree(ROOT / "config", self.root / "config")
        self.urls = self.root / "config/urls.txt"
        self.csv = self.root / "manual/prices.csv"
        self.csv.parent.mkdir()
        self.save(A)
        mock = patch("pricecom.collectors.probe.request_text", side_effect=response)
        self.fetch = mock.start()
        self.addCleanup(mock.stop)

    def save(self, value):
        self.urls.write_text(value, encoding="utf-8-sig")

    def run_collect(self, **kwargs):
        return collect_all(self.root, sleep_fn=lambda _: None, **kwargs)

    def test_config(self):
        self.save(A + "\n" + A + "#details\n" + B + "\n# https://stariver.top")
        first, second = load_config(self.root).sites
        self.assertEqual(first.pages, (A, B))
        self.assertEqual(second.id, "stariver")
        self.assertFalse(second.enabled)
        self.save("https://www.16688.com.cn/shop/ABC")
        site = load_config(self.root).sites[0]
        self.assertEqual(site.options["shop_no"], "ABC")
        self.assertEqual(site.adapter, "yi16688")
        for bad in ("file:///a", "https://x:y@example.com", A + "\n# " + A):
            self.save(bad)
            with self.assertRaises(ConfigError):
                load_config(self.root)

    def test_lifecycle(self):
        first = self.run_collect()
        db = load_config(self.root).db_path
        self.save("# " + A)
        self.assertFalse(self.run_collect().outcomes)
        self.assertNotIn("sku1", Path(first.dashboard).read_text(encoding="utf8"))
        self.save(A)
        self.run_collect()
        self.save("")
        self.run_collect(confirm=lambda _: False)
        with Store(db) as store:
            self.assertEqual(len(store.all_observations()), 2)
        self.run_collect(confirm=lambda _: True)
        with Store(db) as store:
            for table in ("stations", "events", "offers", "observations", "runs"):
                self.assertEqual(store.conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 0)
        self.assertFalse(list((self.root / "data/raw").glob("*.json")))

    def test_multi(self):
        self.save(A + "\n" + B)
        self.assertEqual(self.run_collect().outcomes[0]["count"], 1)
        self.assertEqual(self.fetch.call_count, 2)
        self.save(B)
        self.run_collect(confirm=lambda _: True)
        with Store(load_config(self.root).db_path) as store:
            self.assertEqual(len(store.all_observations()), 2)

    def test_csv_and_pending(self):
        self.fetch.side_effect = SourceUnavailable("模拟失败")
        self.csv.write_text("网址,商品名称,价格\n" + A + ",ChatGPT Plus 成品号 月卡,39\n", encoding="utf-8-sig")
        summary = self.run_collect()
        self.assertEqual(summary.outcomes[0]["status"], "suspect")
        self.assertIn("模拟失败", (self.root / "pending/sites.md").read_text(encoding="utf8"))
        self.assertIn("人工报价", Path(summary.dashboard).read_text(encoding="utf8"))
        self.csv.write_text("网址,商品名称,价格\n" + A + ",test,nan", encoding="utf8")
        with self.assertRaises(ConfigError):
            self.run_collect()

    def test_manual_updates(self):
        self.fetch.side_effect = SourceUnavailable("未适配")
        for price in (40, 30):
            self.csv.write_text(f"网址,商品名称,价格\n{A},ChatGPT Plus 成品号 月卡,{price}\n", encoding="utf8")
            self.run_collect()
        with Store(load_config(self.root).db_path) as store:
            self.assertEqual(len(store.all_offers()), 1)
            self.assertEqual(store.events()[0]["type"], "price_down")
        from pricecom.render import build_view
        self.assertEqual(build_view(load_config(self.root))["metrics"]["accounts_total"], 1)
        self.csv.write_text("网址,商品名称,价格\n", encoding="utf8")
        summary = self.run_collect()
        self.assertEqual(build_view(load_config(self.root))["metrics"]["accounts_total"], 0)
        self.assertEqual(summary.outcomes[0]["status"], "failed")

    def test_page_purge(self):
        def separate(url, *args, **kwargs):
            obj = response(url)
            obj.text = obj.text.replace("sku1", url[-1])
            return obj
        self.fetch.side_effect = separate
        self.save(A + "\n" + B)
        self.run_collect()
        self.save("# " + A + "\n" + B)
        self.run_collect()
        with Store(load_config(self.root).db_path) as store:
            self.assertEqual(len(store.events()), 0)
        self.save(B)
        result = self.run_collect()
        self.assertIn(A, Path(result.dashboard).read_text(encoding="utf8"))
        self.run_collect(confirm=lambda _: True)
        with Store(load_config(self.root).db_path) as store:
            self.assertEqual([o["external_id"] for o in store.all_offers()], ["b"])

    def test_missing_file(self):
        self.urls.unlink()
        with self.assertRaises(ConfigError):
            self.run_collect()

    def test_lock(self):
        with exclusive(self.root):
            with self.assertRaises(Busy):
                self.run_collect()

    def test_listener(self):
        calls = iter(range(10))
        def tick(_):
            next(calls)
            if self.fetch.call_count == 1:
                self.save(A + "\n" + B)
            elif self.fetch.call_count == 3:
                raise KeyboardInterrupt
        with patch("pricecom.cli.time.sleep", side_effect=tick):
            self.assertEqual(main(["listen", "--root", str(self.root)]), 130)
        self.assertEqual(self.fetch.call_count, 3)
