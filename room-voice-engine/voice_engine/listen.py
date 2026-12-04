"""Wake word detection and end-of-speech detection."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import webrtcvad

FRAME = 320  # 20 ms at 16 kHz, the frame size webrtcvad accepts


class WakeWord:
    def __init__(self, model: str, threshold: float = 0.5):
        import openwakeword
        from openwakeword.model import Model

        self.threshold = threshold
        if Path(model).suffix == ".onnx":
            paths = [model]
        else:
            try:
                openwakeword.utils.download_models(model_names=[model])
            except Exception:
                pass  # already downloaded / offline
            paths = [model]
        self.model = Model(wakeword_models=paths, inference_framework="onnx")
        self.last_score = 0.0

    def detect(self, block: np.ndarray) -> bool:
        scores = self.model.predict(block)
        self.last_score = max(scores.values()) if scores else 0.0
        return self.last_score >= self.threshold

    def reset(self):
        self.model.reset()


class UtteranceRecorder:
    """Collects audio until the speaker stops talking."""

    def __init__(self, aggressiveness=2, end_silence_ms=800, max_seconds=15.0,
                 no_speech_timeout_s=5.0, sample_rate=16000, min_speech_ms=300):
        self.vad = webrtcvad.Vad(aggressiveness)
        self.sr = sample_rate
        self.end_frames = end_silence_ms // 20
        self.max_frames = int(max_seconds * 1000 / 20)
        self.timeout_frames = int(no_speech_timeout_s * 1000 / 20)
        self.min_voiced = max(1, min_speech_ms // 20)

    def record(self, read_block) -> np.ndarray | None:
        """read_block() -> np.int16 array of 1280 samples (or None). Returns float32 audio or None.

        Blips shorter than min_speech_ms (the tail of the wake word, the chime, a
        click) are discarded and it keeps waiting for the real question."""
        frames: list[np.ndarray] = []
        pre_roll: list[np.ndarray] = []  # keep 300 ms before speech starts
        started, silence, total, voiced = False, 0, 0, 0
        while total < self.max_frames:
            block = read_block()
            if block is None:
                continue
            for i in range(0, len(block) - FRAME + 1, FRAME):
                f = block[i:i + FRAME]
                total += 1
                speech = self.vad.is_speech(f.tobytes(), self.sr)
                if not started:
                    pre_roll.append(f)
                    pre_roll = pre_roll[-15:]
                    if speech:
                        started, voiced, silence = True, 1, 0
                        frames = list(pre_roll)
                    elif total > self.timeout_frames:
                        return None
                    continue
                frames.append(f)
                if speech:
                    voiced += 1
                    silence = 0
                else:
                    silence += 1
                if silence >= self.end_frames:
                    if voiced >= self.min_voiced:
                        return _to_float(frames)
                    # just a blip: forget it and keep waiting for real speech
                    started, frames, pre_roll, voiced, silence = False, [], [], 0, 0
                    if total > self.timeout_frames:
                        return None
        return _to_float(frames) if started and voiced >= self.min_voiced else None


def _to_float(frames: list[np.ndarray]) -> np.ndarray:
    return np.concatenate(frames).astype(np.float32) / 32768.0
