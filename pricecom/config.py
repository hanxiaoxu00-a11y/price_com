"""读取 YAML 配置。"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from .errors import ConfigError


@dataclass
class SiteConfig:
    id: str
    name: str
    homepage: str
    adapter: str
    enabled: bool = True
    description: str = ""
    options: dict[str, Any] = field(default_factory=dict)
    pages: tuple[str, ...] = ()
    paused: tuple[str, ...] = ()


@dataclass
class AppConfig:
    root: Path
    settings: dict[str, Any]
    sites: list[SiteConfig]
    catalog: dict[str, Any]

    @property
    def data_dir(self) -> Path:
        return self.root / "data"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "price_history.db"

    @property
    def raw_dir(self) -> Path:
        return self.data_dir / "raw"

    @property
    def dist_dir(self) -> Path:
        return self.root / "dist"

    @property
    def manual_dir(self) -> Path:
        return self.root / "manual"

    def site(self, site_id: str) -> SiteConfig:
        for site in self.sites:
            if site.id == site_id:
                return site
        raise ConfigError(f"未知站点：{site_id}")

    def enabled_sites(self) -> list[SiteConfig]:
        return [s for s in self.sites if s.enabled]


def default_root() -> Path:
    env = os.environ.get("PRICECOM_ROOT")
    if env:
        return Path(env).expanduser().resolve()
    return Path(__file__).resolve().parent.parent


def _read_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise ConfigError(f"缺少配置文件：{path}")
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ConfigError(f"YAML 解析失败：{path}：{exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"配置文件顶层应为映射：{path}")
    return data


def load_config(root: str | Path | None = None) -> AppConfig:
    root = Path(root).expanduser().resolve() if root else default_root()
    sites_doc = _read_yaml(root / "config" / "sites.yaml")
    catalog = _read_yaml(root / "config" / "catalog.yaml")

    settings = sites_doc.get("settings") or {}
    raw_sites = sites_doc.get("sites") or []
    if not isinstance(raw_sites, list):
        raise ConfigError("sites.yaml 的 sites 必须是列表")

    sites: list[SiteConfig] = []
    seen: set[str] = set()
    for i, raw in enumerate(raw_sites):
        if not isinstance(raw, dict):
            raise ConfigError(f"sites[{i}] 必须是映射")
        missing = [k for k in ("id", "name", "homepage", "adapter") if not raw.get(k)]
        if missing:
            raise ConfigError(f"sites[{i}] 缺少字段：{', '.join(missing)}")
        site_id = str(raw["id"]).strip()
        if site_id in seen:
            raise ConfigError(f"站点 id 重复：{site_id}")
        seen.add(site_id)
        if not str(site_id).replace("_", "").replace("-", "").isalnum():
            raise ConfigError(f"站点 id 只能包含字母、数字、下划线和连字符：{site_id}")
        sites.append(
            SiteConfig(
                id=site_id,
                name=str(raw["name"]).strip(),
                homepage=str(raw["homepage"]).strip(),
                adapter=str(raw["adapter"]).strip(),
                enabled=bool(raw.get("enabled", True)),
                description=str(raw.get("description") or "").strip(),
                options=dict(raw.get("options") or {}),
            )
        )
    if not sites:
        raise ConfigError("sites.yaml 中至少需要一个站点")

    settings.setdefault("timezone", "Asia/Shanghai")
    settings.setdefault("usd_cny_rate", 7.2)
    settings.setdefault("request_timeout_seconds", 25)
    settings.setdefault("retries", 2)
    settings.setdefault("retry_backoff_seconds", 1.5)
    settings.setdefault("site_delay_seconds", 0.8)
    settings.setdefault("trust_env", False)
    settings.setdefault("proxy", None)
    settings.setdefault("user_agent", "pricecom/1.0 (public price comparison)")
    settings.setdefault("suspect_drop_ratio", 0.5)
    settings.setdefault("suspect_min_previous", 5)
    settings.setdefault("raw_keep_runs", 120)
    try:
        float(settings["usd_cny_rate"])
    except (TypeError, ValueError) as exc:
        raise ConfigError("settings.usd_cny_rate 必须是数字") from exc

    listing = root / "config" / "urls.txt"
    if settings.get("require_urls") and not listing.is_file():
        raise ConfigError("缺少 config/urls.txt，请恢复网址清单")
    if listing.exists():
        from .urls import resolve_sites
        sites = resolve_sites(listing, sites)
    return AppConfig(root=root, settings=settings, sites=sites, catalog=catalog)
