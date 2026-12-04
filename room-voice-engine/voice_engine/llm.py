"""Local LLM through Ollama's HTTP API (no cloud)."""
from __future__ import annotations

import json
import re
from typing import Iterator

import httpx


class LocalLLM:
    def __init__(self, base_url: str, model: str, think: bool | None = False,
                 temperature: float = 0.7, keep_alive: str = "30m"):
        self.base_url, self.model = base_url.rstrip("/"), model
        self.think, self.temperature, self.keep_alive = think, temperature, keep_alive
        self.client = httpx.Client(timeout=httpx.Timeout(120.0, connect=5.0))

    def _body(self, messages, temperature, stream, fmt=None):
        body = {"model": self.model, "messages": messages, "stream": stream,
                "keep_alive": self.keep_alive,
                "options": {"temperature": self.temperature if temperature is None else temperature,
                            "num_predict": 160}}
        if self.think is not None:
            body["think"] = self.think
        if fmt:
            body["format"] = fmt
        return body

    def stream_chat(self, messages: list[dict], temperature: float | None = None) -> Iterator[str]:
        """Yields text pieces as the model generates them."""
        with self.client.stream("POST", f"{self.base_url}/api/chat",
                                json=self._body(messages, temperature, True)) as r:
            if r.status_code >= 400:
                r.read()
                raise RuntimeError(f"Ollama {r.status_code}: {r.text[:300]}")
            in_think = False
            for line in r.iter_lines():
                if not line:
                    continue
                chunk = json.loads(line)
                piece = chunk.get("message", {}).get("content", "")
                # Strip <think>...</think> if a model emits reasoning inline.
                if "<think>" in piece:
                    in_think, piece = True, piece.split("<think>")[0]
                if in_think:
                    if "</think>" in piece:
                        in_think, piece = False, piece.split("</think>", 1)[1]
                    else:
                        continue
                if piece:
                    yield piece
                if chunk.get("done"):
                    break

    def chat_json(self, messages: list[dict], temperature: float = 0.8) -> dict:
        r = self.client.post(f"{self.base_url}/api/chat",
                             json=self._body(messages, temperature, False, fmt="json"))
        r.raise_for_status()
        text = r.json().get("message", {}).get("content", "")
        text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
        m = re.search(r"\{.*\}", text, flags=re.S)
        return json.loads(m.group(0) if m else text)

    def prefill(self, messages: list[dict]):
        """Pre-processes a persona's system prompt + history so Ollama caches it.
        On CPU this turns a ~7 s first reply into ~2 s. Safe to call in a background thread."""
        try:
            self.client.post(f"{self.base_url}/api/chat", timeout=180,
                             json={**self._body(messages + [{"role": "user", "content": "."}], 0, False),
                                   "options": {"num_predict": 1}})
        except Exception as e:
            print(f"[llm] prefill failed: {e}")

    def warm_up(self):
        """Loads the model into RAM so the first reply isn't slow."""
        try:
            self.client.post(f"{self.base_url}/api/generate",
                             json={"model": self.model, "prompt": "", "keep_alive": self.keep_alive},
                             timeout=120)
        except Exception as e:
            print(f"[llm] warm-up failed (is Ollama running?): {e}")


_SENTENCE_END = re.compile(r"([.!?।]+[\"')\]]?)(\s+|$)")


_CLAUSE_END = re.compile(r"([,;:—])(\s+)")


def sentences(pieces: Iterator[str], min_chars: int = 12, first_clause_chars: int = 45) -> Iterator[str]:
    """Groups streamed text into speakable sentences so TTS can start early.
    The FIRST chunk may also end at a comma once it's long enough, so the
    speaker starts talking sooner on a slow CPU."""
    buf, first = "", True
    for piece in pieces:
        buf += piece
        while True:
            # first sentence boundary that leaves a chunk long enough to sound natural
            m = next((m for m in _SENTENCE_END.finditer(buf) if m.end() >= min_chars), None)
            if not m and first:
                m = next((m for m in _CLAUSE_END.finditer(buf) if m.end() >= first_clause_chars), None)
            if not m:
                break
            yield clean_for_speech(buf[:m.end()])
            buf, first = buf[m.end():], False
    if buf.strip():
        yield clean_for_speech(buf)


def clean_for_speech(text: str) -> str:
    text = re.sub(r"[*_`#>]+", "", text)                    # markdown
    text = re.sub(r"\[(.*?)\]\(.*?\)", r"\1", text)         # links
    text = re.sub(r"[\U0001F300-\U0001FAFF☀-➿]", "", text)  # emoji
    text = re.sub(r"\s+", " ", text)
    return re.sub(r"\s+([.,!?;:])", r"\1", text).strip()
