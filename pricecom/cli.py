"""命令行入口：collect / build / watch / status / changes。"""

from __future__ import annotations

import argparse
import csv
import sys
import time
import traceback
import webbrowser
from pathlib import Path

from .config import load_config
from .db import Store
from .errors import PriceComError
from .render import EVENT_LABELS, build_dashboard
from .service import collect_all
from .sync import Busy, exclusive, inputs
from .util import iso_utc, local_text, parse_duration, utc_now


def _safe_console() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(errors="replace")
        except Exception:
            pass


def confirm_delete(prompt):
    return bool(sys.stdin and sys.stdin.isatty() and input(prompt).strip() == "DELETE")


def cmd_listen(args):
    with exclusive(args.root, "listen"):
        previous = None
        pages = {}
        print("监听 urls.txt 和 prices.csv，按 Ctrl+C 退出。")
        while True:
            try:
                snapshot = inputs(args.root)
                if snapshot != previous:
                    time.sleep(1)
                    if snapshot != inputs(args.root):
                        continue
                    cfg = load_config(args.root)
                    changed = pages if previous and previous[1] == snapshot[1] else None
                    collect_all(args.root, changed=changed, out=print)
                    pages = {s.id: s.pages for s in cfg.sites}
                    previous = snapshot
            except Busy:
                pass
            except (OSError, PriceComError, ValueError, csv.Error) as exc:
                print(f"监听同步失败：{exc}", file=sys.stderr)
                time.sleep(4)
            time.sleep(1)


def cmd_collect(args) -> int:
    summary = collect_all(
        args.root,
        site_ids=args.site or None,
        build=not args.no_build,
        confirm=confirm_delete,
        out=print,
    )
    ok = sum(1 for o in summary.outcomes if o["status"] in ("ok", "suspect"))
    failed = len(summary.outcomes) - ok
    print(f"\n采集完成：成功/存疑 {ok} 个站点，失败 {failed} 个站点。")
    for o in summary.outcomes:
        if o["status"] == "failed":
            print(f"  - 失败：{o['station_name']}（{o['station_id']}）：{o.get('error')}")
    if summary.dashboard:
        print(f"看板：{summary.dashboard}")
    if args.open and summary.dashboard:
        webbrowser.open(Path(summary.dashboard).resolve().as_uri())
    return 0 if ok or not failed else 1


def cmd_build(args) -> int:
    with exclusive(args.root):
        output = build_dashboard(args.root)
    print(f"看板已生成：{output}")
    if args.open:
        webbrowser.open(output.resolve().as_uri())
    return 0


def cmd_watch(args) -> int:
    try:
        interval = parse_duration(args.interval)
    except ValueError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    cycles = 0
    try:
        while True:
            cycles += 1
            print(f"\n===== 第 {cycles} 轮 · {local_text(utc_now(), '%Y-%m-%d %H:%M:%S')} =====")
            try:
                summary = collect_all(
                    args.root,
                    site_ids=args.site or None,
                    build=True,
                    out=print,
                )
                ok = sum(1 for o in summary.outcomes if o["status"] in ("ok", "suspect"))
                print(f"本轮完成：{ok}/{len(summary.outcomes)} 个站点成功或存疑。")
            except KeyboardInterrupt:
                raise
            except Exception as exc:  # 单个周期出错不退出长期任务
                print(f"本轮出错：{type(exc).__name__}: {exc}", file=sys.stderr)
            if args.max_cycles and cycles >= args.max_cycles:
                print(f"已达到 --max-cycles={args.max_cycles}，退出。")
                break
            next_at = local_text(utc_now() + interval, "%Y-%m-%d %H:%M:%S")
            print(f"下一次采集：{next_at}（间隔 {args.interval}）。按 Ctrl+C 停止。")
            time.sleep(interval.total_seconds())
    except KeyboardInterrupt:
        print("\n已停止 watch。")
        return 0
    return 0


def cmd_status(args) -> int:
    cfg = load_config(args.root)
    if not cfg.db_path.exists():
        print(f"尚未采集：找不到 {cfg.db_path}。请先运行 python -m pricecom collect。")
        return 0
    with Store(cfg.db_path) as store:
        rows = store.get_stations()
        offers = store.all_offers()
        active = [o for o in offers if o["status"] == "active"]
        labels = {"ok": "正常", "suspect": "存疑", "failed": "失败", None: "未采集"}
        print(f"数据库：{cfg.db_path}")
        print(f"{'站点':<24}{'状态':<8}{'在售':>6}  {'最近成功':<18}  说明")
        print("-" * 96)
        for st in rows:
            count = sum(1 for o in active if o["station_id"] == st["id"])
            status = "停用" if not st["enabled"] else labels.get(st["last_status"], str(st["last_status"]))
            success = local_text(st["last_success_at"]) if st["last_success_at"] else "—"
            note = st["last_error"] or ""
            if len(note) > 52:
                note = note[:51] + "…"
            print(f"{st['name']:<24}{status:<8}{count:>6}  {success:<18}  {note}")
    return 0


def cmd_changes(args) -> int:
    cfg = load_config(args.root)
    if not cfg.db_path.exists():
        print(f"尚未采集：找不到 {cfg.db_path}。请先运行 python -m pricecom collect。")
        return 0
    since = None
    if args.since and args.since.lower() != "all":
        try:
            since = iso_utc(utc_now() - parse_duration(args.since))
        except ValueError as exc:
            print(f"错误：{exc}", file=sys.stderr)
            return 2
    with Store(cfg.db_path) as store:
        events = store.events(limit=None, since=since)
    if args.type:
        events = [e for e in events if e["type"] == args.type]
    events = events[: max(0, args.limit)]
    if not events:
        print("这个范围内没有变更记录。（首次采集只建立基线）")
        return 0
    for e in events:
        label = EVENT_LABELS.get(str(e["type"]), str(e["type"]))
        when = local_text(e["at"])
        station = e.get("station_name") or e.get("station_id")
        print(f"{when}  [{label}] {station}｜{e.get('offer_name') or ''}")
        if e.get("summary"):
            print(f"    {e['summary']}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--root",
        default=None,
        help="项目根目录（包含 config/ 的目录）；默认是 pricecom 源码所在项目或环境变量 PRICECOM_ROOT",
    )
    common.add_argument("--debug", action="store_true", help="出错时打印完整 Python 堆栈（调试用）")
    parser = argparse.ArgumentParser(
        prog="pricecom",
        description="price_com：公开采集多个中转站的价格，保留 SQLite 历史并生成离线对比看板。",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("collect", parents=[common], help="采集所有启用站点或指定站点，检测变更并重建看板")
    p.add_argument("--site", action="append", help="只采集指定站点 id（可重复或逗号分隔）；默认全部启用站点")
    p.add_argument("--no-build", action="store_true", help="只采集入库，不重建看板")
    p.add_argument("--open", action="store_true", help="采集完成后打开看板")
    p.set_defaults(func=cmd_collect)

    p = sub.add_parser("listen", parents=[common], help="启动时采集，随后监听网址清单和人工价格")
    p.set_defaults(func=cmd_listen)

    p = sub.add_parser("build", parents=[common], help="只从历史库重建看板")
    p.add_argument("--open", action="store_true", help="生成后在默认浏览器打开")
    p.set_defaults(func=cmd_build)

    p = sub.add_parser("watch", parents=[common], help="前台定时循环：立即采集一次，然后按间隔重复")
    p.add_argument("--interval", default="6h", help="采集间隔，如 30m / 6h / 1d（默认 6h）")
    p.add_argument("--site", action="append", help="只采集指定站点 id（可重复）；默认全部启用站点")
    p.add_argument("--max-cycles", type=int, default=0, help="最多运行几轮（调试用；0 表示无限循环）")
    p.set_defaults(func=cmd_watch)

    p = sub.add_parser("status", parents=[common], help="查看站点最近状态与在售数量")
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("changes", parents=[common], help="在命令行查看变更事件")
    p.add_argument("--since", default="7d", help="近多久的事件，如 24h / 7d / all（默认 7d）")
    p.add_argument("--limit", type=int, default=50, help="最多显示条数（默认 50）")
    p.add_argument("--type", default=None, choices=list(EVENT_LABELS.keys()), help="只看某类事件")
    p.set_defaults(func=cmd_changes)
    return parser


def _normalize_site_args(args) -> None:
    if getattr(args, "site", None):
        expanded: list[str] = []
        for item in args.site:
            for part in str(item).split(","):
                part = part.strip()
                if part and part not in expanded:
                    expanded.append(part)
        args.site = expanded


def main(argv: list[str] | None = None) -> int:
    _safe_console()
    parser = build_parser()
    args = parser.parse_args(argv)
    _normalize_site_args(args)
    try:
        return int(args.func(args) or 0)
    except KeyboardInterrupt:
        print("\n已中断。", file=sys.stderr)
        return 130
    except PriceComError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"未预期错误：{type(exc).__name__}: {exc}", file=sys.stderr)
        if getattr(args, "debug", False) or os_env_debug():
            traceback.print_exc()
        return 1


def os_env_debug() -> bool:
    import os

    return os.environ.get("PRICECOM_DEBUG") == "1"


if __name__ == "__main__":
    raise SystemExit(main())
