"""Tiny flight + cellular-coverage simulator for testing the guardian on a laptop.
(Next step after this: ArduPilot SITL, which uses the same MavlinkVehicle code.)

  python -m link_guardian.sim            # run all scenarios and print timelines
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import yaml

from .geo import Pos, distance_m, offset, to_local
from .guardian import Guardian
from .interfaces import Signal

HOME = Pos(28.6139, 77.2090, 0.0)  # any point works; it's only a reference


def default_cfg() -> dict:
    return yaml.safe_load((Path(__file__).resolve().parent.parent / "guardian.yaml").read_text(encoding="utf-8"))


# ---------------------------------------------------------------- coverage maps
def coverage_valley(east: float, north: float, alt: float, t: float) -> Signal:
    """Good near home, a dead zone (building/valley shadow) 700-1100 m east, good again beyond."""
    d = math.hypot(east, north)
    rsrp = -80 - d * 0.02 + min(alt, 60) * 0.05
    if 700 <= east <= 1100 and abs(north) < 300:
        rsrp = -125
    return Signal(rsrp, 12 if rsrp > -100 else (2 if rsrp > -115 else -5))


def coverage_outage_after(t0: float) -> Callable:
    """Everything fine until t0, then the whole network drops (tower outage / SIM issue)."""
    def f(east, north, alt, t):
        return Signal(-125, -8) if t >= t0 else Signal(-85, 15)
    return f


LINK_MIN_RSRP = -115  # below this the operator's commands/heartbeats don't get through


# ---------------------------------------------------------------- simulated drone
@dataclass
class SimVehicle:
    coverage: Callable
    clock: Callable[[], float]
    pos: Pos = HOME
    battery: float = 100.0
    drain_pct_per_min: float = 3.5
    speed: float = 8.0
    mode_: str = "LOITER"
    target: Pos | None = None
    airborne: bool = False
    landed_home: bool = False
    last_hb: float = 0.0
    messages: list = field(default_factory=list)
    track: list = field(default_factory=list)

    # ---- Vehicle interface (what the guardian sees)
    def position(self): return self.pos if self.airborne else None
    def home(self): return HOME
    def in_air(self): return self.airborne
    def battery_pct(self): return self.battery
    def mode(self): return self.mode_
    def ground_heartbeat_age(self): return self.clock() - self.last_hb
    def goto(self, target): self.mode_, self.target = "GUIDED", target
    def hold(self): self.mode_, self.target = "LOITER", None
    def rtl(self): self.mode_, self.target = "RTL", None
    def notify(self, text, severity="info"): self.messages.append((round(self.clock()), severity, text))

    # ---- operator actions
    def takeoff(self, alt=30):
        self.airborne, self.pos, self.mode_, self.target = True, Pos(HOME.lat, HOME.lon, 0), "GUIDED", Pos(HOME.lat, HOME.lon, alt)

    def operator_goto(self, east, north, alt=40):
        """Only works if the link is up (the command has to reach the drone)."""
        if self.link_up():
            self.goto(offset(HOME, east, north, alt))
            return True
        return False

    # ---- physics
    def signal(self) -> Signal:
        e, n = to_local(HOME, self.pos)
        return self.coverage(e, n, self.pos.alt, self.clock())

    def link_up(self) -> bool:
        s = self.signal()
        return s.rsrp_dbm is not None and s.rsrp_dbm >= LINK_MIN_RSRP

    def step(self, dt=1.0):
        if self.link_up():
            self.last_hb = self.clock()
        if not self.airborne:
            return
        self.battery -= self.drain_pct_per_min / 60 * dt
        if self.battery <= 0:
            self.airborne, self.battery = False, 0
            self.messages.append((round(self.clock()), "critical", "CRASH: battery empty"))
            return
        if self.mode_ == "RTL":
            if self.pos.alt < 30 and distance_m(self.pos, HOME) > 5:
                self._move(Pos(self.pos.lat, self.pos.lon, 30), dt)
            elif distance_m(self.pos, HOME) > 1:
                self._move(Pos(HOME.lat, HOME.lon, max(self.pos.alt, 30)), dt)
            else:
                self.pos = Pos(HOME.lat, HOME.lon, max(0.0, self.pos.alt - 2.5 * dt))
                if self.pos.alt <= 0:
                    self.airborne, self.landed_home, self.mode_ = False, True, "LAND"
        elif self.mode_ == "GUIDED" and self.target:
            self._move(self.target, dt)
        self.track.append((round(self.clock()), *map(round, to_local(HOME, self.pos)), round(self.pos.alt), self.mode_))

    def _move(self, tgt: Pos, dt):
        d = distance_m(self.pos, tgt)
        step = min(self.speed * dt, d)
        if d > 0.01:
            e0, n0 = to_local(HOME, self.pos)
            e1, n1 = to_local(HOME, tgt)
            f = step / d
            alt = self.pos.alt + max(-3 * dt, min(3 * dt, tgt.alt - self.pos.alt))
            self.pos = offset(HOME, e0 + (e1 - e0) * f, n0 + (n1 - n0) * f, alt)
        else:
            self.pos = Pos(self.pos.lat, self.pos.lon, self.pos.alt + max(-3 * dt, min(3 * dt, tgt.alt - self.pos.alt)))


class SimModem:
    def __init__(self, v: SimVehicle): self.v = v
    def signal(self): return self.v.signal()


@dataclass
class Result:
    name: str
    guardian: Guardian
    vehicle: SimVehicle
    max_seek_dist_from_home_vs_start: list = field(default_factory=list)


def run(name: str, coverage, script: Callable[[SimVehicle, float], None], cfg: dict | None = None,
        battery=100.0, seconds=900, quiet=True) -> Result:
    cfg = cfg or default_cfg()
    t = [0.0]
    clock = lambda: t[0]  # noqa: E731
    v = SimVehicle(coverage, clock, battery=battery)
    g = Guardian(v, SimModem(v), cfg, clock=clock, log=(lambda *_: None) if quiet else print)
    res = Result(name, g, v)
    seek_start_dist = None
    for _ in range(seconds):
        script(v, t[0])
        v.step(1.0)
        before = g.state
        g.tick()
        if g.state.value == "SEEKING" and before.value != "SEEKING":
            seek_start_dist = distance_m(v.pos, HOME)
            res.max_seek_dist_from_home_vs_start.append((seek_start_dist, distance_m(g._target.pos, HOME)))
        t[0] += 1
        if t[0] > 20 and not v.airborne:
            break
    return res


def print_result(r: Result):
    print(f"\n=== {r.name} ===")
    for t, state, msg in r.guardian.events:
        print(f"  t={t:5.0f}s  {state:9}  {msg}")
    v = r.vehicle
    end = "landed at the dock" if v.landed_home else ("CRASHED" if v.battery <= 0 else f"in the air, {v.mode_}")
    print(f"  -> end: {end}, battery {v.battery:.0f}%, "
          f"{len(r.guardian.crumbs)} good-signal breadcrumbs recorded")


# ---------------------------------------------------------------- scenarios
def scenario_dead_zone(cfg=None):
    """Operator flies east into a coverage hole (permission for 1.5 km assumed)."""
    cfg = cfg or default_cfg()
    cfg["fence"]["radius_m"] = 1500

    def script(v, t):
        if t == 1: v.takeoff(40)
        if t == 10: v.operator_goto(1000, 0, 50)
    return run("Dead zone: flies into a coverage hole", coverage_valley, script, cfg)


def scenario_total_outage(cfg=None):
    """The network disappears completely mid-flight; seeking can't help, so it must come home."""
    def script(v, t):
        if t == 1: v.takeoff(40)
        if t == 10: v.operator_goto(350, 200, 50)
    return run("Total network outage at t=90s", coverage_outage_after(90), script, cfg)


def scenario_low_battery(cfg=None):
    """Operator keeps it hovering far away; the battery rule brings it home on time."""
    cfg = cfg or default_cfg()
    cfg["fence"]["radius_m"] = 1500

    def script(v, t):
        if t == 1: v.takeoff(40)
        if t == 10: v.operator_goto(-1200, 300, 60)
    return run("Low battery while far away", lambda e, n, a, t: Signal(-85, 15), script, cfg, battery=60, seconds=2000)


def scenario_fence(cfg=None):
    """Operator tries to fly past the 500 m geofence."""
    def script(v, t):
        if t == 1: v.takeoff(40)
        if t == 10: v.operator_goto(0, 900, 50)
    return run("Geofence: operator flies toward 900 m with a 500 m fence", lambda e, n, a, t: Signal(-85, 15), script)


ALL = [scenario_dead_zone, scenario_total_outage, scenario_low_battery, scenario_fence]

if __name__ == "__main__":
    for sc in ALL:
        print_result(sc())
