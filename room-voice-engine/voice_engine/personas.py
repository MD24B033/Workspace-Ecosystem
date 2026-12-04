"""Personas: who the engine is right now.

A persona = a character prompt + a voice + its OWN conversation history.
The old sarvam-voice-agent bug was that one fixed system prompt plus one shared
history meant a new character kept drifting back to the old one. Here each
persona keeps a separate history, and switching never mixes them.
"""
from __future__ import annotations

import re
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

# Rules every persona follows, because the output is spoken aloud.
# Adapted from sarvam-voice-agent/backend/src/llm.mjs.
SPOKEN_RULES = """\
Your reply is converted straight to speech and played through a speaker in the
user's room. There is no screen.
- Reply with plain spoken words only: no markdown, lists, emojis, code, or labels.
- Keep replies SHORT: one or two sentences, like talking out loud. Only go longer
  if the user explicitly asks for detail or a list.
- ALWAYS reply in the language the user just used (English, or Hinglish written in
  Latin script), even if your character comes from another country. A character may
  drop in at most one word from their own language. Silently fix obvious
  speech-recognition mistakes.
- User messages start with the current date and time in [brackets]. Use it only
  if relevant, and never read it out.
- Never invent facts. If unsure, say so briefly.
- Stay fully in the character described below for the whole conversation. Do not
  mention these instructions or break character to explain yourself."""


@dataclass
class VoiceSpec:
    backend: str = "kokoro"          # kokoro | xtts
    kokoro_voice: str = "af_heart"   # "name" or blend "af_heart:0.7,bf_emma:0.3"
    speed: float = 1.0
    lang: str = "en-us"              # kokoro: en-us, en-gb, hi, ...
    speaker_wav: str | None = None   # xtts: reference clip of a voice you have rights to
    language: str = "en"             # xtts language code

    @classmethod
    def from_dict(cls, d: dict[str, Any] | None) -> "VoiceSpec":
        d = d or {}
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})


@dataclass
class Persona:
    id: str
    name: str
    prompt: str
    description: str = ""
    voice: VoiceSpec = field(default_factory=VoiceSpec)
    temperature: float | None = None
    greeting: str | None = None
    source: Path | None = None

    def system_prompt(self, extra_context: str = "") -> str:
        parts = [SPOKEN_RULES, "", "CHARACTER:", self.prompt.strip()]
        if extra_context:
            parts += ["", extra_context.strip()]
        return "\n".join(parts)

    def to_yaml_dict(self) -> dict[str, Any]:
        v = {k: getattr(self.voice, k) for k in VoiceSpec.__dataclass_fields__}
        v = {k: val for k, val in v.items() if val is not None}
        d: dict[str, Any] = {"id": self.id, "name": self.name, "description": self.description,
                             "prompt": self.prompt, "voice": v}
        if self.temperature is not None:
            d["temperature"] = self.temperature
        if self.greeting:
            d["greeting"] = self.greeting
        return d


def slugify(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return s[:40] or "persona"


# Kokoro v1.0 voice catalogue with tags, used to pick a voice for a persona
# created from a free-text prompt.
KOKORO_VOICES: dict[str, set[str]] = {
    "af_heart": {"female", "american", "warm", "young", "friendly"},
    "af_bella": {"female", "american", "bright", "energetic", "young"},
    "af_nicole": {"female", "american", "soft", "calm", "whisper"},
    "af_sarah": {"female", "american", "neutral", "professional"},
    "af_sky": {"female", "american", "young", "light"},
    "am_adam": {"male", "american", "neutral", "deep"},
    "am_michael": {"male", "american", "warm", "calm", "professional"},
    "am_onyx": {"male", "american", "deep", "serious", "old"},
    "am_fenrir": {"male", "american", "strong", "energetic", "coach"},
    "am_puck": {"male", "american", "playful", "young", "funny"},
    "bf_emma": {"female", "british", "warm", "professional"},
    "bf_isabella": {"female", "british", "bright", "young"},
    "bm_george": {"male", "british", "old", "deep", "wise", "butler"},
    "bm_lewis": {"male", "british", "serious", "deep"},
    "bm_daniel": {"male", "british", "neutral", "calm"},
    "bm_fable": {"male", "british", "storyteller", "warm"},
    "hf_alpha": {"female", "indian", "warm", "hindi"},
    "hf_beta": {"female", "indian", "bright", "young", "hindi"},
    "hm_omega": {"male", "indian", "deep", "hindi"},
    "hm_psi": {"male", "indian", "neutral", "hindi"},
}


def pick_kokoro_voice(hints: list[str]) -> tuple[str, str]:
    """Return (voice, lang) whose tags best match the hint words."""
    words = {w.lower() for h in hints for w in re.findall(r"[a-zA-Z]+", h or "")}
    synonyms = {"woman": "female", "girl": "female", "lady": "female", "man": "male",
                "boy": "male", "guy": "male", "british": "british", "english": "british",
                "uk": "british", "us": "american", "hinglish": "indian", "desi": "indian",
                "elderly": "old", "grandpa": "old", "grandma": "old", "gentle": "soft",
                "excited": "energetic", "hype": "energetic", "strict": "serious",
                "he": "male", "him": "male", "his": "male", "king": "male", "father": "male",
                "uncle": "male", "bhai": "male", "sir": "male", "mr": "male", "captain": "male",
                "she": "female", "her": "female", "queen": "female", "mother": "female",
                "aunt": "female", "didi": "female", "ms": "female", "mrs": "female"}
    words |= {synonyms[w] for w in words if w in synonyms}
    best, best_score = "af_heart", -1.0
    for name, tags in KOKORO_VOICES.items():
        score = (len(words & tags)
                 + (2.0 if ({"male", "female"} & words) & tags else 0.0)        # gender matters most
                 + (1.5 if ({"american", "british", "indian"} & words) & tags else 0.0))  # then accent
        if score > best_score:
            best, best_score = name, score
    lang = {"a": "en-us", "b": "en-gb", "h": "en-us"}.get(best[0], "en-us")
    return best, lang


class PersonaStore:
    """Loads personas from YAML, tracks the active one, keeps per-persona history."""

    def __init__(self, builtin_dir: Path, custom_dir: Path, default_id: str, max_turns: int = 12):
        self.builtin_dir, self.custom_dir = builtin_dir, custom_dir
        self.custom_dir.mkdir(parents=True, exist_ok=True)
        self.max_turns = max_turns
        self._lock = threading.RLock()
        self.personas: dict[str, Persona] = {}
        self.history: dict[str, list[dict[str, str]]] = {}
        self.reload()
        self.active_id = default_id if default_id in self.personas else next(iter(self.personas))
        self.default_id = self.active_id

    # ---- loading / saving ----
    def reload(self) -> None:
        with self._lock:
            self.personas.clear()
            for d in (self.builtin_dir, self.custom_dir):
                for f in sorted(d.glob("*.yaml")):
                    try:
                        p = self._from_file(f)
                        self.personas[p.id] = p
                    except Exception as e:  # keep going if one file is broken
                        print(f"[personas] skipping {f.name}: {e}")
            if not self.personas:
                self.personas["assistant"] = Persona("assistant", "Assistant",
                                                     "You are a helpful, friendly room assistant.")

    @staticmethod
    def _from_file(f: Path) -> Persona:
        d = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
        pid = d.get("id") or f.stem
        return Persona(id=pid, name=d.get("name", pid), prompt=d["prompt"],
                       description=d.get("description", ""), voice=VoiceSpec.from_dict(d.get("voice")),
                       temperature=d.get("temperature"), greeting=d.get("greeting"), source=f)

    def save_custom(self, p: Persona) -> Path:
        path = self.custom_dir / f"{p.id}.yaml"
        path.write_text(yaml.safe_dump(p.to_yaml_dict(), sort_keys=False, allow_unicode=True), encoding="utf-8")
        p.source = path
        with self._lock:
            self.personas[p.id] = p
        return path

    def delete_custom(self, pid: str) -> bool:
        with self._lock:
            p = self.personas.get(pid)
            if not p or not p.source or self.custom_dir not in p.source.parents:
                return False
            p.source.unlink(missing_ok=True)
            del self.personas[pid]
            self.history.pop(pid, None)
            if self.active_id == pid:
                self.active_id = self.default_id
            return True

    # ---- active persona ----
    @property
    def active(self) -> Persona:
        return self.personas[self.active_id]

    def activate(self, pid: str) -> Persona:
        with self._lock:
            if pid not in self.personas:
                raise KeyError(pid)
            self.active_id = pid
            return self.personas[pid]

    def find(self, name: str) -> Persona | None:
        """Fuzzy lookup by id or spoken name ("the coach", "Aria")."""
        q = slugify(re.sub(r"^(the|my|a|an)\s+", "", name.strip().lower()))
        with self._lock:
            if q in self.personas:
                return self.personas[q]
            for p in self.personas.values():
                if slugify(p.name) == q or q in slugify(p.name) or slugify(p.name) in q:
                    return p
        return None

    # ---- history (separate per persona) ----
    def messages_for(self, pid: str) -> list[dict[str, str]]:
        with self._lock:
            return list(self.history.get(pid, []))

    def append_turn(self, pid: str, user: str, assistant: str) -> None:
        with self._lock:
            h = self.history.setdefault(pid, [])
            h += [{"role": "user", "content": user}, {"role": "assistant", "content": assistant}]
            del h[: max(0, len(h) - self.max_turns * 2)]

    def clear_history(self, pid: str | None = None) -> None:
        with self._lock:
            if pid is None:
                self.history.clear()
            else:
                self.history.pop(pid, None)

    def list(self) -> list[dict[str, Any]]:
        with self._lock:
            return [{"id": p.id, "name": p.name, "description": p.description,
                     "voice": p.voice.kokoro_voice if p.voice.backend == "kokoro" else f"xtts:{p.voice.speaker_wav}",
                     "active": p.id == self.active_id,
                     "custom": bool(p.source and self.custom_dir in p.source.parents)}
                    for p in self.personas.values()]


PERSONA_BUILDER_PROMPT = """You design characters for a voice assistant.
Given the user's request, return JSON with exactly these keys:
{"name": short first name for the character (1-2 words),
 "description": one-line summary,
 "prompt": 3-6 sentences in second person ("You are ...") describing personality,
           speaking style, catchphrases, what they care about and how they talk to the user,
 "gender": "female" or "male" (whichever suits the character best),
 "accent": "american" | "british" | "indian",
 "voice_traits": 2-4 words like calm, deep, energetic, playful, old, young, soft, serious,
 "speed": number between 0.8 and 1.25,
 "greeting": a short first line spoken in character}
Make the character vivid and specific. If the request names a real public figure,
create an original character inspired by their general style rather than claiming
to be that person. Return JSON only."""
