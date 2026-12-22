"""带超时、退避重试与显式代理配置的 HTTP 小封装。"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import Any, Callable

import requests

from .errors import FetchError, SchemaError, SourceUnavailable


@dataclass
class HttpResponse:
    status: int
    url: str
    text: str


def _option(settings: dict[str, Any], request: dict[str, Any] | None, key: str, default=None):
    if request and request.get(key) is not None:
        return request[key]
    if key in settings and settings[key] is not None:
        return settings[key]
    return default


def request_text(
    url: str,
    settings: dict[str, Any],
    *,
    request: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> HttpResponse:
    request = request or {}
    timeout = float(_option(settings, request, "timeout_seconds", settings.get("request_timeout_seconds", 25)))
    retries = int(_option(settings, request, "retries", settings.get("retries", 2)))
    backoff = float(
        _option(settings, request, "retry_backoff_seconds", settings.get("retry_backoff_seconds", 1.5))
    )
    trust_env = bool(_option(settings, request, "trust_env", settings.get("trust_env", False)))
    proxy = _option(settings, request, "proxy", settings.get("proxy"))
    user_agent = _option(settings, request, "user_agent", settings.get("user_agent"))

    session = requests.Session()
    session.trust_env = trust_env
    if proxy:
        session.proxies = {"http": proxy, "https": proxy}
    base_headers = {
        "User-Agent": user_agent,
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.6",
    }
    if headers:
        base_headers.update(headers)

    last_error: Exception | None = None
    attempts = max(0, retries) + 1
    try:
        for attempt in range(attempts):
            try:
                resp = session.get(url, headers=base_headers, timeout=timeout)
                status = resp.status_code
                text = resp.content.decode("utf-8-sig", errors="replace")
                if status == 200:
                    return HttpResponse(status=status, url=resp.url, text=text)
                if status in (401, 402, 451):
                    raise SourceUnavailable(f"访问需要授权或不可用（HTTP {status}）：{url}")
                if status == 403:
                    # 403 通常是人机验证/地区封锁，重试没有意义，也不尝试绕过。
                    raise SourceUnavailable(f"公开访问被拒绝（HTTP 403，可能是人机验证或地区限制）：{url}")
                error = FetchError(f"HTTP {status}：{url}", status=status)
                if status in (404, 410):
                    raise error
                last_error = error
            except (SourceUnavailable,):
                raise
            except requests.RequestException as exc:
                last_error = FetchError(f"网络请求失败：{type(exc).__name__}: {exc}")
            if attempt < attempts - 1:
                sleep_fn(backoff * (attempt + 1))
        assert last_error is not None
        raise last_error
    finally:
        session.close()


def get_json(
    url: str,
    settings: dict[str, Any],
    *,
    request: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> tuple[Any, HttpResponse]:
    response = request_text(url, settings, request=request, headers=headers, sleep_fn=sleep_fn)
    try:
        data = json.loads(response.text)
    except json.JSONDecodeError as exc:
        snippet = response.text[:160].replace("\n", " ")
        raise SchemaError(f"响应不是合法 JSON（{url}）：{snippet}") from exc
    return data, response


def post_json(
    url: str,
    payload: Any,
    settings: dict[str, Any],
    *,
    request: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> tuple[Any, HttpResponse]:
    """POST JSON 并解析 JSON 响应；重试、超时与代理口径与 GET 一致。"""
    request = request or {}
    timeout = float(_option(settings, request, "timeout_seconds", settings.get("request_timeout_seconds", 25)))
    retries = int(_option(settings, request, "retries", settings.get("retries", 2)))
    backoff = float(
        _option(settings, request, "retry_backoff_seconds", settings.get("retry_backoff_seconds", 1.5))
    )
    trust_env = bool(_option(settings, request, "trust_env", settings.get("trust_env", False)))
    proxy = _option(settings, request, "proxy", settings.get("proxy"))
    user_agent = _option(settings, request, "user_agent", settings.get("user_agent"))

    session = requests.Session()
    session.trust_env = trust_env
    if proxy:
        session.proxies = {"http": proxy, "https": proxy}
    base_headers = {
        "User-Agent": user_agent,
        "Accept": "application/json, text/plain, */*",
        "Content-Type": "application/json",
    }
    if headers:
        base_headers.update(headers)

    last_error: Exception | None = None
    attempts = max(0, retries) + 1
    try:
        for attempt in range(attempts):
            try:
                resp = session.post(url, json=payload, headers=base_headers, timeout=timeout)
                status = resp.status_code
                text = resp.content.decode("utf-8-sig", errors="replace")
                if status == 200:
                    try:
                        return json.loads(text), HttpResponse(status=status, url=resp.url, text=text)
                    except json.JSONDecodeError as exc:
                        snippet = text[:160].replace("\n", " ")
                        raise SchemaError(f"响应不是合法 JSON（{url}）：{snippet}") from exc
                if status in (401, 402, 403, 451):
                    raise SourceUnavailable(f"公开接口拒绝访问（HTTP {status}）：{url}")
                error = FetchError(f"HTTP {status}：{url}", status=status)
                if status in (404, 410):
                    raise error
                last_error = error
            except (SourceUnavailable, SchemaError):
                raise
            except requests.RequestException as exc:
                last_error = FetchError(f"网络请求失败：{type(exc).__name__}: {exc}")
            if attempt < attempts - 1:
                sleep_fn(backoff * (attempt + 1))
        assert last_error is not None
        raise last_error
    finally:
        session.close()
