"""Local text-to-speech.

kokoro: fast on CPU (about real time on an i7 laptop), 20+ voices that can be
        blended ("af_heart:0.7,bf_emma:0.3") to design a unique voice per persona.
xtts:   optional zero-shot voice cloning from a short clip. Use only voices you
        have the right to use (your own, or with the person's consent). Slow on CPU.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

from .personas import VoiceSpec


class KokoroTTS:
    def __init__(self, model_path: Path, voices_path: Path):
        from kokoro_onnx import Kokoro

        if not Path(model_path).exists() or not Path(voices_path).exists():
            raise FileNotFoundError(
                f"Kokoro model files missing: {model_path} / {voices_path}. Run scripts/download_models.py")
        self.k = Kokoro(str(model_path), str(voices_path))
        self._cache: dict[str, np.ndarray | str] = {}

    def available_voices(self) -> list[str]:
        return sorted(self.k.get_voices())

    def _voice(self, spec: str):
        """'af_heart' -> name; 'af_heart:0.7,bf_emma:0.3' -> blended style vector."""
        if spec in self._cache:
            return self._cache[spec]
        if ":" not in spec and "," not in spec:
            self._cache[spec] = spec
            return spec
        parts = []
        for item in spec.split(","):
            name, _, w = item.strip().partition(":")
            parts.append((name.strip(), float(w or 1.0)))
        total = sum(w for _, w in parts) or 1.0
        style = sum(self.k.get_voice_style(n) * (w / total) for n, w in parts)
        self._cache[spec] = style
        return style

    def synth(self, text: str, voice: VoiceSpec) -> tuple[np.ndarray, int]:
        samples, sr = self.k.create(text, voice=self._voice(voice.kokoro_voice),
                                    speed=float(voice.speed), lang=voice.lang)
        return np.asarray(samples, dtype=np.float32), sr


class XttsTTS:
    def __init__(self, model_name: str):
        try:
            from TTS.api import TTS  # pip install coqui-tts
        except ImportError as e:
            raise RuntimeError("XTTS needs `pip install coqui-tts`") from e
        self.tts = TTS(model_name).to("cpu")
        self.sr = self.tts.synthesizer.output_sample_rate

    def synth(self, text: str, voice: VoiceSpec, base_dir: Path) -> tuple[np.ndarray, int]:
        wav_path = Path(voice.speaker_wav or "")
        if not wav_path.is_absolute():
            wav_path = base_dir / wav_path
        if not wav_path.exists():
            raise FileNotFoundError(f"speaker_wav not found: {wav_path}")
        wav = self.tts.tts(text=text, speaker_wav=str(wav_path), language=voice.language,
                           speed=float(voice.speed))
        return np.asarray(wav, dtype=np.float32), self.sr


class TextToSpeech:
    """Routes each persona's voice to the right backend, falling back to Kokoro."""

    def __init__(self, cfg, repo_root: Path):
        k = cfg.tts["kokoro"]
        self.kokoro = KokoroTTS(cfg.data_path(k["model_path"]), cfg.data_path(k["voices_path"]))
        self.repo_root = repo_root
        self.xtts = None
        x = cfg.tts.get("xtts", {})
        if x.get("enabled"):
            try:
                self.xtts = XttsTTS(x["model"])
            except Exception as e:
                print(f"[tts] XTTS disabled: {e}")

    def synth(self, text: str, voice: VoiceSpec) -> tuple[np.ndarray, int]:
        if voice.backend == "xtts" and self.xtts:
            try:
                return self.xtts.synth(text, voice, self.repo_root)
            except Exception as e:
                print(f"[tts] XTTS failed, using Kokoro: {e}")
        if voice.backend == "xtts":  # no cloning available: a neutral fallback voice
            voice = VoiceSpec(kokoro_voice="af_sarah", speed=voice.speed)
        return self.kokoro.synth(text, voice)
