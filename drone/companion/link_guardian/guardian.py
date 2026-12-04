"""Link Guardian: what the drone does on its own when the cellular link weakens.

Deterministic state machine, ticked once per second. Rules in priority order:
  1. BATTERY: if the charge left can't safely get it home -> RTL now (always wins).
  2. FENCE:   never go, or seek, outside the geofence.
  3. LINK LOST: retrace its own path to the most recent spot where the signal was
     good (a "breadcrumb"), but never to a point farther from home than it is now.
     Hover there briefly. Link back -> hold position and wait for the operator.
     Still lost after the seek budget -> RTL to the dock.
  4. LINKED: the operator is in control; the guardian only records breadcrumbs
     and warns about weak signal.

ArduPilot's own failsafes (FS_GCS_TIMEOUT, FENCE_ACTION, battery FS) stay on as
a backstop in case this process or the companion computer dies.
"""
from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass
from enum import Enum

from .geo import Pos, distance_m
from .interfaces import Modem, Signal, Vehicle


class State(str, Enum):
    GROUND = "GROUND"
    LINKED = "LINKED"
    DEGRADED = "DEGRADED"        # linked, but signal is weak: operator warned
    SEEKING = "SEEKING"          # link lost: flying back to a good-signal breadcrumb
    WAITING = "WAITING"          # link lost: hovering at a breadcrumb, listening
    RETURNING = "RETURNING"      # RTL to the dock


@dataclass
class Crumb:
    pos: Pos
    t: float
    rsrp: float
    sinr: float


class Guardian:
    def __init__(self, vehicle: Vehicle, modem: Modem, cfg: dict, clock=time.monotonic, log=print):
        self.v, self.m, self.cfg, self.clock, self.log = vehicle, modem, cfg, clock, log
        self.state = State.GROUND
        self.crumbs: deque[Crumb] = deque(maxlen=cfg["breadcrumbs"]["max_points"])
        self._last_crumb_t = -1e9
        self._link_back_since: float | None = None
        self._seek_started = 0.0
        self._wait_started = 0.0
        self._target: Crumb | None = None
        self._tried: list[Crumb] = []
        self._return_reason = ""
        self.events: list[tuple[float, str, str]] = []   # (t, state, message) for logs/tests

    # ------------------------------------------------------------------ helpers
    def _say(self, msg: str, severity: str = "info"):
        t = self.clock()
        self.events.append((t, self.state.value, msg))
        self.log(f"[guardian {self.state.value}] {msg}")
        try:
            self.v.notify(msg, severity)
        except Exception:
            pass

    def _go(self, state: State, msg: str, severity: str = "info"):
        if state != self.state:
            self.state = state
            self._say(msg, severity)

    def _link_ok(self) -> bool:
        return self.v.ground_heartbeat_age() < self.cfg["link"]["lost_after_s"]

    def _link_recovered(self, now: float) -> bool:
        """Link must be continuously back for recover_after_s (avoids flapping)."""
        if self.v.ground_heartbeat_age() < 1.5:
            if self._link_back_since is None:
                self._link_back_since = now
            return now - self._link_back_since >= self.cfg["link"]["recover_after_s"]
        self._link_back_since = None
        return False

    def battery_needed_pct(self, pos: Pos, home: Pos) -> float:
        b = self.cfg["battery"]
        secs = distance_m(pos, home) / b["cruise_speed_ms"] + abs(pos.alt) / 2.5  # + descent at ~2.5 m/s
        return secs / 60 * b["drain_pct_per_min"] * 1.3 + b["land_pct"] + b["reserve_pct"]

    def _record_crumb(self, now: float, pos: Pos, sig: Signal):
        c = self.cfg
        if now - self._last_crumb_t < c["breadcrumbs"]["every_s"]:
            return
        if not sig.good(c["signal"]["good_rsrp_dbm"], c["signal"]["good_sinr_db"]):
            return
        if self.crumbs and distance_m(self.crumbs[-1].pos, pos) < c["breadcrumbs"]["min_spacing_m"]:
            return
        self.crumbs.append(Crumb(pos, now, sig.rsrp_dbm, sig.sinr_db))
        self._last_crumb_t = now

    def _pick_target(self, pos: Pos, home: Pos) -> Crumb | None:
        """Most recent good-signal breadcrumb that is (a) not farther from home than
        we are now, (b) inside the fence, (c) reachable with battery to spare for
        getting home afterwards, and (d) not already tried."""
        c = self.cfg
        here_to_home = distance_m(pos, home)
        battery = self.v.battery_pct()
        for crumb in reversed(self.crumbs):
            if crumb in self._tried:
                continue
            if distance_m(crumb.pos, home) > here_to_home + c["seek"]["never_farther_than_now_m"]:
                continue
            if distance_m(crumb.pos, home) > c["fence"]["radius_m"]:
                continue
            if battery is not None:
                trip = distance_m(pos, crumb.pos) / c["battery"]["cruise_speed_ms"] / 60 * c["battery"]["drain_pct_per_min"]
                wait = c["seek"]["wait_at_point_s"] / 60 * c["battery"]["drain_pct_per_min"]
                if battery - trip - wait < self.battery_needed_pct(crumb.pos, home):
                    continue
            return crumb
        return None

    def _return(self, reason: str, severity: str = "warning"):
        if self.state != State.RETURNING:
            self._return_reason = reason
            self.v.rtl()
            self._go(State.RETURNING, f"Returning to dock: {reason}", severity)

    # ------------------------------------------------------------------ main tick
    def tick(self):
        now = self.clock()
        pos, home = self.v.position(), self.v.home()
        if not self.v.in_air() or pos is None or home is None:
            if self.state != State.GROUND:
                self._go(State.GROUND, "On the ground")
                self._tried.clear()
            return
        if self.state == State.GROUND:
            self.crumbs.clear()
            self._go(State.LINKED, "Airborne, guardian active")

        sig = self.m.signal()
        linked = self._link_ok()
        if linked:
            self._record_crumb(now, pos, sig)

        c = self.cfg
        # 1. battery always wins
        batt = self.v.battery_pct()
        if batt is not None and self.state != State.RETURNING and batt < self.battery_needed_pct(pos, home):
            self._return(f"battery {batt:.0f}% is just enough to get home", "critical")
            return
        # 2. fence (ArduPilot's fence is the primary; this catches seek targets & logs)
        if distance_m(pos, home) > c["fence"]["radius_m"] or pos.alt > c["fence"]["max_alt_m"]:
            if self.state != State.RETURNING:
                self._return("outside geofence", "critical")
            return

        s = self.state
        if s in (State.LINKED, State.DEGRADED):
            if not linked:
                self._start_seek(now, pos, home)
                return
            weak = sig.rsrp_dbm is None or sig.rsrp_dbm < c["signal"]["poor_rsrp_dbm"]
            if weak and s == State.LINKED:
                self._go(State.DEGRADED, f"Weak signal ({sig.rsrp_dbm} dBm): consider turning back", "warning")
            elif not weak and s == State.DEGRADED:
                self._go(State.LINKED, "Signal OK again")

        elif s in (State.SEEKING, State.WAITING):
            if self._link_recovered(now):
                self.v.hold()
                self._go(State.LINKED, "Link regained: holding position, awaiting your command")
                return
            if now - self._seek_started > c["seek"]["max_seconds"]:
                self._return("link still lost after seeking")
                return
            if s == State.SEEKING and distance_m(pos, self._target.pos) < 8:
                self._wait_started = now
                self._go(State.WAITING, "At last good-signal point, listening for the link")
            elif s == State.WAITING and now - self._wait_started > c["seek"]["wait_at_point_s"]:
                self._tried.append(self._target)
                if len(self._tried) >= c["seek"]["max_points_to_try"]:
                    self._return("no link at the good-signal points")
                    return
                nxt = self._pick_target(pos, home)
                if not nxt:
                    self._return("no other safe good-signal point")
                    return
                self._fly_to(nxt)
                self._go(State.SEEKING, "Trying an earlier good-signal point")

        elif s == State.RETURNING:
            # Stay on RTL even if the link comes back; the operator can explicitly
            # take over by switching mode, which we respect.
            if linked and self.v.mode() not in ("RTL", "LAND", "SMART_RTL"):
                self._go(State.LINKED, "Operator took over from RTL")

    def _start_seek(self, now: float, pos: Pos, home: Pos):
        c = self.cfg["seek"]
        self._link_back_since = None
        self._tried.clear()
        self._seek_started = now
        if not c["enabled"]:
            self._return("link lost (seek disabled)")
            return
        target = self._pick_target(pos, home)
        if not target:
            self._return("link lost, no safe good-signal point known")
            return
        self._fly_to(target)
        self._go(State.SEEKING, f"Link lost: flying back {distance_m(pos, target.pos):.0f} m "
                                f"to last good signal ({target.rsrp:.0f} dBm)", "warning")

    def _fly_to(self, crumb: Crumb):
        self._target = crumb
        alt = max(crumb.pos.alt, self.cfg["seek"]["altitude_m"])
        alt = min(alt, self.cfg["fence"]["max_alt_m"] - 5)
        self.v.goto(Pos(crumb.pos.lat, crumb.pos.lon, alt))
