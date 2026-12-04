"""Loads config.yaml, expands ${ENV} variables and resolves paths."""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent
_ENV = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


def _expand(value: Any) -> Any:
    if isinstance(value, str):
        return _ENV.sub(lambda m: os.environ.get(m.group(1), m.group(0)), value)
    if isinstance(value, dict):
        return {k: _expand(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_expand(v) for v in value]
    return value


class Config(dict):
    """dict with attribute-style section access: cfg.stt["model"]."""

    def __getattr__(self, name: str) -> Any:
        try:
            return self[name]
        except KeyError as e:
            raise AttributeError(name) from e

    @property
    def data_dir(self) -> Path:
        d = Path(self["paths"]["data_dir"])
        if "${" in str(d):  # env var missing (e.g. not on Windows)
            d = Path.home() / ".room-voice-engine"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def data_path(self, rel: str | Path) -> Path:
        p = Path(rel)
        return p if p.is_absolute() else self.data_dir / p

    def repo_path(self, rel: str | Path) -> Path:
        p = Path(rel)
        return p if p.is_absolute() else ROOT / p


def load_config(path: str | Path | None = None) -> Config:
    path = Path(path) if path else ROOT / "config.yaml"
    with open(path, encoding="utf-8") as f:
        raw = yaml.safe_load(f) or {}
    return Config(_expand(raw))
