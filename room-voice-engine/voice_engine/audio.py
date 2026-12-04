"""Microphone capture and interruptible speaker playback."""
from __future__ import annotations

import queue
import threading
from typing import Callable

import numpy as np
import sounddevice as sd

BLOCK = 1280  # 80 ms at 16 kHz: what openWakeWord expects per prediction


class Microphone:
    """Continuously captures 16 kHz mono int16 audio in 80 ms blocks."""

    def __init__(self, device=None, sample_rate: int = 16000, gain: float = 1.0):
        self.sample_rate = sample_rate
        self.gain = float(gain)
        self.peak = 0.0  # recent peak level (0..1, after gain), for diagnostics
        self.q: queue.Queue[np.ndarray] = queue.Queue(maxsize=200)
        self.stream = sd.InputStream(samplerate=sample_rate, channels=1, dtype="int16",
                                     blocksize=BLOCK, device=device, callback=self._cb)

    def _cb(self, indata, frames, time_info, status):  # runs on the audio thread
        block = indata[:, 0]
        if self.gain != 1.0:  # quiet laptop mics: boost, with clipping protection
            block = np.clip(block.astype(np.float32) * self.gain, -32768, 32767).astype(np.int16)
        else:
            block = block.copy()
        self.peak = max(self.peak * 0.97, float(np.abs(block).max()) / 32768.0)
        try:
            self.q.put_nowait(block)
        except queue.Full:
            try:
                self.q.get_nowait()  # drop oldest so we never fall behind
            except queue.Empty:
                pass

    def start(self):
        self.stream.start()

    def stop(self):
        self.stream.stop()
        self.stream.close()

    def read(self, timeout: float = 1.0) -> np.ndarray | None:
        try:
            return self.q.get(timeout=timeout)
        except queue.Empty:
            return None

    def flush(self):
        while not self.q.empty():
            try:
                self.q.get_nowait()
            except queue.Empty:
                break


class Speaker:
    """Plays audio chunks in order on a background thread; stop() interrupts instantly."""

    def __init__(self, device=None, on_state: Callable[[bool], None] | None = None):
        self.device = device
        self.on_state = on_state or (lambda speaking: None)
        self.q: queue.Queue[tuple[np.ndarray, int] | None] = queue.Queue()
        self._stop = threading.Event()
        self._busy = threading.Event()
        threading.Thread(target=self._run, daemon=True, name="speaker").start()

    @property
    def speaking(self) -> bool:
        return self._busy.is_set() or not self.q.empty()

    volume: float = 1.0  # assistant voice volume (0..1.5), separate from the PC's volume

    def play(self, audio: np.ndarray, sample_rate: int):
        self._stop.clear()
        self.q.put((np.clip(audio.astype(np.float32) * self.volume, -1, 1), sample_rate))

    def stop(self):
        self._stop.set()
        while not self.q.empty():
            try:
                self.q.get_nowait()
            except queue.Empty:
                break
        sd.stop()

    def wait(self, timeout: float | None = None):
        """Block until everything queued has been played (or stopped)."""
        import time
        t0 = time.time()
        while self.speaking and not self._stop.is_set():
            if timeout and time.time() - t0 > timeout:
                break
            time.sleep(0.05)

    def _run(self):
        while True:
            item = self.q.get()
            if item is None:
                return
            audio, sr = item
            if self._stop.is_set():
                continue
            self._busy.set()
            self.on_state(True)
            try:
                # 50 ms fade-in/out avoids clicks between sentences
                n = min(len(audio) // 4, int(sr * 0.05))
                if n > 0:
                    ramp = np.linspace(0, 1, n, dtype=np.float32)
                    audio[:n] *= ramp
                    audio[-n:] *= ramp[::-1]
                sd.play(audio, sr, device=self.device)
                stream = sd.get_stream()
                while stream.active and not self._stop.is_set():
                    sd.sleep(30)
                if self._stop.is_set():
                    sd.stop()
            except Exception as e:
                print(f"[speaker] playback error: {e}")
            finally:
                self._busy.clear()
                if self.q.empty():
                    self.on_state(False)


def list_devices() -> str:
    return str(sd.query_devices())
