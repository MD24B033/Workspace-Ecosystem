"""Run on the drone's companion computer:   python -m link_guardian [guardian.yaml]
(install as a systemd service so it starts at boot; see the design report)."""
from __future__ import annotations

import sys
import time
from pathlib import Path

import yaml

from .guardian import Guardian
from .hardware import MavlinkVehicle, MmcliModem, SimcomAtModem


def main():
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent / "guardian.yaml"
    cfg = yaml.safe_load(path.read_text(encoding="utf-8"))
    mv = cfg["mavlink"]
    vehicle = MavlinkVehicle(mv["connection"], cfg["ground_sysid"])
    modem = SimcomAtModem(mv["modem"][3:]) if mv["modem"].startswith("at:") else MmcliModem()
    g = Guardian(vehicle, modem, cfg)
    print("[guardian] running")
    while True:
        try:
            g.tick()
        except Exception as e:  # never let a bug stop the loop; ArduPilot's failsafes remain the backstop
            print(f"[guardian] tick error: {e}")
        time.sleep(1.0)


if __name__ == "__main__":
    main()
