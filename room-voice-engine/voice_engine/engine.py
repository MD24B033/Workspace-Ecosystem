"""The always-on loop: wake word -> listen -> transcribe -> think -> speak."""
from __future__ import annotations

import threading
import time
from typing import Any, Callable

import numpy as np

from . import commands
from .config import ROOT, Config
from .llm import LocalLLM, clean_for_speech, sentences
from .personas import PERSONA_BUILDER_PROMPT, Persona, PersonaStore, VoiceSpec, pick_kokoro_voice, slugify


class EventBus:
    """Fan-out of engine events to listeners (the API's WebSocket, logs, plugins)."""

    def __init__(self):
        self._subs: list[Callable[[dict], None]] = []
        self._lock = threading.Lock()

    def subscribe(self, fn: Callable[[dict], None]) -> Callable[[], None]:
        with self._lock:
            self._subs.append(fn)
        return lambda: self._subs.remove(fn) if fn in self._subs else None

    def emit(self, type_: str, **data: Any):
        event = {"type": type_, "ts": time.time(), **data}
        print(f"[{type_}] " + " ".join(f"{k}={v!r}" for k, v in data.items() if k != "audio")[:300])
        with self._lock:
            subs = list(self._subs)
        for fn in subs:
            try:
                fn(event)
            except Exception:
                pass


class VoiceEngine:
    def __init__(self, cfg: Config, with_audio: bool = True):
        self.cfg = cfg
        self.events = EventBus()
        self.state = "starting"
        self._turn_lock = threading.Lock()
        self._cancel = threading.Event()

        p = cfg.personas
        self.personas = PersonaStore(cfg.repo_path(p["dir"]), cfg.repo_path(p["custom_dir"]),
                                     p["default"], cfg.llm.get("max_history_turns", 12))
        l = cfg.llm
        self.llm = LocalLLM(l["base_url"], l["model"], l.get("think", False),
                            l.get("temperature", 0.7), l.get("keep_alive", "30m"))

        self._tts = None  # loaded on first use, so text-only modes don't need voice models

        self.ha = None
        if cfg.home_assistant.get("enabled"):
            from .home_assistant import HomeAssistant
            h = cfg.home_assistant
            try:
                self.ha = HomeAssistant(h["url"], h["token_env"], h.get("language", "en"))
            except Exception as e:
                print(f"[ha] disabled: {e}")

        import os

        from .devices import DeviceHub
        h = cfg.home_assistant
        self.devices = DeviceHub(cfg.repo_path("devices.yaml"),
                                 ha_url=h.get("url") if h.get("enabled") else None,
                                 ha_token=os.environ.get(h.get("token_env", "HA_TOKEN"), ""),
                                 on_change=lambda d: self.events.emit("device", **d.as_dict()))
        self.listening_enabled = True  # dashboard / API can pause the microphone

        self.with_audio = with_audio
        self.speaker = self.mic = self.stt = self.wake = self.recorder = None
        if with_audio:
            from .audio import Microphone, Speaker
            from .listen import UtteranceRecorder, WakeWord
            from .stt import SpeechToText
            a, s, w, li = cfg.audio, cfg.stt, cfg.wake, cfg.listen
            self.speaker = Speaker(a.get("output_device"), on_state=self._on_speaking)
            self.mic = Microphone(a.get("input_device"), a.get("sample_rate", 16000), a.get("input_gain", 1.0))
            self.stt = SpeechToText(
                s["model"], s.get("language"), s.get("compute_type", "int8"), s.get("cpu_threads", 4),
                s.get("beam_size", 3), cfg.repo_path(s["vocabulary_file"]), cfg.repo_path(s["corrections_file"]),
                download_root=cfg.data_path("models/whisper"))
            self.stt.reload_vocab([pp.name for pp in self.personas.personas.values()])
            self.wake = WakeWord(w["model"], w.get("threshold", 0.5)) if w.get("mode") == "wakeword" else None
            self.recorder = UtteranceRecorder(li.get("vad_aggressiveness", 2), li.get("end_silence_ms", 800),
                                              li.get("max_seconds", 15), li.get("no_speech_timeout_s", 5))

    @property
    def tts(self):
        if self._tts is None:
            from .tts import TextToSpeech
            self._tts = TextToSpeech(self.cfg, ROOT)
        return self._tts

    # ------------------------------------------------------------ state
    def _set_state(self, s: str):
        if s != self.state:
            self.state = s
            self.events.emit("state", state=s, persona=self.personas.active_id)

    def _on_speaking(self, speaking: bool):
        if speaking:
            self._set_state("speaking")
        elif self.state == "speaking":
            self._set_state("idle")

    # ------------------------------------------------------------ speaking
    def say(self, text: str, persona: Persona | None = None, wait: bool = False,
            voice: VoiceSpec | None = None):
        """Speak text in a persona's voice (default: active), or an explicit voice
        (used by the dashboard's voice designer preview)."""
        persona = persona or self.personas.active
        self._cancel.clear()
        for sent in sentences(iter([text])):
            if self._cancel.is_set():
                break
            self._play(sent, voice or persona.voice)
        if wait and self.speaker:
            self.speaker.wait()

    def _play(self, text: str, voice: VoiceSpec):
        if not text or not self.speaker:
            return
        audio, sr = self.tts.synth(text, voice)
        if not self._cancel.is_set():
            self.speaker.play(audio, sr)

    def stop_speaking(self):
        self._cancel.set()
        if self.speaker:
            self.speaker.stop()
        self.events.emit("stopped")

    # ------------------------------------------------------------ thinking
    def handle_text(self, text: str, source: str = "voice", speak: bool = True) -> dict:
        """Main entry point for a user utterance, whether voice or API."""
        text = text.strip()
        if not text:
            return {"reply": "", "persona": self.personas.active_id}
        with self._turn_lock:
            self._cancel.clear()
            self.events.emit("heard", text=text, source=source)

            cmd = commands.parse(text)
            if cmd:
                reply = self._run_command(cmd)
                if speak and reply:
                    self.say(reply)
                return {"reply": reply, "persona": self.personas.active_id, "command": cmd.kind}

            local = self._room_command(text)
            if local is not None:
                if speak and local:
                    self.say(local)
                return {"reply": local, "persona": self.personas.active_id, "handled_by": "room"}

            if self.ha:
                ha_reply = self.ha.try_handle(text)
                if ha_reply:
                    self.events.emit("home_assistant", text=text, reply=ha_reply)
                    if speak:
                        self.say(ha_reply)
                    return {"reply": ha_reply, "persona": self.personas.active_id, "handled_by": "home_assistant"}

            return self._ask_llm(text, speak)

    def _room_command(self, text: str) -> str | None:
        """Devices, scenes and media keys. Returns the spoken reply, or None if
        the text isn't a room command (then it goes on to Home Assistant / the LLM)."""
        media = commands.parse_media(text)
        if media:
            from . import media as media_keys
            media_keys.press(*media)
            self.events.emit("media", key=media[0])
            return ""  # act silently: speaking would talk over the music
        dc = commands.parse_device(text)
        if not dc:
            return None
        action, name, value = dc
        hub = self.devices
        try:
            if action == "all_off":
                hub.apply_scene("all_off") if "all_off" in hub.scenes else \
                    [hub.set(d, on=False) for d in hub.devices]
                return "Everything's off."
            if action == "scene":
                sid = hub.find_scene(name) or {"chill": "relax", "movie": "relax"}.get(name)
                if not sid or sid not in hub.scenes:
                    return None
                errors = hub.apply_scene(sid)
                return f"{hub.scenes[sid].get('name', sid)} mode." + (" Some devices didn't respond." if errors else "")
            dev = hub.find(name)
            if not dev:
                return None  # not a known device: let HA / the persona handle it
            if action == "dim" and dev.kind == "ac":
                if not 16 <= value <= 30:
                    return "AC temperature has to be between 16 and 30 degrees."
                hub.set_temperature(dev.id, value)
                return f"AC set to {value} degrees."
            if action == "dim":
                hub.set(dev.id, on=value > 0, brightness=value)
                return f"{dev.name} at {value} percent." if value else f"{dev.name} off."
            hub.set(dev.id, on=action == "on" if action != "toggle" else None, toggle=action == "toggle")
            if dev.kind == "hatch":
                return f"{'Opening' if dev.on else 'Closing'} the {dev.name.lower()}."
            return f"{dev.name} {'on' if dev.on else 'off'}."
        except Exception as e:
            self.events.emit("error", where="devices", message=str(e))
            return "I couldn't reach that device."

    def _ask_llm(self, text: str, speak: bool) -> dict:
        persona = self.personas.active
        # The time goes in the user turn, not the system prompt: a stable system
        # prompt + history prefix lets Ollama reuse its cache, which is much faster on CPU.
        user_msg = f"[{time.strftime('%A %d %B %Y, %H:%M')}] {text}"
        messages = ([{"role": "system", "content": persona.system_prompt()}]
                    + self.personas.messages_for(persona.id)
                    + [{"role": "user", "content": user_msg}])
        self._set_state("thinking")
        reply_parts: list[str] = []
        try:
            for sent in sentences(self.llm.stream_chat(messages, persona.temperature)):
                if self._cancel.is_set():
                    break
                reply_parts.append(sent)
                self.events.emit("reply_sentence", text=sent, persona=persona.id)
                if speak:
                    self._play(sent, persona.voice)
        except Exception as e:
            err = "Sorry, my brain isn't responding. Is Ollama running?"
            self.events.emit("error", where="llm", message=str(e))
            if speak:
                self._play(err, persona.voice)
            return {"reply": err, "persona": persona.id, "error": str(e)}
        reply = " ".join(reply_parts).strip()
        if reply:
            # store exactly what was sent, so the next turn's prompt prefix matches Ollama's cache
            self.personas.append_turn(persona.id, user_msg, reply)
        self.events.emit("reply", text=reply, persona=persona.id)
        if not (self.speaker and self.speaker.speaking):
            self._set_state("idle")
        return {"reply": reply, "persona": persona.id}

    # ------------------------------------------------------------ personas
    def _run_command(self, cmd: commands.Command) -> str:
        ps = self.personas
        if cmd.kind == "stop":
            self.stop_speaking()
            return ""
        if cmd.kind == "default":
            return self.activate(ps.default_id)
        if cmd.kind == "forget":
            ps.clear_history(ps.active_id)
            return "Okay, fresh start."
        if cmd.kind == "list":
            names = [p["name"] for p in ps.list()]
            return "I can be " + ", ".join(names[:-1]) + (" or " if len(names) > 1 else "") + names[-1] + \
                   ". Or tell me to become anyone you like."
        if cmd.kind == "time":  # answered directly: instant and always correct
            return "It's " + time.strftime("%I:%M %p").lstrip("0") + "."
        if cmd.kind == "date":
            return "Today is " + time.strftime("%A, %d %B").replace(" 0", " ") + "."
        if cmd.kind == "who":
            p = ps.active
            return f"I'm {p.name}. {p.description}".strip()
        if cmd.kind == "switch":
            found = ps.find(cmd.arg)
            if found:
                return self.activate(found.id)
            return self.become(cmd.arg)["greeting"]  # unknown name: create it
        if cmd.kind == "become":
            found = ps.find(cmd.arg)
            if found and len(cmd.arg.split()) <= 3:
                return self.activate(found.id)
            return self.become(cmd.arg)["greeting"]
        return ""

    def prefill_active(self):
        """Cache the active persona's prompt in Ollama in the background (if enabled)."""
        if not self.cfg.llm.get("prefill", False):
            return
        p = self.personas.active
        msgs = [{"role": "system", "content": p.system_prompt()}] + self.personas.messages_for(p.id)
        threading.Thread(target=self.llm.prefill, args=(msgs,), daemon=True).start()

    def activate(self, pid: str) -> str:
        p = self.personas.activate(pid)
        self.events.emit("persona", id=p.id, name=p.name)
        self.prefill_active()
        return p.greeting or f"{p.name} here."

    def become(self, description: str, name: str | None = None, save: bool = True,
               voice: dict | None = None) -> dict:
        """Create a persona from any free-text prompt and switch to it."""
        self._set_state("thinking")
        try:
            spec = self.llm.chat_json([{"role": "system", "content": PERSONA_BUILDER_PROMPT},
                                       {"role": "user", "content": description}])
        except Exception as e:
            self.events.emit("error", where="persona_builder", message=str(e))
            spec = {}
        pname = (name or str(spec.get("name") or "").strip() or description.split()[0]).title()[:30]
        prompt = str(spec.get("prompt") or f"You are {description}. Speak and behave exactly like that.")
        if description.lower() not in prompt.lower():
            prompt += f"\nThe user asked for: {description}"
        traits = spec.get("voice_traits") or []
        traits = traits if isinstance(traits, list) else [str(traits)]
        kv, lang = pick_kokoro_voice([str(spec.get("gender", "")), str(spec.get("accent", "")),
                                      *map(str, traits), description])
        try:
            speed = min(1.3, max(0.75, float(spec.get("speed", 1.0))))
        except (TypeError, ValueError):
            speed = 1.0
        vs = VoiceSpec(kokoro_voice=kv, lang=lang, speed=speed)
        if voice:
            vs = VoiceSpec.from_dict({**vs.__dict__, **voice})
        pid = slugify(pname)
        if pid in self.personas.personas and not self.personas.personas[pid].source:
            pid = f"{pid}-{int(time.time()) % 10000}"
        persona = Persona(id=pid, name=pname, prompt=prompt, description=str(spec.get("description") or description),
                          voice=vs, greeting=str(spec.get("greeting") or f"Okay, I'm {pname} now."))
        if save:
            self.personas.save_custom(persona)
        else:
            self.personas.personas[pid] = persona
        self.personas.clear_history(pid)  # a new character starts with a clean slate
        self.personas.activate(pid)
        if self.stt:
            self.stt.reload_vocab([p.name for p in self.personas.personas.values()])
        self.events.emit("persona", id=pid, name=pname, created=True, voice=vs.kokoro_voice)
        self.prefill_active()
        self._set_state("idle")
        return {"id": pid, "name": pname, "greeting": persona.greeting, "voice": vs.__dict__,
                "prompt": prompt}

    # ------------------------------------------------------------ main loop
    def run_forever(self):
        if not self.with_audio:
            raise RuntimeError("engine created without audio")
        self.llm.warm_up()
        if self.cfg.llm.get("prefill", False):
            self.llm.prefill([{"role": "system", "content": self.personas.active.system_prompt()}])
        try:  # the first synthesis is ~2x slower; do it now instead of on the first reply
            self.tts.synth("Ready.", self.personas.active.voice)
        except Exception as e:
            print(f"[tts] warm-up failed: {e}")
        self.mic.start()
        self._set_state("idle")
        w = self.cfg.wake
        follow_secs = w.get("follow_up_seconds", 6)
        follow_up_until = 0.0
        was_speaking = False
        last_near = 0.0
        self.events.emit("ready", wake_word=w.get("model") if self.wake else None,
                         persona=self.personas.active_id)
        try:
            while True:
                block = self.mic.read()
                if block is None:
                    continue
                if self.speaker.speaking:
                    was_speaking = True
                    # While talking, only the wake word is heard, so you can interrupt.
                    if self.wake and self.wake.detect(block):
                        self.stop_speaking()
                        self.wake.reset()
                        was_speaking = False
                        if self._listen_and_handle():
                            follow_up_until = time.time() + follow_secs
                    continue
                if was_speaking:
                    # Reply finished: drop our own voice from the mic buffer, then
                    # allow a follow-up question without the wake word.
                    was_speaking = False
                    self.mic.flush()
                    if self.wake:
                        self.wake.reset()
                    follow_up_until = time.time() + follow_secs if follow_secs else 0.0
                    continue
                if not self.listening_enabled:  # mic paused from the dashboard
                    follow_up_until = 0.0
                    continue
                in_follow_up = time.time() < follow_up_until
                if not (self.wake is None or in_follow_up or self.wake.detect(block)):
                    # log near-misses so a too-quiet mic / too-high threshold is visible
                    if self.wake.last_score >= 0.15 and time.time() - last_near > 1.5:
                        last_near = time.time()
                        self.events.emit("wake_near_miss", score=round(float(self.wake.last_score), 2),
                                         mic_peak=round(self.mic.peak, 3))
                    continue
                if self.wake:
                    self.wake.reset()
                got = self._listen_and_handle(quiet_timeout=in_follow_up)
                follow_up_until = time.time() + follow_secs if got else 0.0
        except KeyboardInterrupt:
            pass
        finally:
            self.mic.stop()

    def _chime(self):
        """Short soft two-note 'ding' so you know it's listening."""
        if not self.cfg.wake.get("chime", True) or not self.speaker:
            return
        sr = 24000
        t = np.arange(int(sr * 0.09)) / sr
        env = np.exp(-t * 30)
        tone = np.concatenate([np.sin(2 * np.pi * 880 * t) * env, np.sin(2 * np.pi * 1320 * t) * env])
        self.speaker.play((tone * 0.25).astype(np.float32), sr)

    def _listen_and_handle(self, quiet_timeout: bool = False) -> bool:
        self._set_state("listening")
        if not quiet_timeout:
            self.events.emit("wake", score=round(float(getattr(self.wake, "last_score", 0.0)), 2))
            self._chime()
        audio = self.recorder.record(self.mic.read)
        if audio is None or len(audio) < 16000 * 0.3:
            self._set_state("idle")
            return False
        self._set_state("transcribing")
        peak = float(np.abs(audio).max())
        rms = float(np.sqrt(np.mean(audio ** 2)))
        try:  # keep the last recording for debugging ("what did it actually hear?")
            import soundfile as sf
            sf.write(self.cfg.data_dir / "last_utterance.wav", audio, 16000)
        except Exception:
            pass
        if 0.0005 < peak < 0.7:  # level quiet speech up to a normal volume for Whisper
            audio = audio * (0.7 / peak)
        t0 = time.time()
        text = self.stt.transcribe(audio)
        self.events.emit("transcript", text=text, seconds=round(time.time() - t0, 2),
                         audio_s=round(len(audio) / 16000, 1), peak=round(peak, 3), rms=round(rms, 4))
        if peak < 0.02:
            self.events.emit("warning", message="Mic level very low: raise audio.input_gain in config.yaml "
                                                "or the mic volume in Windows Sound settings")
        if not text:
            self._set_state("idle")
            return False
        # Runs until the reply text is complete; audio may still be playing after,
        # which the main loop treats as "speaking" (wake word can interrupt).
        self.handle_text(text, "voice")
        return True
