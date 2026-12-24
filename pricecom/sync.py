"""清单同步、互斥和确认清理。"""
from __future__ import annotations

import json
from contextlib import contextmanager
from pathlib import Path

from .config import default_root
from .errors import ConfigError


@contextmanager
def exclusive(root, name="collect"):
    directory = (Path(root) if root else default_root()) / "data"
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / (name + ".lock")).open("a+b") as stream:
        stream.seek(0)
        try:
            import os
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise Busy(f"{name} 已在运行，请稍后再试") from exc
        yield


class Busy(ConfigError):
    pass


def inputs(root):
    root = Path(root) if root else default_root()
    return tuple(p.read_bytes() if p.exists() else None for p in
                 (root / "config/urls.txt", root / "manual/prices.csv"))


def sync_urls(cfg, store, snapshot, confirm, log):
    conn = store.conn
    key = "url_pages"
    row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    if snapshot[0] is None:
        if row:
            raise ConfigError("urls.txt 缺失，请恢复文件后再采集")
        return False
    old = json.loads(row[0]) if row else {}
    current = {s.id: list(s.pages + s.paused) for s in cfg.sites}
    if not row:
        from .urls import canonical
        from .config import _read_yaml
        templates = _read_yaml(cfg.root / "config/sites.yaml")["sites"]
        ids = {str(s["id"]) for s in templates}
        for st in store.get_stations():
            if st["id"] in ids:
                old[st["id"]] = [canonical(st["homepage"])]
    removed = {sid: sorted(set(urls) - set(current.get(sid, []))) for sid, urls in old.items()}
    removed = {sid: urls for sid, urls in removed.items() if urls}
    accepted = False
    if removed:
        for sid, urls in removed.items():
            total = conn.execute("SELECT COUNT(*) FROM observations WHERE station_id=?", (sid,)).fetchone()[0]
            scope = "整站" if sid not in current else "仅该页独有商品"
            log(f"待永久清理 {sid}（{scope}，全站共 {total} 条价格观测）：{', '.join(urls)}")
        accepted = bool(confirm and confirm("不可恢复。输入 DELETE 确认清理，回车保留："))
        if not accepted:
            log("历史已保留。请在前台运行 python -m pricecom collect 确认，或恢复网址。")
            for sid, urls in removed.items():
                current.setdefault(sid, []).extend(urls)
    if inputs(cfg.root) != snapshot:
        raise ConfigError("维护文件已变化，已取消本次同步")
    with conn:
        if accepted:
            for sid, urls in removed.items():
                if sid in current:
                    for item in store.all_offers():
                        if item["station_id"] != sid:
                            continue
                        sources = item["current"].get("source_pages", old[sid] if len(old[sid]) == 1 else [])
                        if sources and set(sources).issubset(urls):
                            for table in ("events", "observations"):
                                conn.execute(f"DELETE FROM {table} WHERE offer_id=?", (item["id"],))
                            conn.execute("DELETE FROM offers WHERE id=?", (item["id"],))
                    continue
                for run in conn.execute("SELECT id,raw_file FROM runs WHERE station_id=?", (sid,)):
                    filename = f"{run['id']:05d}_{sid}.json"
                    if run["raw_file"] == filename and Path(filename).name == filename:
                        path = cfg.raw_dir / filename
                        if path.resolve().parent != cfg.raw_dir.resolve():
                            raise ConfigError("归档路径异常，已停止清理")
                        path.unlink(missing_ok=True)
                for table in ("observations", "events", "offers", "runs"):
                    conn.execute(f"DELETE FROM {table} WHERE station_id=?", (sid,))
                conn.execute("DELETE FROM stations WHERE id=?", (sid,))
        conn.execute("INSERT OR REPLACE INTO meta(key,value) VALUES(?,?)", (key, json.dumps(current)))
    return accepted


def pending(cfg, store):
    if not (cfg.root / "config/urls.txt").exists():
        return
    lines = ["# 待适配网站", "", "自动生成。请核实公开价格来源，补充适配器和离线测试，保留原站点 ID。", ""]
    for site in cfg.enabled_sites():
        row = store.get_station(site.id)
        if row["last_error"] and row["last_status"] in ("failed", "suspect"):
            lines.extend([f"## {site.name} ({site.id})", *site.pages,
                          f"当前适配器 {site.adapter}", row["last_error"],
                          "可先用 manual/prices.csv 补价，然后重新采集。", ""])
    path = cfg.root / "pending/sites.md"
    path.parent.mkdir(exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")
