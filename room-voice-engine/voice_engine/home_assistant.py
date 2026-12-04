"""Bridge to a local Home Assistant: lets voice control the room's devices.

Uses HA's conversation API, so every intent HA understands ("turn off the
ceiling light", "set the AC to 25", "close the curtains", plus the custom
sentences in workspace/smart-room) works without extra code here.
"""
from __future__ import annotations

import os

import httpx


class HomeAssistant:
    def __init__(self, url: str, token_env: str, language: str = "en"):
        token = os.environ.get(token_env, "")
        if not token:
            raise RuntimeError(f"Home Assistant token missing: set the {token_env} environment variable")
        self.url, self.language = url.rstrip("/"), language
        self.client = httpx.Client(timeout=10.0, headers={"Authorization": f"Bearer {token}"})
        self.conversation_id: str | None = None

    def try_handle(self, text: str) -> str | None:
        """Returns HA's spoken reply if HA executed something, else None."""
        try:
            r = self.client.post(f"{self.url}/api/conversation/process",
                                 json={"text": text, "language": self.language,
                                       "conversation_id": self.conversation_id})
            r.raise_for_status()
            data = r.json()
        except Exception as e:
            print(f"[ha] unreachable: {e}")
            return None
        resp = data.get("response", {})
        if resp.get("response_type") != "action_done" and resp.get("response_type") != "query_answer":
            return None  # no matching intent: let the persona's LLM answer
        self.conversation_id = data.get("conversation_id")
        return resp.get("speech", {}).get("plain", {}).get("speech") or "Done."

    def state(self, entity_id: str) -> dict | None:
        try:
            r = self.client.get(f"{self.url}/api/states/{entity_id}")
            return r.json() if r.status_code == 200 else None
        except Exception:
            return None
