"""Local speech-to-text with faster-whisper, personalised to your voice.

Three layers of personalisation, from instant to strongest:
  1. vocabulary_file: names and terms you use, fed to Whisper as a hint prompt.
  2. corrections_file: fix-ups for words it still gets wrong.
  3. a fine-tuned model (see training/), set via stt.model in config.yaml.
"""
from __future__ import annotations

import re
from pathlib import Path

import numpy as np
import yaml


class SpeechToText:
    def __init__(self, model: str, language: str | None = "en", compute_type: str = "int8",
                 cpu_threads: int = 4, beam_size: int = 3,
                 vocabulary_file: Path | None = None, corrections_file: Path | None = None,
                 download_root: Path | None = None):
        from faster_whisper import WhisperModel

        self.language = language or None
        self.beam_size = beam_size
        self.model = WhisperModel(model, device="cpu", compute_type=compute_type,
                                  cpu_threads=cpu_threads,
                                  download_root=str(download_root) if download_root else None)
        self.vocab_file, self.corr_file = vocabulary_file, corrections_file
        self.reload_vocab()

    def reload_vocab(self, extra_words: list[str] | None = None):
        words: list[str] = []
        if self.vocab_file and Path(self.vocab_file).exists():
            words = [w.strip() for w in Path(self.vocab_file).read_text(encoding="utf-8").splitlines()
                     if w.strip() and not w.strip().startswith("#")]
        words += extra_words or []
        # A natural sentence that contains the vocabulary works better than a bare list.
        self.prompt = ("Talking to my room assistant, in English and Hinglish. Words I use: "
                       + ", ".join(dict.fromkeys(words)) + ".") if words else None
        self.corrections: list[tuple[re.Pattern, str]] = []
        if self.corr_file and Path(self.corr_file).exists():
            data = yaml.safe_load(Path(self.corr_file).read_text(encoding="utf-8")) or {}
            for wrong, right in data.items():
                pat = re.compile(r"\b" + re.escape(str(wrong)) + r"\b", re.IGNORECASE)
                self.corrections.append((pat, str(right)))

    def transcribe(self, audio: np.ndarray) -> str:
        segments, _info = self.model.transcribe(
            audio, language=self.language, beam_size=self.beam_size,
            initial_prompt=self.prompt, vad_filter=False,
            condition_on_previous_text=False, without_timestamps=True)
        text = " ".join(s.text.strip() for s in segments).strip()
        if _looks_like_hallucination(text, self.prompt):
            return ""
        for pat, right in self.corrections:
            text = pat.sub(right, text)
        return text


_HALLUCINATIONS = {"thank you.", "thanks for watching!", "you", "thank you for watching.", "bye."}


def _looks_like_hallucination(text: str, prompt: str | None) -> bool:
    t = text.lower().strip()
    if not t or t in _HALLUCINATIONS:
        return True
    return bool(prompt and t in prompt.lower())  # echoing the hint prompt back
