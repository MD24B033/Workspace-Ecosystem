"""Real-hardware implementations: ArduPilot over MAVLink (pymavlink) and the LTE modem.

Install on the companion computer (Raspberry Pi OS):
  sudo apt install modemmanager mavlink-router     # mavlink-router: build from GitHub if not packaged
  pip install pymavlink pyyaml
"""
from __future__ import annotations

import json
import re
import subprocess
import threading
import time

from .geo import Pos
from .interfaces import Signal


class MavlinkVehicle:
    """Talks to ArduPilot Copter through mavlink-router. Listens to every message so it
    also sees the ground station's HEARTBEATs (that is how 'link alive' is measured)."""

    def __init__(self, connection: str, ground_sysid: int = 255):
        from pymavlink import mavutil
        self.mavutil = mavutil
        self.ground_sysid = ground_sysid
        self.conn = mavutil.mavlink_connection(connection, source_system=1, source_component=191)
        self.conn.wait_heartbeat(timeout=30)
        self._pos = self._home = None
        self._batt = None
        self._landed = True
        self._mode = "UNKNOWN"
        self._gcs_hb = 0.0
        threading.Thread(target=self._reader, daemon=True).start()
        # ask for position/battery/extended state at 2 Hz, and the home position
        for msg_id in (33, 1, 245):   # GLOBAL_POSITION_INT, SYS_STATUS, EXTENDED_SYS_STATE
            self._cmd(self.mavutil.mavlink.MAV_CMD_SET_MESSAGE_INTERVAL, msg_id, 500_000)
        self._cmd(self.mavutil.mavlink.MAV_CMD_REQUEST_MESSAGE, 242)  # HOME_POSITION

    def _cmd(self, command, p1=0, p2=0, p3=0, p4=0, p5=0, p6=0, p7=0):
        self.conn.mav.command_long_send(self.conn.target_system, self.conn.target_component,
                                        command, 0, p1, p2, p3, p4, p5, p6, p7)

    def _reader(self):
        while True:
            m = self.conn.recv_match(blocking=True, timeout=1)
            if m is None:
                continue
            t = m.get_type()
            src = m.get_srcSystem()
            if t == "HEARTBEAT" and src == self.ground_sysid:
                self._gcs_hb = time.monotonic()
            elif t == "HEARTBEAT" and src == self.conn.target_system:
                self._mode = self.conn.flightmode
            elif t == "GLOBAL_POSITION_INT":
                self._pos = Pos(m.lat / 1e7, m.lon / 1e7, m.relative_alt / 1000)
            elif t == "HOME_POSITION":
                self._home = Pos(m.latitude / 1e7, m.longitude / 1e7, 0.0)
            elif t == "SYS_STATUS" and m.battery_remaining >= 0:
                self._batt = float(m.battery_remaining)
            elif t == "EXTENDED_SYS_STATE":
                self._landed = m.landed_state in (0, 1)  # UNDEFINED / ON_GROUND

    # ---- Vehicle interface
    def position(self): return self._pos
    def home(self): return self._home
    def in_air(self): return not self._landed
    def battery_pct(self): return self._batt
    def mode(self): return self._mode
    def ground_heartbeat_age(self): return time.monotonic() - self._gcs_hb if self._gcs_hb else 1e9

    def _set_mode(self, name: str):
        self.conn.set_mode(self.conn.mode_mapping()[name])

    def goto(self, target: Pos):
        self._set_mode("GUIDED")
        self.conn.mav.set_position_target_global_int_send(
            0, self.conn.target_system, self.conn.target_component,
            self.mavutil.mavlink.MAV_FRAME_GLOBAL_RELATIVE_ALT_INT,
            0b0000111111111000,  # use position only
            int(target.lat * 1e7), int(target.lon * 1e7), target.alt, 0, 0, 0, 0, 0, 0, 0, 0)

    def hold(self): self._set_mode("LOITER")
    def rtl(self): self._set_mode("RTL")

    def notify(self, text: str, severity: str = "info"):
        sev = {"critical": 2, "warning": 4}.get(severity, 6)
        self.conn.mav.statustext_send(sev, text[:50].encode())


class MmcliModem:
    """Signal quality via ModemManager (works with SIM7600, Quectel EG25/EC25 and most USB LTE modems)."""

    def __init__(self, modem: str = "any"):
        self.modem = modem
        subprocess.run(["mmcli", "-m", modem, "--signal-setup=2"], capture_output=True)

    def signal(self) -> Signal:
        try:
            out = subprocess.run(["mmcli", "-m", self.modem, "--signal-get", "-J"],
                                 capture_output=True, text=True, timeout=3).stdout
            lte = json.loads(out)["modem"]["signal"]["lte"]
            num = lambda v: None if v in (None, "--", "") else float(v)  # noqa: E731
            return Signal(num(lte.get("rsrp")), num(lte.get("snr")))
        except Exception:
            return Signal(None, None)


class SimcomAtModem:
    """SIM7600 via its AT port (e.g. /dev/ttyUSB2) using AT+CPSI? (no ModemManager needed)."""

    def __init__(self, port: str):
        import serial  # pip install pyserial
        self.s = serial.Serial(port, 115200, timeout=1)

    def signal(self) -> Signal:
        try:
            self.s.write(b"AT+CPSI?\r")
            line = self.s.read(256).decode(errors="ignore")
            # +CPSI: LTE,Online,404-45,0x...,...,EUTRAN-BAND3,1300,5,5,-94,-1012,-722,16
            m = re.search(r"\+CPSI: LTE,[^\r\n]*", line)
            if not m:
                return Signal(None, None)
            f = m.group(0).split(",")
            rsrp = float(f[11]) / 10   # tenths of dBm
            sinr = float(f[13]) if len(f) > 13 else None
            return Signal(rsrp, sinr, f[2])
        except Exception:
            return Signal(None, None)
