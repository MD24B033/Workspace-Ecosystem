"""Command line entry point.

  python -m voice_engine run        always-on mode: mic + speaker + API (the normal mode)
  python -m voice_engine chat       type instead of talk; replies are still spoken (good for testing)
  python -m voice_engine chat --mute   type, and read replies (no audio at all)
  python -m voice_engine api        API + speaker, no mic (add --mute for no audio at all)
  python -m voice_engine say "Hello" [--persona coach]
  python -m voice_engine voices     list Kokoro voices you can use or blend
  python -m voice_engine devices    list audio devices (for config.yaml)
"""
from __future__ import annotations

import argparse
import sys

from .config import load_config


def main(argv: list[str] | None = None):
    ap = argparse.ArgumentParser(prog="voice_engine")
    ap.add_argument("command", choices=["run", "chat", "api", "say", "voices", "devices"])
    ap.add_argument("text", nargs="?")
    ap.add_argument("--persona")
    ap.add_argument("--mute", action="store_true")
    ap.add_argument("--config")
    args = ap.parse_args(argv)

    if sys.platform == "win32":
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass

    if args.command == "devices":
        from .audio import list_devices
        print(list_devices())
        return

    cfg = load_config(args.config)

    if args.command == "voices":
        from .tts import KokoroTTS
        k = cfg.tts["kokoro"]
        print("\n".join(KokoroTTS(cfg.data_path(k["model_path"]), cfg.data_path(k["voices_path"])).available_voices()))
        return

    from .engine import VoiceEngine

    if args.command == "run":
        from .api import serve_in_background
        engine = VoiceEngine(cfg, with_audio=True)
        serve_in_background(engine)
        engine.run_forever()
        return

    if args.command == "api":
        import uvicorn

        from .api import create_app
        engine = VoiceEngine(cfg, with_audio=False)
        if not args.mute:  # no mic, but still speak announcements / replies
            from .audio import Speaker
            engine.speaker = Speaker(cfg.audio.get("output_device"))
        uvicorn.run(create_app(engine), host=cfg.api.get("host", "127.0.0.1"), port=int(cfg.api.get("port", 8765)))
        return

    # chat / say: speaker only, no microphone
    engine = VoiceEngine(cfg, with_audio=False)
    speak = not args.mute
    if speak:
        from .audio import Speaker
        engine.speaker = Speaker(cfg.audio.get("output_device"))

    if args.command == "say":
        persona = engine.personas.find(args.persona) if args.persona else None
        engine.say(args.text or "Hello! The voice engine is working.", persona, wait=True)
        return

    print(f"Chatting with {engine.personas.active.name}. Try: 'become a grumpy pirate', "
          "'switch to coach', 'who can you be', 'forget this conversation'. Ctrl+C to quit.")
    try:
        while True:
            text = input("\nyou> ").strip()
            if not text:
                continue
            result = engine.handle_text(text, source="keyboard", speak=speak)
            print(f"{engine.personas.active.name}> {result['reply']}")
            if speak:
                engine.speaker.wait()
    except (KeyboardInterrupt, EOFError):
        print()


if __name__ == "__main__":
    main()
