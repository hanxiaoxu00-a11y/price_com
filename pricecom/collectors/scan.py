"""按商城系统特征复用采集模板，不依赖具体域名。"""
from dataclasses import replace
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

from ..net import request_text
from . import haocunai


class Scripts(HTMLParser):
    def __init__(self):
        super().__init__()
        self.sources = []

    def handle_starttag(self, tag, attrs):
        if tag == "script":
            src = dict(attrs).get("src")
            if src:
                self.sources.append(src)


TEMPLATES = (
    # 系统标志、公开商品接口、采集函数。新增同系统域名无需改配置。
    ("haocunai", "/assets/user/js/_index.js", "/user/api/index/commodity", haocunai.collect),
)


def from_template(site, ctx, url, template):
    for name, _, endpoint, collect in TEMPLATES:
        if name == template:
            options = dict(site.options, api_url=urljoin(url, endpoint))
            result = collect(replace(site, adapter=name, options=options), ctx)
            result.meta.update(source="template", template=name)
            return result
    return None


def scan(site, ctx, response):
    parser = Scripts()
    parser.feed(response.text)
    for name, marker, endpoint, collect in TEMPLATES:
        evidence = endpoint in response.text
        if not evidence:
            script = next((urljoin(response.url, src) for src in parser.sources
                           if urlsplit(src).path == marker
                           and urlsplit(urljoin(response.url, src)).netloc == urlsplit(response.url).netloc), None)
            if not script:
                continue
            text = request_text(script, ctx.settings, request=site.options.get("request"),
                                sleep_fn=ctx.sleep_fn).text
            evidence = endpoint in text
        if evidence:
            return from_template(site, ctx, response.url, name)
    return None
