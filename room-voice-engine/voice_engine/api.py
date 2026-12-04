"""Local HTTP + WebSocket API so other programs (Home Assistant, your future AIs,
scripts, a dashboard) can use the voice engine.

  GET  /status                     engine state + active persona
  GET  /personas                   list personas
  POST /personas/activate {id}     switch persona
  POST /personas/become {prompt, name?, save?, voice?}  create a persona from any prompt and switch
  DELETE /personas/{id}            delete a custom persona
  POST /personas/forget {id?}      clear a persona's conversation history
  POST /ask   {text, speak?}       talk to the active persona (returns the reply)
  POST /say   {text, persona?}     speak text aloud (announcements)
  POST /stop                       stop speaking
  POST /reload                     reload persona files and vocabulary
  WS   /events                     live events: wake, transcript, reply, state, persona
"""
from __future__ import annotations

import asyncio
import os
import threading
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import BaseModel

from .engine import VoiceEngine


class AskBody(BaseModel):
    text: str
    speak: bool = True


class SayBody(BaseModel):
    text: str
    persona: str | None = None


class ActivateBody(BaseModel):
    id: str


class BecomeBody(BaseModel):
    prompt: str
    name: str | None = None
    save: bool = True
    voice: dict[str, Any] | None = None   # e.g. {"kokoro_voice": "bf_emma:0.5,af_bella:0.5", "speed": 1.1}
    speak_greeting: bool = True


class ForgetBody(BaseModel):
    id: str | None = None


class DeviceBody(BaseModel):
    on: bool | None = None
    brightness: int | None = None
    toggle: bool = False


class MediaBody(BaseModel):
    key: str
    times: int = 1


class AudioSettingsBody(BaseModel):
    voice_volume: float | None = None   # 0..1.5, assistant voice only
    listening: bool | None = None       # pause / resume the microphone
    input_gain: float | None = None     # mic boost


class PersonaSaveBody(BaseModel):
    id: str | None = None
    name: str
    prompt: str
    description: str = ""
    greeting: str | None = None
    temperature: float | None = None
    voice: dict[str, Any] = {}


class PreviewBody(BaseModel):
    text: str = "Hi! This is how I sound. Do you like it?"
    voice: dict[str, Any]


def create_app(engine: VoiceEngine) -> FastAPI:
    app = FastAPI(title="Room Voice Engine", version="0.1.0")
    token = os.environ.get(engine.cfg.api.get("token_env", "VOICE_ENGINE_TOKEN"), "")

    def auth(authorization: str | None = Header(default=None)):
        if token and authorization != f"Bearer {token}":
            raise HTTPException(401, "bad or missing token")

    def bg(fn, *args, **kw):
        threading.Thread(target=fn, args=args, kwargs=kw, daemon=True).start()

    @app.get("/status", dependencies=[Depends(auth)])
    def status():
        p = engine.personas.active
        return {"state": engine.state, "persona": {"id": p.id, "name": p.name},
                "llm": engine.llm.model, "mic": engine.with_audio, "speaker": engine.speaker is not None,
                "home_assistant": bool(engine.ha)}

    @app.get("/personas", dependencies=[Depends(auth)])
    def personas():
        return engine.personas.list()

    @app.post("/personas/activate", dependencies=[Depends(auth)])
    def activate(b: ActivateBody):
        try:
            greeting = engine.activate(b.id)
        except KeyError:
            raise HTTPException(404, f"no persona {b.id!r}")
        return {"id": b.id, "greeting": greeting}

    @app.post("/personas/become", dependencies=[Depends(auth)])
    def become(b: BecomeBody):
        result = engine.become(b.prompt, name=b.name, save=b.save, voice=b.voice)
        if b.speak_greeting and engine.speaker is not None:
            bg(engine.say, result["greeting"])
        return result

    @app.delete("/personas/{pid}", dependencies=[Depends(auth)])
    def delete(pid: str):
        if not engine.personas.delete_custom(pid):
            raise HTTPException(400, "only custom personas can be deleted")
        return {"deleted": pid}

    @app.post("/personas/forget", dependencies=[Depends(auth)])
    def forget(b: ForgetBody):
        engine.personas.clear_history(b.id or engine.personas.active_id)
        return {"ok": True}

    @app.post("/ask", dependencies=[Depends(auth)])
    def ask(b: AskBody):
        return engine.handle_text(b.text, source="api", speak=b.speak and engine.speaker is not None)

    @app.post("/say", dependencies=[Depends(auth)])
    def say(b: SayBody):
        persona = engine.personas.find(b.persona) if b.persona else None
        if b.persona and not persona:
            raise HTTPException(404, f"no persona {b.persona!r}")
        bg(engine.say, b.text, persona)
        return {"ok": True}

    @app.post("/stop", dependencies=[Depends(auth)])
    def stop():
        engine.stop_speaking()
        return {"ok": True}

    @app.post("/reload", dependencies=[Depends(auth)])
    def reload():
        engine.personas.reload()
        if engine.stt:
            engine.stt.reload_vocab([p.name for p in engine.personas.personas.values()])
        return {"personas": len(engine.personas.personas)}

    # ---------------------------------------------------------------- dashboard
    from pathlib import Path

    from fastapi.responses import FileResponse

    dash = Path(__file__).parent / "dashboard" / "index.html"

    @app.get("/", include_in_schema=False)
    def dashboard():
        return FileResponse(dash, headers={"Cache-Control": "no-store"})

    # ---------------------------------------------------------------- devices
    @app.get("/devices", dependencies=[Depends(auth)])
    def devices():
        return {"devices": engine.devices.list(),
                "scenes": [{"id": k, "name": v.get("name", k)} for k, v in engine.devices.scenes.items()]}

    @app.post("/devices/refresh", dependencies=[Depends(auth)])
    def devices_refresh():
        engine.devices.refresh()
        return engine.devices.list()

    @app.post("/devices/reload", dependencies=[Depends(auth)])
    def devices_reload():
        engine.devices.reload()
        return engine.devices.list()

    @app.post("/devices/{device_id}", dependencies=[Depends(auth)])
    def device_set(device_id: str, b: DeviceBody):
        if device_id not in engine.devices.devices:
            raise HTTPException(404, f"no device {device_id!r}")
        try:
            return engine.devices.set(device_id, on=b.on, brightness=b.brightness, toggle=b.toggle).as_dict()
        except RuntimeError as e:
            raise HTTPException(502, str(e))

    @app.post("/scenes/{scene_id}", dependencies=[Depends(auth)])
    def scene(scene_id: str):
        if scene_id not in engine.devices.scenes:
            raise HTTPException(404, f"no scene {scene_id!r}")
        return {"errors": engine.devices.apply_scene(scene_id), "devices": engine.devices.list()}

    # ---------------------------------------------------------------- audio
    @app.post("/audio/media", dependencies=[Depends(auth)])
    def media(b: MediaBody):
        from . import media as media_keys
        try:
            return {"ok": media_keys.press(b.key, b.times)}
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.get("/audio/settings", dependencies=[Depends(auth)])
    def audio_settings():
        return {"voice_volume": engine.speaker.volume if engine.speaker else None,
                "listening": engine.listening_enabled,
                "input_gain": engine.mic.gain if engine.mic else None,
                "mic": engine.with_audio}

    @app.post("/audio/settings", dependencies=[Depends(auth)])
    def audio_settings_set(b: AudioSettingsBody):
        if b.voice_volume is not None and engine.speaker:
            engine.speaker.volume = max(0.0, min(1.5, b.voice_volume))
        if b.listening is not None:
            engine.listening_enabled = b.listening
            engine.events.emit("listening", enabled=b.listening)
        if b.input_gain is not None and engine.mic:
            engine.mic.gain = max(0.5, min(20.0, b.input_gain))
        return audio_settings()

    @app.get("/audio/mic", dependencies=[Depends(auth)])
    def mic_level():
        wake = getattr(engine.wake, "last_score", 0.0) if engine.wake else 0.0
        return {"peak": round(engine.mic.peak, 4) if engine.mic else None, "wake_score": round(float(wake), 3)}

    # ---------------------------------------------------------------- voices / persona editing
    @app.get("/voices", dependencies=[Depends(auth)])
    def voices():
        from .personas import KOKORO_VOICES
        return [{"id": v, "tags": sorted(t)} for v, t in KOKORO_VOICES.items()]

    @app.post("/voices/preview", dependencies=[Depends(auth)])
    def voice_preview(b: PreviewBody):
        from .personas import VoiceSpec
        bg(engine.say, b.text, None, False, VoiceSpec.from_dict(b.voice))
        return {"ok": True}

    @app.get("/personas/{pid}", dependencies=[Depends(auth)])
    def persona_get(pid: str):
        p = engine.personas.personas.get(pid)
        if not p:
            raise HTTPException(404, f"no persona {pid!r}")
        return {**p.to_yaml_dict(), "history": [m for m in engine.personas.messages_for(pid)]}

    @app.post("/personas/save", dependencies=[Depends(auth)])
    def persona_save(b: PersonaSaveBody):
        from .personas import Persona, VoiceSpec, slugify
        pid = b.id or slugify(b.name)
        existing = engine.personas.personas.get(pid)
        if existing and existing.source and engine.personas.custom_dir not in existing.source.parents:
            # built-in persona: overwrite its own file so edits persist
            import yaml
            p = Persona(id=pid, name=b.name, prompt=b.prompt, description=b.description,
                        voice=VoiceSpec.from_dict(b.voice), temperature=b.temperature, greeting=b.greeting,
                        source=existing.source)
            existing.source.write_text(yaml.safe_dump(p.to_yaml_dict(), sort_keys=False, allow_unicode=True),
                                       encoding="utf-8")
            engine.personas.personas[pid] = p
        else:
            p = Persona(id=pid, name=b.name, prompt=b.prompt, description=b.description,
                        voice=VoiceSpec.from_dict(b.voice), temperature=b.temperature, greeting=b.greeting)
            engine.personas.save_custom(p)
        engine.events.emit("persona_saved", id=pid, name=b.name)
        return {"id": pid}

    @app.websocket("/events")
    async def events(ws: WebSocket):
        if token and ws.query_params.get("token") != token:
            await ws.close(code=4401)
            return
        await ws.accept()
        loop = asyncio.get_running_loop()
        q: asyncio.Queue = asyncio.Queue(maxsize=500)
        unsubscribe = engine.events.subscribe(lambda e: loop.call_soon_threadsafe(q.put_nowait, e))
        try:
            while True:
                await ws.send_json(await q.get())
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            unsubscribe()

    return app


def serve_in_background(engine: VoiceEngine) -> threading.Thread:
    import uvicorn

    a = engine.cfg.api
    config = uvicorn.Config(create_app(engine), host=a.get("host", "127.0.0.1"),
                            port=int(a.get("port", 8765)), log_level="warning")
    server = uvicorn.Server(config)
    t = threading.Thread(target=server.run, daemon=True, name="api")
    t.start()
    print(f"[api] http://{a.get('host', '127.0.0.1')}:{a.get('port', 8765)}  (docs at /docs)")
    return t
