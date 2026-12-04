"""Device hub: lights, fans and sockets, on the relay board, in Home Assistant,
or simulated. Used by voice commands, the API and the dashboard alike."""
from __future__ import annotations

import os
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
import yaml


@dataclass
class Device:
    id: str
    name: str
    kind: str = "switch"            # light | fan | outlet | switch
    driver: str = "virtual"
    dimmable: bool = False
    board: str | None = None
    entity: str | None = None
    aliases: list[str] = field(default_factory=list)
    # last known state
    on: bool = False
    brightness: int = 100
    online: bool = True

    def as_dict(self) -> dict[str, Any]:
        return {"id": self.id, "name": self.name, "kind": self.kind, "driver": self.driver,
                "dimmable": self.dimmable, "on": self.on, "brightness": self.brightness,
                "online": self.online, "aliases": self.aliases}


class DeviceHub:
    def __init__(self, path: Path, ha_url: str | None = None, ha_token: str | None = None,
                 on_change=None):
        self.path = path
        self.on_change = on_change or (lambda device: None)
        self.ha_url, self.ha_token = ha_url, ha_token
        self._lock = threading.RLock()
        self.client = httpx.Client(timeout=4.0)
        self.devices: dict[str, Device] = {}
        self.scenes: dict[str, dict] = {}
        self.boards: dict[str, dict] = {}
        self.reload()

    def reload(self):
        data = yaml.safe_load(self.path.read_text(encoding="utf-8")) if self.path.exists() else {}
        data = data or {}
        with self._lock:
            old = self.devices
            self.devices = {}
            for did, d in (data.get("devices") or {}).items():
                dev = Device(id=did, name=d.get("name", did), kind=d.get("kind", "switch"),
                             driver=d.get("driver", "virtual"), dimmable=bool(d.get("dimmable")),
                             board=d.get("board"), entity=d.get("entity"),
                             aliases=[str(a) for a in d.get("aliases", [])])
                if did in old:  # keep known state across reloads
                    dev.on, dev.brightness = old[did].on, old[did].brightness
                self.devices[did] = dev
            self.scenes = data.get("scenes") or {}
            self.boards = data.get("boards") or {}

    # ------------------------------------------------------------ lookup
    def find(self, spoken: str) -> Device | None:
        q = _norm(spoken)
        if not q:
            return None
        with self._lock:
            best, best_len = None, 0
            for d in self.devices.values():
                for n in [d.id.replace("_", " "), d.name, *d.aliases]:
                    n = _norm(n)
                    if n and (q == n or re.search(rf"\b{re.escape(n)}\b", q)) and len(n) > best_len:
                        best, best_len = d, len(n)
            return best

    def find_scene(self, spoken: str) -> str | None:
        q = _norm(spoken)
        for sid, s in self.scenes.items():
            if q in (_norm(sid.replace("_", " ")), _norm(s.get("name", ""))):
                return sid
        return None

    # ------------------------------------------------------------ control
    def set(self, device_id: str, on: bool | None = None, brightness: int | None = None,
            toggle: bool = False) -> Device:
        dev = self.devices[device_id]
        if toggle:
            on = not dev.on
        if brightness is not None:
            brightness = max(0, min(100, int(brightness)))
            on = brightness > 0 if on is None else on
        try:
            if dev.driver == "esphome":
                self._esphome_set(dev, bool(on), brightness)
            elif dev.driver == "home_assistant":
                self._ha_set(dev, on, brightness)
            dev.online = True
        except Exception as e:
            dev.online = False
            raise RuntimeError(f"{dev.name}: {e}") from e
        with self._lock:
            if on is not None:
                dev.on = bool(on)
            if brightness is not None and brightness > 0:
                dev.brightness = brightness
        self.on_change(dev)
        return dev

    def set_temperature(self, device_id: str, celsius: float) -> Device:
        """AC target temperature (Home Assistant climate entity, or simulated)."""
        dev = self.devices[device_id]
        celsius = max(16.0, min(30.0, float(celsius)))
        if dev.driver == "home_assistant":
            r = self.client.post(f"{self.ha_url.rstrip('/')}/api/services/climate/set_temperature",
                                 json={"entity_id": dev.entity, "temperature": celsius, "hvac_mode": "cool"},
                                 headers=self._ha_headers())
            r.raise_for_status()
        elif dev.driver == "esphome":
            raise RuntimeError("AC temperature needs the home_assistant driver (IR blaster / AC Wi-Fi)")
        with self._lock:
            dev.on, dev.brightness = True, int(celsius)  # brightness field doubles as the set temperature
        self.on_change(dev)
        return dev

    def apply_scene(self, scene_id: str) -> list[str]:
        errors = []
        for did, val in (self.scenes[scene_id].get("set") or {}).items():
            if did not in self.devices:
                continue
            try:
                if isinstance(val, bool):
                    self.set(did, on=val)
                elif isinstance(val, (int, float)):
                    self.set(did, on=val > 0, brightness=int(val) if val > 0 else None)
                else:
                    self.set(did, on=str(val).lower() in ("on", "true", "yes"))
            except Exception as e:
                errors.append(str(e))
        return errors

    def refresh(self):
        """Poll real devices for their current state (dashboard 'refresh')."""
        for dev in list(self.devices.values()):
            try:
                if dev.driver == "esphome":
                    dev.on = self._esphome_get(dev)
                    dev.online = True
                elif dev.driver == "home_assistant":
                    dev.on, b = self._ha_get(dev)
                    if b is not None:
                        dev.brightness = b
                    dev.online = True
            except Exception:
                dev.online = False

    def list(self) -> list[dict]:
        with self._lock:
            return [d.as_dict() for d in self.devices.values()]

    # ------------------------------------------------------------ drivers
    def _board(self, dev: Device) -> tuple[str, tuple[str, str] | None]:
        b = self.boards.get(dev.board or "", {})
        host = b.get("host") or dev.board
        pw = os.environ.get(b.get("password_env", ""), "")
        auth = (b.get("username", "admin"), pw) if pw else None
        return f"http://{host}", auth

    @staticmethod
    def _esphome_domain(dev: Device) -> str:
        # dimmable lights are ESPHome `light` entities (e.g. headboard-strip.yaml); the rest are relays (`switch`)
        return "light" if dev.kind == "light" and dev.dimmable else "switch"

    def _esphome_set(self, dev: Device, on: bool, brightness: int | None = None):
        base, auth = self._board(dev)
        domain = self._esphome_domain(dev)
        params = {}
        if on and domain == "light" and brightness is not None:
            params["brightness"] = round(brightness * 2.55)  # ESPHome REST uses 0-255
        r = self.client.post(f"{base}/{domain}/{dev.entity or dev.id}/{'turn_on' if on else 'turn_off'}",
                             params=params, auth=auth)
        r.raise_for_status()

    def _esphome_get(self, dev: Device) -> bool:
        base, auth = self._board(dev)
        r = self.client.get(f"{base}/{self._esphome_domain(dev)}/{dev.entity or dev.id}", auth=auth)
        r.raise_for_status()
        data = r.json()
        if "brightness" in data and data.get("state", "").upper() == "ON":
            dev.brightness = max(1, round(float(data["brightness"]) / 2.55))
        return str(data.get("state", "")).upper() == "ON"

    def _ha_headers(self):
        if not (self.ha_url and self.ha_token):
            raise RuntimeError("Home Assistant not configured")
        return {"Authorization": f"Bearer {self.ha_token}"}

    def _ha_set(self, dev: Device, on: bool | None, brightness: int | None):
        entity = dev.entity or dev.id
        domain = entity.split(".")[0]
        service = "turn_on" if on else "turn_off"
        data: dict[str, Any] = {"entity_id": entity}
        if on and brightness is not None and domain == "light":
            data["brightness_pct"] = brightness
        r = self.client.post(f"{self.ha_url.rstrip('/')}/api/services/{domain}/{service}",
                             json=data, headers=self._ha_headers())
        r.raise_for_status()

    def _ha_get(self, dev: Device) -> tuple[bool, int | None]:
        r = self.client.get(f"{self.ha_url.rstrip('/')}/api/states/{dev.entity}", headers=self._ha_headers())
        r.raise_for_status()
        s = r.json()
        b = s.get("attributes", {}).get("brightness")
        return s.get("state") == "on", round(b / 2.55) if b else None


def _norm(s: str) -> str:
    s = s.lower().strip()
    s = re.sub(r"\b(the|my|a|all|please|ko|wala|wali)\b", " ", s)
    return re.sub(r"[^a-z0-9 ]+", " ", re.sub(r"\s+", " ", s)).strip()
