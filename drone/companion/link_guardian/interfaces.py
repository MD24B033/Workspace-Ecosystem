"""What the guardian needs from the drone and the modem. Real implementations
talk MAVLink / ModemManager; the simulator implements the same interface."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from .geo import Pos


@dataclass
class Signal:
    rsrp_dbm: float | None      # LTE reference signal power (-140 bad ... -80 great)
    sinr_db: float | None       # signal-to-noise (<0 bad ... >13 great)
    operator: str = ""

    def good(self, rsrp_min: float, sinr_min: float) -> bool:
        return (self.rsrp_dbm is not None and self.sinr_db is not None
                and self.rsrp_dbm >= rsrp_min and self.sinr_db >= sinr_min)


class Vehicle(Protocol):
    def position(self) -> Pos | None: ...
    def home(self) -> Pos | None: ...
    def in_air(self) -> bool: ...
    def battery_pct(self) -> float | None: ...
    def mode(self) -> str: ...
    def ground_heartbeat_age(self) -> float: ...   # seconds since last heartbeat from the ground station
    def goto(self, target: Pos) -> None: ...       # GUIDED position target
    def hold(self) -> None: ...                    # LOITER / brake in place
    def rtl(self) -> None: ...                     # return to dock + (precision) land
    def notify(self, text: str, severity: str = "info") -> None: ...  # STATUSTEXT to ground


class Modem(Protocol):
    def signal(self) -> Signal: ...
