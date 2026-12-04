"""Record your own voice to fine-tune speech recognition.

  python training/record_dataset.py               go through training/sentences.txt
  python training/record_dataset.py --free        speak anything, then type what you said
  python training/record_dataset.py --sentences my_lines.txt

Controls for each prompt: Enter = record (stops automatically when you stop
talking) · s = skip · e = edit the transcript · r = redo the last one · q = quit.

Recordings are saved to <data_dir>/dataset/ (wavs/ + metadata.csv). They never
leave this laptop. Already-recorded prompts are skipped, so you can stop and
resume any time.
"""
from __future__ import annotations

import argparse
import csv
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
import soundfile as sf  # noqa: E402

from voice_engine.audio import Microphone  # noqa: E402
from voice_engine.config import load_config  # noqa: E402
from voice_engine.listen import UtteranceRecorder  # noqa: E402


def load_prompts(path: Path) -> list[str]:
    return [l.strip() for l in path.read_text(encoding="utf-8").splitlines()
            if l.strip() and not l.strip().startswith("#")]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sentences", default=str(ROOT / "training" / "sentences.txt"))
    ap.add_argument("--free", action="store_true", help="speak freely, type the transcript after")
    ap.add_argument("--repeat", type=int, default=1, help="record each prompt N times (variety helps)")
    args = ap.parse_args()

    cfg = load_config()
    ds = cfg.data_dir / "dataset"
    wavs = ds / "wavs"
    wavs.mkdir(parents=True, exist_ok=True)
    meta = ds / "metadata.csv"
    rows: list[list[str]] = []
    if meta.exists():
        with open(meta, encoding="utf-8", newline="") as f:
            rows = [r for r in csv.reader(f, delimiter="|") if len(r) == 2]
    done = {}
    for _, t in rows:
        done[t] = done.get(t, 0) + 1

    mic = Microphone(cfg.audio.get("input_device"))
    rec = UtteranceRecorder(aggressiveness=2, end_silence_ms=1000, max_seconds=20, no_speech_timeout_s=6)
    mic.start()

    def save(audio: np.ndarray, text: str):
        name = f"{int(time.time() * 1000)}.wav"
        sf.write(wavs / name, audio, 16000, subtype="PCM_16")
        rows.append([name, text])
        with open(meta, "w", encoding="utf-8", newline="") as f:
            csv.writer(f, delimiter="|").writerows(rows)

    def capture() -> np.ndarray | None:
        mic.flush()
        print("   🎙  listening… (speak now)")
        audio = rec.record(mic.read)
        if audio is None:
            print("   (didn't hear anything, try again)")
            return None
        peak = float(np.abs(audio).max())
        if peak > 0.98:
            print("   ⚠ clipping: move a little further from the mic")
        elif peak < 0.05:
            print("   ⚠ very quiet: speak up or move closer")
        print(f"   ✓ {len(audio) / 16000:.1f}s")
        return audio

    print(f"Saving to {ds}\nAlready recorded: {len(rows)} clips "
          f"({sum(sf.info(wavs / r[0]).duration for r in rows if (wavs / r[0]).exists()) / 60:.1f} min)\n")
    try:
        if args.free:
            while True:
                if input("Enter = record, q = quit > ").strip().lower() == "q":
                    break
                audio = capture()
                if audio is None:
                    continue
                text = input("   Type exactly what you said (empty = discard): ").strip()
                if text:
                    save(audio, text)
            return

        prompts = [p for p in load_prompts(Path(args.sentences)) if done.get(p, 0) < args.repeat]
        for i, text in enumerate(prompts, 1):
            while True:
                print(f"\n[{i}/{len(prompts)}]  \"{text}\"")
                cmd = input("Enter=record  s=skip  e=edit text  r=redo last  q=quit > ").strip().lower()
                if cmd == "q":
                    return
                if cmd == "s":
                    break
                if cmd == "r" and rows:
                    last = rows.pop()
                    (wavs / last[0]).unlink(missing_ok=True)
                    with open(meta, "w", encoding="utf-8", newline="") as f:
                        csv.writer(f, delimiter="|").writerows(rows)
                    print(f"   removed last clip: {last[1]!r}")
                    continue
                if cmd == "e":
                    text = input("   New text: ").strip() or text
                    continue
                audio = capture()
                if audio is not None:
                    save(audio, text)
                    break
    except KeyboardInterrupt:
        pass
    finally:
        mic.stop()
        print(f"\nTotal clips: {len(rows)}. Next: python training/finetune_whisper.py")


if __name__ == "__main__":
    main()
