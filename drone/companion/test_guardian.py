"""Safety tests for the link guardian.   python test_guardian.py   (or: pytest)

Runs the named scenarios plus hundreds of randomized flights and checks invariants:
  * it never runs the battery flat,
  * it never seeks a point farther from home than where the link was lost (+margin),
  * it never ends a lost-link flight anywhere but the dock (or holding with the link back),
  * it never strays far beyond the geofence.
"""
from __future__ import annotations

import math
import random

from link_guardian.geo import distance_m
from link_guardian.interfaces import Signal
from link_guardian.sim import (HOME, default_cfg, run, scenario_dead_zone, scenario_fence,
                               scenario_low_battery, scenario_total_outage)


def states(r):
    return [s for _, s, _ in r.guardian.events]


def test_dead_zone_backtracks_and_recovers():
    r = scenario_dead_zone()
    assert "SEEKING" in states(r)
    assert r.guardian.state.value == "LINKED" and r.vehicle.mode_ == "LOITER"
    assert "Link regained" in r.guardian.events[-1][2]


def test_total_outage_comes_home():
    r = scenario_total_outage()
    assert r.vehicle.landed_home and "RETURNING" in states(r)


def test_low_battery_lands_with_reserve():
    r = scenario_low_battery()
    assert r.vehicle.landed_home
    assert r.vehicle.battery >= default_cfg()["battery"]["reserve_pct"] - 2


def test_fence_triggers_return():
    r = scenario_fence()
    assert r.vehicle.landed_home
    far = max(math.hypot(e, n) for _, e, n, _, _ in r.vehicle.track)
    assert far < default_cfg()["fence"]["radius_m"] + 30


def test_seek_never_moves_away_from_home():
    for sc in (scenario_dead_zone, scenario_total_outage):
        r = sc()
        margin = default_cfg()["seek"]["never_farther_than_now_m"]
        for here, target in r.max_seek_dist_from_home_vs_start:
            assert target <= here + margin, (here, target)


def random_coverage(rng):
    holes = [(rng.uniform(-900, 900), rng.uniform(-900, 900), rng.uniform(80, 350)) for _ in range(rng.randint(0, 4))]
    outage = rng.choice([None, rng.uniform(60, 400)])
    def cov(e, n, a, t):
        if outage and t >= outage and t < outage + rng.choice([20, 60, 10_000]):
            return Signal(-125, -8)
        for he, hn, hr in holes:
            if math.hypot(e - he, n - hn) < hr:
                return Signal(-124, -6)
        r = -78 - math.hypot(e, n) * 0.025
        return Signal(r, 12 if r > -100 else 1)
    return cov


def test_randomized_flights(n=300, seed=7):
    rng = random.Random(seed)
    cfg = default_cfg()
    crashes = fence_breaches = bad_seeks = 0
    for i in range(n):
        cov = random_coverage(rng)
        wps = [(rng.uniform(-700, 700), rng.uniform(-700, 700), rng.uniform(25, 110)) for _ in range(rng.randint(1, 4))]
        times = sorted(rng.sample(range(10, 500), len(wps)))
        def script(v, t, wps=wps, times=times):
            if t == 1:
                v.takeoff(35)
            for (e, nn, a), tt in zip(wps, times):
                if t == tt:
                    v.operator_goto(e, nn, a)
        r = run(f"random {i}", cov, script, default_cfg(), battery=rng.uniform(45, 100), seconds=2500)
        v = r.vehicle
        if v.battery <= 0:
            crashes += 1
        if max((math.hypot(e, nn) for _, e, nn, _, _ in v.track), default=0) > cfg["fence"]["radius_m"] + 40:
            fence_breaches += 1
        bad_seeks += sum(1 for here, tgt in r.max_seek_dist_from_home_vs_start
                         if tgt > here + cfg["seek"]["never_farther_than_now_m"])
    print(f"  {n} random flights: crashes={crashes} fence_breaches={fence_breaches} bad_seeks={bad_seeks}")
    assert crashes == 0 and fence_breaches == 0 and bad_seeks == 0


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print(f"PASS {name}")
