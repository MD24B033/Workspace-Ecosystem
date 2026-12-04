"""PC audio control without extra packages: Windows media keys (volume, mute,
play/pause, next/previous) work with Spotify, YouTube in the browser, VLC, etc."""
from __future__ import annotations

import sys

KEYS = {
    "volume_up": 0xAF, "volume_down": 0xAE, "mute": 0xAD,
    "play_pause": 0xB3, "next": 0xB0, "previous": 0xB1, "stop": 0xB2,
}


def press(key: str, times: int = 1) -> bool:
    if key not in KEYS:
        raise ValueError(f"unknown media key {key!r}; choose from {sorted(KEYS)}")
    if sys.platform != "win32":
        return False
    import ctypes
    vk = KEYS[key]
    user32 = ctypes.windll.user32
    for _ in range(max(1, min(int(times), 50))):
        user32.keybd_event(vk, 0, 0, 0)        # key down
        user32.keybd_event(vk, 0, 2, 0)        # key up (KEYEVENTF_KEYUP)
    return True
