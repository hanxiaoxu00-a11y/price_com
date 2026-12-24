"""适配器共享数据类型。"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from ..normalize import Normalizer


@dataclass
class CollectContext:
    settings: dict[str, Any]
    normalizer: Normalizer
    root: Path
    sleep_fn: Callable[[float], None] = time.sleep
    rules: dict[str, str] = field(default_factory=dict)


@dataclass
class CollectResult:
    offers: list[dict[str, Any]]
    raw: Any = None
    meta: dict[str, Any] = field(default_factory=dict)
