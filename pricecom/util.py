"""时间与文本小工具。"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

LOCAL_TZ = timezone(timedelta(hours=8), name="Asia/Shanghai")


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso_utc(dt: datetime | None = None) -> str:
    """统一的秒级 UTC 时间字符串，便于 SQLite 按字典序排序。"""
    dt = dt or utc_now()
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(value: str) -> datetime:
    value = value.strip()
    if value.endswith("Z"):
        value = value[:-1] + "+00:00"
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def local_dt(value: str | datetime | None) -> datetime | None:
    if value is None:
        return None
    dt = parse_iso(value) if isinstance(value, str) else value
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(LOCAL_TZ)


def local_text(value: str | datetime | None, fmt: str = "%Y-%m-%d %H:%M") -> str:
    dt = local_dt(value)
    return dt.strftime(fmt) if dt else ""


def parse_duration(text: str) -> timedelta:
    """解析 30s / 15m / 6h / 2d 形式的间隔。"""
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*([smhd])\s*", text, re.I)
    if not m:
        raise ValueError(f"无法解析时长：{text!r}（示例：30m、6h、2d）")
    amount = float(m.group(1))
    unit = m.group(2).lower()
    return timedelta(seconds=amount * {"s": 1, "m": 60, "h": 3600, "d": 86400}[unit])


def clean_text(value) -> str:
    if value is None:
        return ""
    return re.sub(r"\s+", " ", str(value)).strip()


def to_float(value) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace(",", "").replace("¥", "").replace("￥", "").replace("$", "")
    if text in ("", "-", "--", "—", "null", "None"):
        return None
    try:
        return float(text)
    except ValueError:
        return None


def safe_round(value: float | None, digits: int = 10) -> float | None:
    return None if value is None else round(float(value), digits)
