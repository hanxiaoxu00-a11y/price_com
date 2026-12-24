import unittest
from types import SimpleNamespace
from unittest.mock import patch

from pricecom.collectors.scan import scan
from pricecom.config import SiteConfig


class ScanTests(unittest.TestCase):
    def test_same_template_on_new_domain(self):
        site = SiteConfig('example', 'example', 'https://new.example/', 'probe')
        ctx = SimpleNamespace(settings={}, sleep_fn=None)
        response = SimpleNamespace(url=site.homepage, text='<script src="/assets/user/js/_index.js?v=123"></script>')
        result = SimpleNamespace(meta={})
        # 模板注册表保存函数引用，因此直接替换注册项。
        with patch('pricecom.collectors.scan.request_text', return_value=SimpleNamespace(text='get("/user/api/index/commodity")')), patch('pricecom.collectors.scan.TEMPLATES', (("haocunai", "/assets/user/js/_index.js", "/user/api/index/commodity", lambda s, c: self.validate(s, result)),)):
            self.assertIs(scan(site, ctx, response), result)
        self.assertEqual(result.meta['template'], 'haocunai')

    def validate(self, site, result):
        self.assertEqual(site.options['api_url'], 'https://new.example/user/api/index/commodity')
        self.assertEqual(site.id, 'example')
        return result

    def test_external_script_is_not_fetched(self):
        site = SiteConfig('example', 'example', 'https://new.example/', 'probe')
        response = SimpleNamespace(url=site.homepage, text='<script src="https://outside.example/assets/user/js/_index.js"></script>')
        with patch('pricecom.collectors.scan.request_text') as request:
            self.assertIsNone(scan(site, SimpleNamespace(), response))
            request.assert_not_called()
