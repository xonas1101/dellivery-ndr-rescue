"""Per-brand agent settings from `brands.yaml` (C-11, G2). Pure data, no database.

`for_brand(name)` returns the brand's `BrandConfig`: `default`, overridden by the keys the brand sets.
Unknown and missing names get `default`. The file is read once, at import; a malformed file raises
ValueError (the app does not start) instead of quietly falling back to a permissive default.
"""
from __future__ import annotations

from dataclasses import dataclass, field, fields, replace
from pathlib import Path

import yaml

FILE = Path(__file__).with_name("brands.yaml")


@dataclass(frozen=True)
class BrandConfig:
    prepaid_enabled: bool = True  # False: online payment is never offered; a request for it goes to ops


@dataclass(frozen=True)
class Brands:
    default: BrandConfig = BrandConfig()
    by_name: dict[str, BrandConfig] = field(default_factory=dict)

    def get(self, name: str | None) -> BrandConfig:
        return self.by_name.get(_key(name), self.default)


def _key(name: str | None) -> str:
    return " ".join((name or "").casefold().split())


def _mapping(value, where: str, allowed: set[str] | None = None) -> dict:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError(f"brands config: {where} must be a mapping")
    unknown = set(value) - allowed if allowed is not None else set()
    if unknown:
        raise ValueError(f"brands config: unknown key in {where}: {', '.join(sorted(map(str, unknown)))}")
    return value


def _settings(value, base: BrandConfig, where: str) -> BrandConfig:
    data = _mapping(value, where, {f.name for f in fields(BrandConfig)})
    for name, v in data.items():
        if not isinstance(v, bool):
            raise ValueError(f"brands config: {where}.{name} must be true or false")
    return replace(base, **data)


def load(path: Path | str = FILE) -> Brands:
    try:
        raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    except yaml.YAMLError as e:
        raise ValueError("brands config: not valid YAML") from e
    data = _mapping(raw, "the file", {"default", "brands"})
    default = _settings(data.get("default"), BrandConfig(), "default")
    by_name: dict[str, BrandConfig] = {}
    for name, value in _mapping(data.get("brands"), "brands").items():
        key = _key(str(name))
        if not key or key in by_name:
            raise ValueError(f"brands config: empty or repeated brand name {name!r}")
        by_name[key] = _settings(value, default, f"brands.{name}")
    return Brands(default, by_name)


CONFIG = load()


def for_brand(name: str | None) -> BrandConfig:
    return CONFIG.get(name)
