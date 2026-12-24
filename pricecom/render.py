"""从 SQLite 构建自包含的交互看板（单文件静态 HTML）。"""

from __future__ import annotations

import json
import os
from collections import defaultdict
from datetime import timedelta
from pathlib import Path
from typing import Any

from . import __version__
from .config import AppConfig, load_config
from .db import Store
from .util import iso_utc, local_text, parse_iso, utc_now

EVENT_LABELS = {
    "new": "上新",
    "price_up": "涨价",
    "price_down": "降价",
    "price_mixed": "价格口径变化",
    "delisted": "下架",
    "relisted": "重新上架",
    "renamed": "改名",
    "stock_change": "可售变化",
}


def _loads(value: str | None) -> Any:
    if not value:
        return None
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return None


def _business_tags(counts: dict[str, int]) -> list[str]:
    tags: list[str] = []
    if counts.get("api_model", 0) > 0:
        tags.append("按量模型价")
    if counts.get("api_credit", 0) > 0:
        tags.append("API 充值卡")
    if counts.get("account", 0) > 0:
        tags.append("账号/会员")
    if not tags:
        if counts.get("api_other", 0) > 0:
            tags.append("非文本 API")
        elif counts.get("service", 0) + counts.get("other", 0) > 0:
            tags.append("其他虚拟服务")
        else:
            tags.append("未公开价目")
    return tags


def build_view(cfg: AppConfig, now=None) -> dict[str, Any]:
    now = now or utc_now()
    now_iso = iso_utc(now)
    fx = float(cfg.settings.get("usd_cny_rate", 7.2))
    store = Store(cfg.db_path)
    try:
        store.sync_stations(cfg.sites)
        registry = store.conn.execute("SELECT value FROM meta WHERE key='url_pages'").fetchone()
        tracked = json.loads(registry[0]) if registry else {}
        listed = {page for s in cfg.sites for page in s.pages + s.paused}
        awaiting = sorted({u for pages in tracked.values() for u in pages} - listed)
        station_rows = {row["id"]: row for row in store.get_stations()}
        offers = store.all_offers()
        observations = store.all_observations()
        enabled = {s.id: s for s in cfg.enabled_sites()}
        from .urls import read_prices
        prices = read_prices(cfg.root)
        active = []
        for offer in offers:
            site = enabled.get(offer["station_id"])
            if not site or offer["status"] != "active":
                continue
            sources = offer["current"].get("source_pages")
            if sources and site.pages and not set(sources).intersection(site.pages):
                continue
            if offer["current"].get("csv_price") and not any(
                offer["external_id"] in prices.get(page, {}) for page in site.pages
            ):
                continue
            active.append(offer)

        obs_by_offer: dict[int, list[dict[str, Any]]] = defaultdict(list)
        for obs in observations:
            obs_by_offer[int(obs["offer_id"])].append(obs)

        # 每个站点保留最近 12 次运行，以及最近一次成功运行的元数据。
        runs_by_station: dict[str, list[dict[str, Any]]] = {}
        last_success_by_station: dict[str, dict[str, Any] | None] = {}
        for site in cfg.sites:
            raw_runs = store.all_runs_for_station(site.id, limit=12)
            runs_by_station[site.id] = raw_runs
            last_success_by_station[site.id] = store.last_successful_run(site.id)
        store.commit()
    finally:
        store.close()

    def _station_counts(station_id: str) -> dict[str, int]:
        counts = {
            "api_model": 0,
            "api_main": 0,
            "api_other": 0,
            "api_credit": 0,
            "account": 0,
            "account_comparable": 0,
            "service": 0,
            "other": 0,
        }
        for o in active:
            if o["station_id"] != station_id:
                continue
            cur = o["current"] or {}
            kind = cur.get("kind") or o["kind"]
            if kind == "api_model":
                counts["api_model"] += 1
                if cur.get("mainstream"):
                    counts["api_main"] += 1
            elif kind == "api_other":
                counts["api_other"] += 1
            elif kind == "api_credit":
                counts["api_credit"] += 1
            elif kind == "account":
                counts["account"] += 1
                if cur.get("comparable"):
                    counts["account_comparable"] += 1
            elif kind == "service":
                counts["service"] += 1
            else:
                counts["other"] += 1
        return counts

    counts_by_station = {s.id: _station_counts(s.id) for s in cfg.sites}
    stations_view: list[dict[str, Any]] = []
    for site in cfg.sites:
        row = station_rows.get(site.id) or {}
        counts = counts_by_station[site.id]
        last_status = row.get("last_status") or "never"
        enabled = bool(row.get("enabled", int(site.enabled)))
        if not enabled:
            status_label = "已停用"
        else:
            status_label = {"ok": "正常", "suspect": "存疑", "failed": "失败", "never": "未采集"}.get(
                last_status, str(last_status)
            )
        success = last_success_by_station.get(site.id)
        meta = _loads(success.get("meta_json")) if success else None
        site_runs = []
        for r in runs_by_station[site.id]:
            stats = _loads(r.get("stats_json")) or {}
            site_runs.append(
                {
                    "id": r["id"],
                    "started_at": r.get("started_at"),
                    "started_local": local_text(r.get("started_at")),
                    "finished_at": r.get("finished_at"),
                    "status": r.get("status"),
                    "item_count": r.get("item_count") or 0,
                    "error": r.get("error"),
                    "stats": {
                        k: stats.get(k)
                        for k in (
                            "baseline",
                            "suspect",
                            "new",
                            "price_up",
                            "price_down",
                            "price_mixed",
                            "delisted",
                            "relisted",
                            "renamed",
                            "stock_change",
                        )
                        if k in stats
                    },
                    "warnings": stats.get("warnings") or [],
                }
            )
        latest_run = site_runs[0] if site_runs else None
        last_success_at = row.get("last_success_at")
        stale = False
        if last_success_at:
            try:
                stale = (now - parse_iso(last_success_at)) > timedelta(hours=36)
            except ValueError:
                stale = False
        stations_view.append(
            {
                "id": site.id,
                "name": site.name,
                "homepage": site.homepage,
                "adapter": site.adapter,
                "description": site.description,
                "enabled": enabled,
                "last_status": last_status,
                "status_label": status_label,
                "last_attempt_at": row.get("last_attempt_at"),
                "last_attempt_local": local_text(row.get("last_attempt_at")),
                "last_success_at": last_success_at,
                "last_success_local": local_text(last_success_at),
                "last_error": row.get("last_error"),
                "counts": counts,
                "active_total": sum(counts.values()),
                "business_tags": _business_tags(counts),
                "latest_run": latest_run,
                "runs": site_runs[:8],
                "stale": stale,
                "pages": site.pages,
                "rules": meta.get("rules", {}) if isinstance(meta, dict) else {},
                "paused": site.paused,
                "site_note": " · ".join(filter(None, [
                    f"启用 {len(site.pages)} 页，暂停 {len(site.paused)} 页" if site.pages or site.paused else "",
                    f"自动识别商城模板：{meta['template']}" if isinstance(meta, dict) and meta.get("template") else "",
                    site.options.get("site_note") or site.options.get("note") or "",
                ])),
                "source_url": (meta or {}).get("source_url") if isinstance(meta, dict) else None,
                "source_generated_at": (
                    (meta or {}).get("source_generated_at") if isinstance(meta, dict) else None
                ),
                "source_generated_local": (
                    local_text((meta or {}).get("source_generated_at"))
                    if isinstance(meta, dict) and (meta or {}).get("source_generated_at")
                    else None
                ),
            }
        )
    station_by_id = {s["id"]: s for s in stations_view}

    def _api_history(offer_id: int) -> list[dict[str, Any]]:
        points: list[dict[str, Any]] = []
        for obs in obs_by_offer.get(offer_id, []):
            data = obs.get("data") or {}
            if data.get("kind") != "api_model":
                continue
            p = data.get("pricing") or {}
            points.append(
                {
                    "t": obs["captured_at"],
                    "t_local": local_text(obs["captured_at"], "%m-%d %H:%M"),
                    "input": p.get("input_per_1m"),
                    "output": p.get("output_per_1m"),
                    "cache_read": p.get("cache_read_per_1m"),
                    "cache_write": p.get("cache_write_per_1m"),
                    "multiplier": data.get("multiplier"),
                    "currency": data.get("currency") or "USD",
                }
            )
        return points

    def _listing_history(offer_id: int) -> list[dict[str, Any]]:
        points: list[dict[str, Any]] = []
        for obs in obs_by_offer.get(offer_id, []):
            data = obs.get("data") or {}
            if data.get("kind") == "api_model":
                continue
            points.append(
                {
                    "t": obs["captured_at"],
                    "t_local": local_text(obs["captured_at"], "%m-%d %H:%M"),
                    "price": data.get("price"),
                    "currency": data.get("currency"),
                    "available": data.get("available"),
                    "duration_months": data.get("duration_months"),
                }
            )
        return points

    def _base_offer(row: dict[str, Any]) -> dict[str, Any]:
        cur = dict(row.get("current") or {})
        st = station_by_id.get(row["station_id"], {})
        cur.update(
            {
                "offer_id": row["id"],
                "station_id": row["station_id"],
                "station_name": st.get("name") or row["station_id"],
                "station_homepage": st.get("homepage") or "",
                "station_source_url": st.get("source_url") or "",
                "observed_at": row.get("last_seen_at"),
                "observed_local": local_text(row.get("last_seen_at")),
                "first_seen_at": row.get("first_seen_at"),
                "first_seen_local": local_text(row.get("first_seen_at")),
            }
        )
        return cur

    api_models: list[dict[str, Any]] = []
    credits: list[dict[str, Any]] = []
    accounts: list[dict[str, Any]] = []
    for row in active:
        cur = row.get("current") or {}
        kind = cur.get("kind") or row["kind"]
        item = _base_offer(row)
        if kind == "api_model":
            item["history"] = _api_history(int(row["id"]))
            api_models.append(item)
        elif kind == "api_credit":
            item["history"] = _listing_history(int(row["id"]))
            credits.append(item)
        elif kind == "account":
            duration = item.get("duration_months")
            price = item.get("price")
            currency = item.get("currency") or "CNY"
            monthly_cny = None
            if isinstance(price, (int, float)) and isinstance(duration, (int, float)) and duration > 0:
                if currency == "CNY":
                    monthly_cny = price / duration
                elif currency == "USD":
                    monthly_cny = price * fx / duration
            item["monthly_cny"] = monthly_cny
            item["bucket_label"] = ""
            if item.get("comparable") and item.get("bucket"):
                parts = [
                    str(item.get("family_label") or ""),
                    str(item.get("plan_label") or ""),
                    str(item.get("form_label") or ""),
                    f"{duration:g} 个月" if isinstance(duration, (int, float)) else "",
                ]
                if item.get("variant_label"):
                    parts.append(str(item["variant_label"]))
                item["bucket_label"] = " · ".join(p for p in parts if p)
            item["history"] = _listing_history(int(row["id"]))
            accounts.append(item)

    api_models.sort(key=lambda x: (str(x.get("vendor_label") or ""), str(x.get("model_id") or ""), x["station_id"]))
    credits.sort(key=lambda x: (x["station_id"], x.get("face_value") is None, x.get("face_value") or 0, str(x.get("name"))))
    accounts.sort(key=lambda x: (x["station_id"], str(x.get("family_label") or ""), str(x.get("plan_label") or ""), -1 * (x.get("price") or 0)))

    # 事件流：保留最近 500 条用于展示，另算近 7 天总数。
    raw_events = []
    try:
        store2 = Store(cfg.db_path)
        since_7d = iso_utc(now - timedelta(days=7))
        events_7d = store2.events(since=since_7d)
        raw_events = store2.events(limit=500)
        store2.close()
    except Exception:
        events_7d = []
        raw_events = []
    events_view: list[dict[str, Any]] = []
    for e in raw_events:
        details = e.get("offer_kind")
        events_view.append(
            {
                "id": e.get("id"),
                "at": e.get("at"),
                "at_local": local_text(e.get("at"), "%Y-%m-%d %H:%M"),
                "date": local_text(e.get("at"), "%Y-%m-%d"),
                "time": local_text(e.get("at"), "%H:%M"),
                "station_id": e.get("station_id"),
                "station_name": e.get("station_name") or e.get("station_id"),
                "offer_id": e.get("offer_id"),
                "offer_name": e.get("offer_name") or "",
                "offer_kind": details,
                "type": e.get("type"),
                "type_label": EVENT_LABELS.get(str(e.get("type")), str(e.get("type"))),
                "summary": e.get("summary") or "",
                "old_value": e.get("old_value"),
                "new_value": e.get("new_value"),
            }
        )

    main_models = [m for m in api_models if m.get("mainstream")]
    vendors_main = sorted({str(m.get("vendor_label")) for m in main_models})
    enabled_stations = [s for s in stations_view if s["enabled"]]
    ok_stations = [s for s in enabled_stations if s["last_status"] in ("ok", "suspect")]
    api_price_sites = [s for s in stations_view if s["counts"].get("api_model", 0) > 0]
    account_sites = [s for s in stations_view if s["counts"].get("account", 0) > 0]
    comparable_buckets = sorted({a["bucket"] for a in accounts if a.get("comparable") and a.get("bucket")})

    view: dict[str, Any] = {
        "meta": {
            "app_version": __version__,
            "awaiting_delete": awaiting,
            "generated_at": now_iso,
            "generated_local": local_text(now_iso, "%Y-%m-%d %H:%M:%S"),
            "timezone": "Asia/Shanghai (UTC+8)",
            "fx": {"usd_cny": fx, "note": "美元按 settings.usd_cny_rate 手动配置汇率折算人民币，仅用于对比，不是实时汇率。"},
            "event_types": EVENT_LABELS,
            "compare_presets": cfg.catalog.get("compare_presets") or [],
        },
        "metrics": {
            "stations_total": len(stations_view),
            "stations_enabled": len(enabled_stations),
            "stations_ok": len(ok_stations),
            "stations_failed": sum(1 for s in enabled_stations if s["last_status"] == "failed"),
            "stations_never": sum(1 for s in enabled_stations if s["last_status"] == "never"),
            "api_price_sites": len(api_price_sites),
            "api_models_total": len(api_models),
            "api_mainstream_rows": len(main_models),
            "api_mainstream_vendors": len(vendors_main),
            "api_other_total": sum(s["counts"].get("api_other", 0) for s in stations_view),
            "accounts_total": len(accounts),
            "account_sites": len(account_sites),
            "account_buckets": len(comparable_buckets),
            "credits_total": len(credits),
            "events_7d": len(events_7d),
        },
        "stations": stations_view,
        "api_models": api_models,
        "accounts": accounts,
        "credits": credits,
        "events": events_view,
        "annual_usd_cny": fx,
    }
    return view


def build_dashboard(root: str | Path | None = None, now=None) -> Path:
    cfg = load_config(root)
    view = build_view(cfg, now=now)
    template_path = Path(__file__).resolve().parent / "templates" / "dashboard.html"
    template = template_path.read_text(encoding="utf-8")
    data_json = json.dumps(view, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    data_json = data_json.replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")
    html = template.replace("__PRICECOM_DATA__", data_json)
    cfg.dist_dir.mkdir(parents=True, exist_ok=True)
    target = cfg.dist_dir / "index.html"
    tmp = target.with_name("index.html.tmp")
    tmp.write_text(html, encoding="utf-8")
    os.replace(tmp, target)
    return target
