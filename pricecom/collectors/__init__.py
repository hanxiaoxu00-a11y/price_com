"""采集适配器注册表。新增平台适配器后在这里登记即可。"""

from __future__ import annotations

from typing import Any, Callable

from ..errors import ConfigError
from . import haocunai, laozhang, probe, stariver, wzyp, xiaocao, yi16688
from .base import CollectContext, CollectResult

Collector = Callable[[Any, CollectContext], CollectResult]

COLLECTORS: dict[str, Collector] = {
    "laozhang": laozhang.collect,
    "haocunai": haocunai.collect,
    "probe": probe.collect,
    "stariver": stariver.collect,
    "xiaocao": xiaocao.collect,
    "yi16688": yi16688.collect,
    "wzyp": wzyp.collect,
}


def get_collector(name: str) -> Collector:
    try:
        return COLLECTORS[name]
    except KeyError as exc:
        known = ", ".join(sorted(COLLECTORS))
        raise ConfigError(f"未知适配器：{name}（可用：{known}）") from exc


__all__ = ["CollectContext", "CollectResult", "COLLECTORS", "get_collector"]
