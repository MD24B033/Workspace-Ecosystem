"""Small geo helpers (equirectangular is accurate to <0.1% over a few km)."""
from __future__ import annotations

import math
from dataclasses import dataclass

R_EARTH = 6_371_000.0


@dataclass(frozen=True)
class Pos:
    lat: float
    lon: float
    alt: float = 0.0  # metres above home


def distance_m(a: Pos, b: Pos) -> float:
    x = math.radians(b.lon - a.lon) * math.cos(math.radians((a.lat + b.lat) / 2))
    y = math.radians(b.lat - a.lat)
    return math.hypot(x, y) * R_EARTH


def offset(p: Pos, east_m: float, north_m: float, alt: float | None = None) -> Pos:
    dlat = north_m / R_EARTH
    dlon = east_m / (R_EARTH * math.cos(math.radians(p.lat)))
    return Pos(p.lat + math.degrees(dlat), p.lon + math.degrees(dlon), p.alt if alt is None else alt)


def to_local(home: Pos, p: Pos) -> tuple[float, float]:
    east = math.radians(p.lon - home.lon) * math.cos(math.radians(home.lat)) * R_EARTH
    north = math.radians(p.lat - home.lat) * R_EARTH
    return east, north
