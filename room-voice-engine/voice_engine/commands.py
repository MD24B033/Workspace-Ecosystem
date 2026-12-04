"""Built-in voice commands that control the engine itself (not the LLM)."""
from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass
class Command:
    kind: str           # become | switch | default | forget | stop | list | who
    arg: str = ""


_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("stop", re.compile(r"^(stop|cancel|never ?mind|shut up|be quiet|chup|bas)$")),
    ("default", re.compile(r"^(go back to normal|be yourself( again)?|reset (the )?persona|back to default|normal mode)$")),
    ("forget", re.compile(r"^(forget (this|our|the) (conversation|chat)|clear (the |your )?(history|memory)|start over|new conversation)$")),
    ("list", re.compile(r"^(who (all )?can you be|list (the )?personas|what personas do you have|show personas)$")),
    ("time", re.compile(r"^(what'?s the time|what is the time|what time is it|tell me the time|"
                        r"(what'?s|what is) the time (now|right now)|time (kya|kitna) (hua|hai)( hai)?|"
                        r"kitne baje( hai)?|kya time hua( hai)?)( now| right now)?$")),
    ("date", re.compile(r"^(what'?s the date|what is the date|what day is it|what'?s today'?s date|"
                        r"aaj kya date hai|aaj kaun sa din hai)( today)?$")),
    ("who", re.compile(r"^(who are you( right now)?|which persona is this|who am i talking to)$")),
    ("switch", re.compile(r"^(?:switch|change|go) (?:to|over to)\s+(.+)$|^(?:talk to|let me talk to|bring back|call)\s+(.+)$")),
    ("become", re.compile(
        r"^(?:can you |could you |please |now |from now on,? )*"
        r"(?:become|act (?:like|as)|pretend (?:to be|you(?: are|'re))|turn into|you are now|you're now"
        r"|roleplay as|role-play as|play the role of|be (?=a |an |my |like ))\s*(.+)$")),
]


def _clean(text: str) -> str:
    t = text.lower().strip()
    t = re.sub(r"^(hey |ok |okay )?(jarvis|aria|assistant)[,\s]+", "", t)
    t = re.sub(r"^(please|can you|could you)\s+", "", t)
    return re.sub(r"[.!?,]+$", "", t).strip()


_ON = r"(on|chalu|start|shuru)"
_OFF = r"(off|band|bandh|stop)"
_DEVICE_PATTERNS = [
    # "turn on the fan", "switch off desk power"
    (re.compile(rf"^(?:turn|switch|put)\s+{_ON}\s+(?:the\s+)?(.+)$"), "on", 2),
    (re.compile(rf"^(?:turn|switch|put)\s+{_OFF}\s+(?:the\s+)?(.+)$"), "off", 2),
    # "turn the fan on", "switch the light off"
    (re.compile(rf"^(?:turn|switch|put)\s+(?:the\s+)?(.+?)\s+{_ON}$"), "on", 1),
    (re.compile(rf"^(?:turn|switch|put)\s+(?:the\s+)?(.+?)\s+{_OFF}$"), "off", 1),
    # Hinglish: "fan band kar do", "light chalu karo", "batti on kar de"
    (re.compile(rf"^(.+?)\s+{_ON}\s*(?:kar\s*(?:do|de|dena)|karo)?$"), "on", 1),
    (re.compile(rf"^(.+?)\s+{_OFF}\s*(?:kar\s*(?:do|de|dena)|karo)?$"), "off", 1),
    (re.compile(r"^toggle\s+(?:the\s+)?(.+)$"), "toggle", 1),
    (re.compile(r"^(?:open|khol(?:o| do| de)?)\s+(?:the\s+)?(.+)$"), "on", 1),
    (re.compile(r"^(?:close|shut)\s+(?:the\s+)?(.+)$"), "off", 1),
    (re.compile(r"^(.+?)\s+(?:khol|kholo)\s*(?:do|de|dena)?$"), "on", 1),
]
_DIM = re.compile(r"^(?:set|dim|turn|make)\s+(?:the\s+)?(.+?)\s+(?:to|at)\s+(\d{1,3})\s*(?:%|percent|degrees?|°\s*c?|celsius)?$")


def parse_device(text: str) -> tuple[str, str, int | None] | None:
    """Returns (action, spoken device/scene name, brightness) or None.
    action: on | off | toggle | dim | scene | all_off"""
    t = _clean(text)
    if re.match(r"^(all off|turn (off )?everything( off)?|switch (off )?everything( off)?|everything off|"
                r"sab (kuch )?band kar (do|de)|sab band)$", t):
        return ("all_off", "", None)
    m = re.match(r"^(?:start |activate )?(work|focus|relax|night|movie|chill)\s+(?:mode|scene)$", t)
    if m:
        return ("scene", m.group(1), None)
    m = _DIM.match(t)
    if m:
        return ("dim", m.group(1), int(m.group(2)))
    for pat, action, g in _DEVICE_PATTERNS:
        m = pat.match(t)
        if m:
            return (action, m.group(g), None)
    return None


_MEDIA = [
    (re.compile(r"^(volume up|louder|turn (it|the volume) up|awaaz (badhao|tez karo|badha do))$"), "volume_up", 5),
    (re.compile(r"^(volume down|quieter|softer|turn (it|the volume) down|awaaz (kam|dheere) (karo|kar do))$"), "volume_down", 5),
    (re.compile(r"^(mute|unmute|mute (the )?(sound|audio|volume))$"), "mute", 1),
    (re.compile(r"^(pause|play|resume|pause (the )?(music|song|video)|play (the )?(music|song)|resume (the )?music|gaana (roko|chalao))$"), "play_pause", 1),
    (re.compile(r"^(next|skip|next (song|track)|skip (this )?(song|track)|agla gaana)$"), "next", 1),
    (re.compile(r"^(previous|go back|previous (song|track)|pichla gaana)$"), "previous", 1),
]


def parse_media(text: str) -> tuple[str, int] | None:
    t = _clean(text)
    for pat, key, times in _MEDIA:
        if pat.match(t):
            return key, times
    return None


def parse(text: str) -> Command | None:
    t = text.lower().strip()
    t = re.sub(r"^(hey |ok |okay )?(jarvis|aria|assistant)[,\s]+", "", t)
    t = re.sub(r"[.!?,]+$", "", t).strip()
    for kind, pat in _PATTERNS:
        m = pat.match(t)
        if m:
            arg = next((g for g in m.groups() if g), "") if m.groups() else ""
            return Command(kind, arg.strip())
    return None
