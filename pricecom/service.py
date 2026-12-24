"""采集编排、变更检测与落库。"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .collectors import CollectContext, CollectResult, get_collector
from .config import AppConfig, SiteConfig, load_config
from .db import Store
from .sync import exclusive, inputs, pending, sync_urls
from .urls import canonical, read_prices
from .errors import SchemaError
from .normalize import TOKEN_FIELDS, TOKEN_FIELD_LABELS, Normalizer, price_text
from .util import iso_utc, utc_now


@dataclass
class CollectSummary:
    started_at: str
    finished_at: str
    outcomes: list[dict[str, Any]] = field(default_factory=list)
    dashboard: str | None = None


def _fmt_money(value: float | None, currency: str) -> str:
    return price_text(value, currency)


def _offer_price_label(offer: dict[str, Any]) -> str:
    currency = offer.get("currency") or "CNY"
    if offer.get("kind") == "api_model":
        p = offer.get("pricing") or {}
        return (
            f"输入 {_fmt_money(p.get('input_per_1m'), currency)}、"
            f"输出 {_fmt_money(p.get('output_per_1m'), currency)} / 百万 tokens"
        )
    return _fmt_money(offer.get("price"), currency)


def _precheck_offers(raw_offers: Any) -> tuple[list[dict[str, Any]], list[str]]:
    """逐条校验适配器结果；坏记录跳过，全部无效则由调用方按失败处理。"""
    warnings: list[str] = []
    if not isinstance(raw_offers, list):
        raise SchemaError("适配器返回的 offers 不是列表")
    valid: list[dict[str, Any]] = []
    seen: set[str] = set()
    allowed_kinds = {"api_model", "api_other", "api_credit", "account", "service", "other"}
    for index, offer in enumerate(raw_offers):
        if not isinstance(offer, dict):
            warnings.append(f"跳过第 {index + 1} 条非对象记录")
            continue
        ext = str(offer.get("external_id") or "").strip()
        name = str(offer.get("name") or "").strip()
        kind = offer.get("kind")
        if not ext or not name or kind not in allowed_kinds:
            warnings.append(f"跳过第 {index + 1} 条缺少标识/名称或 kind 非法的记录")
            continue
        if ext in seen:
            warnings.append(f"跳过重复 external_id：{ext}")
            continue
        if kind in ("account", "api_credit", "service", "other"):
            price = offer.get("price")
            if not isinstance(price, (int, float)) or isinstance(price, bool) or price < 0:
                warnings.append(f"跳过缺少有效价格的记录：{ext}")
                continue
        if kind == "api_model":
            if not isinstance(offer.get("pricing"), dict):
                warnings.append(f"跳过缺少 pricing 字典的模型：{ext}")
                continue
        seen.add(ext)
        valid.append(offer)
    return valid, warnings


def _changed_vector(offer: dict[str, Any]) -> list[tuple[str, float | None]]:
    if offer.get("kind") != "api_model":
        return [("价格", offer.get("price"))]
    rows: list[tuple[str, float | None]] = []
    pricing = offer.get("pricing") or {}
    for key in TOKEN_FIELDS:
        rows.append((TOKEN_FIELD_LABELS[key], pricing.get(key)))
    tiers = offer.get("tiers") or []
    for i, tier in enumerate(tiers[1:], start=2):
        lo = tier.get("min_tokens")
        hi = tier.get("max_tokens")
        lo_txt = f"{lo:,}" if isinstance(lo, (int, float)) else "0"
        hi_txt = f"{hi:,}" if isinstance(hi, (int, float)) else "∞"
        tp = tier.get("pricing") or {}
        for key in TOKEN_FIELDS:
            if tp.get(key) is not None:
                rows.append((f"{TOKEN_FIELD_LABELS[key]}（第{i}档 {lo_txt}–{hi_txt} tokens）", tp.get(key)))
    return rows


def diff_offer(prev: dict[str, Any], new: dict[str, Any]) -> dict[str, Any] | None:
    """比较前后两次快照；返回事件类型、摘要和详情，无变化则返回 None。"""
    currency_old = str(prev.get("currency") or "")
    currency_new = str(new.get("currency") or "")
    if prev.get("kind") == "api_model" and new.get("kind") == "api_model":
        old_map = dict(_changed_vector(prev))
        new_map = dict(_changed_vector(new))
        changed: list[dict[str, Any]] = []
        labels = list(old_map.keys()) + [k for k in new_map.keys() if k not in old_map]
        for label in labels:
            old_val = old_map.get(label)
            new_val = new_map.get(label)
            if old_val is None and new_val is None:
                continue
            if old_val is None:
                changed.append({"field": label, "old": None, "new": new_val})
            elif new_val is None:
                changed.append({"field": label, "old": old_val, "new": None})
            elif abs(float(new_val) - float(old_val)) > 1e-12:
                changed.append({"field": label, "old": old_val, "new": new_val})
        if currency_old != currency_new:
            return {
                "type": "price_mixed",
                "summary": f"计价币种变化：{currency_old} → {currency_new}",
                "old_value": None,
                "new_value": None,
                "details": {"changed": changed, "currency_old": currency_old, "currency_new": currency_new},
            }
        if not changed:
            return None
        has_removed_or_added = any(c["old"] is None or c["new"] is None for c in changed)
        deltas = [
            float(c["new"]) - float(c["old"])
            for c in changed
            if c["old"] is not None and c["new"] is not None
        ]
        if has_removed_or_added:
            event_type = "price_mixed"
        elif deltas and all(d > 0 for d in deltas):
            event_type = "price_up"
        elif deltas and all(d < 0 for d in deltas):
            event_type = "price_down"
        else:
            event_type = "price_mixed"
        parts = []
        for c in changed[:3]:
            if c["old"] is None:
                parts.append(f"{c['field']} 新增 {c['new']:g}")
            elif c["new"] is None:
                parts.append(f"{c['field']} 移除（原 {c['old']:g}）")
            else:
                parts.append(f"{c['field']} {c['old']:g} → {c['new']:g}")
        if len(changed) > 3:
            parts.append(f"等 {len(changed)} 项")
        old_ref = next((v for k, v in old_map.items() if k.startswith("输入") and v is not None), None)
        new_ref = next((v for k, v in new_map.items() if k.startswith("输入") and v is not None), None)
        return {
            "type": event_type,
            "summary": "；".join(parts) + f"（{currency_new} / 百万 tokens）",
            "old_value": old_ref,
            "new_value": new_ref,
            "details": {
                "changed": changed,
                "currency": currency_new,
                "multiplier": new.get("multiplier"),
                "group_name": new.get("group_name"),
            },
        }

    old_price = prev.get("price")
    new_price = new.get("price")
    meta_changed: list[str] = []
    if currency_old != currency_new:
        meta_changed.append(f"币种 {currency_old} → {currency_new}")
    both_numeric = isinstance(old_price, (int, float)) and isinstance(new_price, (int, float))
    price_changed = (
        abs(float(old_price) - float(new_price)) > 1e-9 if both_numeric else old_price != new_price
    )
    if not price_changed and not meta_changed:
        return None
    if not price_changed:
        return {
            "type": "price_mixed",
            "summary": "；".join(meta_changed),
            "old_value": None,
            "new_value": None,
            "details": {
                "changed": [],
                "old_price": old_price,
                "new_price": new_price,
                "currency_old": currency_old,
                "currency_new": currency_new,
            },
        }
    pct = ""
    if isinstance(old_price, (int, float)) and isinstance(new_price, (int, float)) and old_price != 0:
        pct = f"（{(float(new_price) - float(old_price)) / float(old_price) * 100:+.1f}%）"
    summary = f"价格 {_fmt_money(old_price, currency_old)} → {_fmt_money(new_price, currency_new)}{pct}"
    if meta_changed:
        summary += "；" + "；".join(meta_changed)
    if currency_old != currency_new or not isinstance(old_price, (int, float)) or not isinstance(new_price, (int, float)):
        event_type = "price_mixed"
    elif float(new_price) > float(old_price):
        event_type = "price_up"
    else:
        event_type = "price_down"
    return {
        "type": event_type,
        "summary": summary,
        "old_value": old_price if isinstance(old_price, (int, float)) else None,
        "new_value": new_price if isinstance(new_price, (int, float)) else None,
        "details": {
            "changed": [{"field": "价格", "old": old_price, "new": new_price}],
            "currency_old": currency_old,
            "currency_new": currency_new,
        },
    }


def _apply_snapshot(
    store: Store,
    cfg: AppConfig,
    site: SiteConfig,
    offers: list[dict[str, Any]],
    run_id: int,
    captured_at: str,
    warnings: list[str],
    incomplete: bool = False,
) -> tuple[dict[str, Any], bool]:
    settings = cfg.settings
    prev_active = store.get_active_offers(site.id)
    previous_success = store.last_successful_run(site.id, exclude_run_id=run_id)
    had_baseline = previous_success is not None
    drop_ratio = float(settings.get("suspect_drop_ratio", 0.5))
    min_previous = int(settings.get("suspect_min_previous", 5))
    suspect = incomplete or bool(
        had_baseline
        and len(prev_active) >= min_previous
        and len(offers) < len(prev_active) * drop_ratio
    )
    stats: dict[str, Any] = {
        "items": len(offers),
        "previous_active": len(prev_active),
        "baseline": not had_baseline,
        "suspect": suspect,
        "new": 0,
        "price_up": 0,
        "price_down": 0,
        "price_mixed": 0,
        "delisted": 0,
        "relisted": 0,
        "renamed": 0,
        "stock_change": 0,
        "warnings": list(warnings),
    }
    seen: set[str] = set()
    for offer in offers:
        ext = str(offer["external_id"])
        seen.add(ext)
        existing = store.get_offer(site.id, ext)
        if existing is None:
            offer_id = store.insert_offer(site.id, offer, captured_at)
            store.add_observation(offer_id, site.id, run_id, captured_at, offer)
            if had_baseline:
                stats["new"] += 1
                store.add_event(
                    run_id=run_id,
                    station_id=site.id,
                    offer_id=offer_id,
                    at=captured_at,
                    type="new",
                    new_value=offer.get("price") if isinstance(offer.get("price"), (int, float)) else None,
                    summary=f"上新：{offer['name']}｜{_offer_price_label(offer)}",
                    details={"kind": offer.get("kind"), "offer": offer},
                )
            continue

        offer_id = int(existing["id"])
        prev = existing["current"] or {}
        if existing["status"] == "delisted":
            stats["relisted"] += 1
            store.add_event(
                run_id=run_id,
                station_id=site.id,
                offer_id=offer_id,
                at=captured_at,
                type="relisted",
                new_value=offer.get("price") if isinstance(offer.get("price"), (int, float)) else None,
                summary=f"重新上架：{offer['name']}｜{_offer_price_label(offer)}",
                details={"previous_delisted_at": existing.get("delisted_at"), "offer": offer},
            )
        if existing["name"] != offer["name"]:
            stats["renamed"] += 1
            store.add_event(
                run_id=run_id,
                station_id=site.id,
                offer_id=offer_id,
                at=captured_at,
                type="renamed",
                summary=f"改名：{existing['name']} → {offer['name']}",
                details={"old_name": existing["name"], "new_name": offer["name"]},
            )
        change = diff_offer(prev, offer)
        if change is not None:
            stats[change["type"]] += 1
            store.add_event(
                run_id=run_id,
                station_id=site.id,
                offer_id=offer_id,
                at=captured_at,
                type=change["type"],
                old_value=change.get("old_value"),
                new_value=change.get("new_value"),
                summary=change["summary"],
                details=change.get("details"),
            )
        old_available = prev.get("available")
        new_available = offer.get("available")
        if (
            isinstance(old_available, bool)
            and isinstance(new_available, bool)
            and old_available != new_available
        ):
            stats["stock_change"] += 1
            store.add_event(
                run_id=run_id,
                station_id=site.id,
                offer_id=offer_id,
                at=captured_at,
                type="stock_change",
                summary=f"可售状态：{'有货' if old_available else '缺货'} → {'有货' if new_available else '缺货'}｜{offer['name']}",
                details={"old_available": old_available, "new_available": new_available},
            )
        store.update_offer_seen(offer_id, offer, captured_at)
        store.add_observation(offer_id, site.id, run_id, captured_at, offer)

    if had_baseline:
        missing = [ext for ext in prev_active if ext not in seen]
        if site.pages:
            missing = [ext for ext in missing if set(prev_active[ext]["current"].get(
                "source_pages", [canonical(site.homepage)])).intersection(site.pages)]
        if incomplete:
            stats["suspect_skipped_delist"] = len(missing)
        elif suspect:
            stats["suspect_skipped_delist"] = len(missing)
            stats["warnings"].append(
                f"商品数 {len(offers)} 相比上次在售 {len(prev_active)} 下降超过阈值，运行标记为存疑，跳过 {len(missing)} 条下架判定"
            )
        else:
            for ext in missing:
                prev_offer = prev_active[ext]
                offer_id = int(prev_offer["id"])
                stats["delisted"] += 1
                store.mark_delisted(offer_id, captured_at)
                old = prev_offer["current"] or {}
                store.add_event(
                    run_id=run_id,
                    station_id=site.id,
                    offer_id=offer_id,
                    at=captured_at,
                    type="delisted",
                    old_value=old.get("price") if isinstance(old.get("price"), (int, float)) else None,
                    summary=f"下架/不再公开可见：{prev_offer['name']}｜最后价格 {_offer_price_label(old)}",
                    details={"last_captured_at": prev_offer.get("last_seen_at"), "last": old},
                )
    store.commit()
    return stats, suspect


def _archive_raw(
    cfg: AppConfig, run_id: int, site: SiteConfig, captured_at: str, result: CollectResult
) -> str:
    cfg.raw_dir.mkdir(parents=True, exist_ok=True)
    filename = f"{run_id:05d}_{site.id}.json"
    path = cfg.raw_dir / filename
    payload = {
        "run_id": run_id,
        "station_id": site.id,
        "station_name": site.name,
        "captured_at": captured_at,
        "homepage": site.homepage,
        "meta": result.meta,
        "raw": result.raw,
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=1, allow_nan=False), encoding="utf-8")
    return filename


def _cleanup_raw(store: Store, raw_dir: Path, keep: int) -> None:
    if keep <= 0:
        return
    base = raw_dir.resolve()
    for filename in store.raw_files_older_than_latest(keep):
        candidate = (raw_dir / filename).resolve()
        if candidate.parent == base and candidate.is_file():
            try:
                candidate.unlink()
            except OSError:
                pass


def _format_error(exc: Exception) -> str:
    message = str(exc).strip() or type(exc).__name__
    if isinstance(exc, (SchemaError,)) or type(exc).__module__.startswith("pricecom") or type(exc).__module__ == "requests":
        return message
    return f"{type(exc).__name__}: {message}"


def collect_pages(site, ctx, prices):
    from dataclasses import replace

    if not site.pages:
        return get_collector(site.adapter)(site, ctx)
    base = canonical(site.homepage)
    offers = {}
    failures = []
    archives = {}
    meta = {}
    pages = sorted(site.pages, key=lambda url: url != base)
    rules = {page: ctx.rules[page] for page in pages if page in ctx.rules}

    def merge(offer, page):
        ext = offer["external_id"]
        if ext in offers:
            if page not in offers[ext]["source_pages"]:
                offers[ext]["source_pages"].append(page)
        else:
            offers[ext] = dict(offer, source_pages=[page])

    for page in pages:
        target = site
        if page != base:
            target = replace(site, homepage=page, adapter="probe", options={"url": page})
        try:
            result = get_collector(target.adapter)(target, ctx)
            if not result.offers:
                raise SchemaError("未发现商品")
            for offer in result.offers:
                merge(offer, page)
            archives[page] = result.raw
            if not meta:
                meta.update(result.meta)
            if result.meta.get("rule"):
                rules[page] = result.meta["rule"]
            if result.meta.get("review"):
                failures.append(f"{page} {result.meta['review']}")
        except Exception as exc:
            failures.append(f"{page} {_format_error(exc)}")
    for page in pages:
        for fields in prices.get(page, {}).values():
            offer = ctx.normalizer.build_listing_offer(**fields)
            offer["csv_price"] = True
            offer.setdefault("tags", []).append("人工报价")
            merge(offer, page)
    if not offers:
        raise SchemaError("；".join(failures))
    if rules:
        meta["rules"] = rules
    if failures:
        meta["page_errors"] = failures
    raw = archives[base] if len(archives) == 1 and base in archives else archives
    return CollectResult(offers=list(offers.values()), raw=raw, meta=meta)


def collect_all(root=None, **kwargs):
    with exclusive(root):
        return _collect_all(root, **kwargs)


def _collect_all(
    root: str | Path | None = None,
    *,
    site_ids: list[str] | None = None,
    build: bool = True,
    out: Callable[[str], None] | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
    now_fn: Callable[[], Any] = utc_now,
    confirm=None,
    changed=None,
) -> CollectSummary:
    snapshot = inputs(root)
    cfg = load_config(root)
    prices = read_prices(cfg.root)
    log = out or (lambda _msg: None)
    if site_ids:
        chosen: list[SiteConfig] = []
        for sid in site_ids:
            site = cfg.site(sid)
            if not site.enabled:
                raise SchemaError(f"站点已禁用：{sid}")
            if site not in chosen:
                chosen.append(site)
        sites = chosen
    else:
        sites = cfg.enabled_sites()
    if changed is not None:
        sites = [s for s in sites if changed.get(s.id) != s.pages]

    started_at = iso_utc(now_fn())
    summary = CollectSummary(started_at=started_at, finished_at=started_at)
    store = Store(cfg.db_path)
    try:
        purged = sync_urls(cfg, store, snapshot, confirm if not site_ids else None, log)
        store.sync_stations(cfg.sites)
    except BaseException:
        store.close()
        raise
    normalizer = Normalizer(cfg.catalog)
    ctx = CollectContext(settings=cfg.settings, normalizer=normalizer, root=cfg.root, sleep_fn=sleep_fn)
    delay = float(cfg.settings.get("site_delay_seconds", 0.8))
    try:
        for index, site in enumerate(sites):
            if index > 0 and delay > 0:
                sleep_fn(delay)
            started = iso_utc(now_fn())
            run_id = store.create_run(site.id, started)
            outcome: dict[str, Any] = {
                "station_id": site.id,
                "station_name": site.name,
                "run_id": run_id,
                "status": "failed",
                "count": 0,
                "error": None,
                "stats": {},
            }
            raw_path: Path | None = None
            log(f"[{index + 1}/{len(sites)}] {site.name}（{site.id}）开始采集…")
            try:
                previous = store.last_successful_run(site.id)
                previous_meta = json.loads(previous["meta_json"] or "{}") if previous else {}
                ctx.rules = previous_meta.get("rules", {})
                result = collect_pages(site, ctx, prices)
                valid, pre_warnings = _precheck_offers(result.offers)
                if not valid:
                    raise SchemaError("采集结果没有通过校验的商品记录")
                meta_warnings = result.meta.get("warnings") if isinstance(result.meta, dict) else None
                warnings = list(pre_warnings)
                if isinstance(meta_warnings, list):
                    warnings.extend(str(w) for w in meta_warnings)
                errors = result.meta.get("page_errors", [])
                if errors:
                    warnings.append("；".join(errors))
                captured_at = iso_utc(now_fn())
                raw_filename: str | None = None
                try:
                    raw_filename = _archive_raw(cfg, run_id, site, captured_at, result)
                    raw_path = cfg.raw_dir / raw_filename
                    stats, suspect = _apply_snapshot(
                        store, cfg, site, valid, run_id, captured_at, warnings, incomplete=bool(errors)
                    )
                except Exception:
                    store.conn.rollback()
                    if raw_path is not None and raw_path.exists():
                        try:
                            raw_path.unlink()
                        except OSError:
                            pass
                    raise
                finished = iso_utc(now_fn())
                status = "suspect" if suspect else "ok"
                store.finish_run(
                    run_id,
                    finished_at=finished,
                    status=status,
                    item_count=len(valid),
                    stats=stats,
                    error="；".join(stats["warnings"][-1:]) if suspect else None,
                    raw_file=raw_filename,
                    meta=result.meta,
                )
                store.set_station_status(
                    site.id,
                    attempt_at=finished,
                    status=status,
                    error="；".join(stats["warnings"][-1:]) if suspect else None,
                    success_at=finished,
                )
                outcome.update(status=status, count=len(valid), stats=stats)
                flags = []
                if stats.get("baseline"):
                    flags.append("基线")
                for key, label in (
                    ("new", "上新"),
                    ("price_up", "涨价"),
                    ("price_down", "降价"),
                    ("price_mixed", "价格口径变化"),
                    ("delisted", "下架"),
                    ("relisted", "重新上架"),
                    ("renamed", "改名"),
                    ("stock_change", "可售状态变化"),
                ):
                    if stats.get(key):
                        flags.append(f"{label} {stats[key]}")
                if suspect:
                    flags.append("存疑，未判定下架")
                log(f"    -> {status.upper()}：{len(valid)} 条" + ("；" + "，".join(flags) if flags else ""))
            except Exception as exc:
                error = _format_error(exc)
                finished = iso_utc(now_fn())
                store.conn.rollback()
                store.finish_run(
                    run_id, finished_at=finished, status="failed", item_count=0, error=error
                )
                store.set_station_status(site.id, attempt_at=finished, status="failed", error=error)
                outcome.update(status="failed", error=error)
                log(f"    -> FAILED：{error}")
            summary.outcomes.append(outcome)
        pending(cfg, store)
        _cleanup_raw(store, cfg.raw_dir, int(cfg.settings.get("raw_keep_runs", 120)))
    finally:
        store.close()

    summary.finished_at = iso_utc(now_fn())
    if build or purged:
        from .render import build_dashboard

        output = build_dashboard(cfg.root)
        summary.dashboard = str(output)
        log(f"看板已生成：{output}")
    return summary
