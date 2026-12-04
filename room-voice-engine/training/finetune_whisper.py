"""Fine-tune Whisper on YOUR voice with LoRA, on CPU, fully offline (after the
one-time base model download), then convert it for the engine.

  python training/finetune_whisper.py                     # whisper-small, sensible defaults
  python training/finetune_whisper.py --base openai/whisper-base --epochs 5   # faster, smaller

What it does:
  1. Loads <data_dir>/dataset (from record_dataset.py) and holds out 10% for testing.
  2. Trains small LoRA adapters on the attention layers (only ~1% of weights), which
     is enough to learn your accent, pace and vocabulary without forgetting English.
  3. Merges them in, saves the model, and converts it to CTranslate2 int8 at
     <data_dir>/models/whisper-me-ct2, the format the engine runs.
  4. Prints before/after word error rate. Then set `stt.model` in config.yaml to
     the printed path.

Rough time on an i7-1165G7 (CPU only): whisper-small, 200 clips, 4 epochs ≈ 1.5–3 hours.
whisper-base is ~3x faster with lower ceiling accuracy. Leave the laptop plugged in.
"""
from __future__ import annotations

import argparse
import csv
import math
import random
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
import soundfile as sf  # noqa: E402
import torch  # noqa: E402

from voice_engine.config import load_config  # noqa: E402


def load_dataset(ds: Path) -> list[tuple[Path, str]]:
    with open(ds / "metadata.csv", encoding="utf-8", newline="") as f:
        rows = [(ds / "wavs" / r[0], r[1]) for r in csv.reader(f, delimiter="|") if len(r) == 2]
    return [(p, t) for p, t in rows if p.exists()]


def read_audio(path: Path, augment: bool = False) -> np.ndarray:
    audio, sr = sf.read(path, dtype="float32")
    if audio.ndim > 1:
        audio = audio.mean(axis=1)
    if sr != 16000:
        raise ValueError(f"{path} is {sr} Hz; expected 16000")
    if augment:  # light augmentation: gain change + a little room noise
        audio = audio * random.uniform(0.6, 1.3)
        audio = audio + np.random.normal(0, random.uniform(0, 0.004), audio.shape).astype(np.float32)
        audio = np.clip(audio, -1, 1)
    return audio


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="openai/whisper-small")
    ap.add_argument("--epochs", type=int, default=4)
    ap.add_argument("--batch", type=int, default=4)
    ap.add_argument("--lr", type=float, default=1e-3)
    ap.add_argument("--rank", type=int, default=32)
    ap.add_argument("--threads", type=int, default=max(1, (torch.get_num_threads() or 4)))
    ap.add_argument("--language", default="english",
                    help="english = Hinglish written in Latin script (recommended)")
    ap.add_argument("--name", default="whisper-me")
    args = ap.parse_args()

    from peft import LoraConfig, get_peft_model
    from transformers import WhisperForConditionalGeneration, WhisperProcessor

    torch.set_num_threads(args.threads)
    random.seed(0), np.random.seed(0), torch.manual_seed(0)

    cfg = load_config()
    data = load_dataset(cfg.data_dir / "dataset")
    if len(data) < 30:
        sys.exit(f"Only {len(data)} clips found. Record at least 30 (ideally 150+) with record_dataset.py first.")
    random.shuffle(data)
    n_test = max(5, len(data) // 10)
    test, train = data[:n_test], data[n_test:]
    mins = sum(sf.info(p).duration for p, _ in data) / 60
    print(f"{len(train)} train / {len(test)} test clips, {mins:.1f} min of audio")

    cache = cfg.data_dir / "models" / "hf-cache"
    processor = WhisperProcessor.from_pretrained(args.base, cache_dir=cache)
    processor.tokenizer.set_prefix_tokens(language=args.language, task="transcribe")
    model = WhisperForConditionalGeneration.from_pretrained(args.base, cache_dir=cache)
    model.config.forced_decoder_ids = None
    model.generation_config.forced_decoder_ids = None
    start_id = model.config.decoder_start_token_id

    def batchify(items, augment):
        feats = processor.feature_extractor([read_audio(p, augment) for p, _ in items],
                                            sampling_rate=16000, return_tensors="pt").input_features
        label_ids = [processor.tokenizer(t).input_ids for _, t in items]
        label_ids = [l[1:] if l and l[0] == start_id else l for l in label_ids]  # model re-adds it
        width = max(map(len, label_ids))
        labels = torch.full((len(items), width), -100, dtype=torch.long)
        for i, l in enumerate(label_ids):
            labels[i, :len(l)] = torch.tensor(l)
        return feats, labels

    def transcribe(m, items) -> list[str]:
        m.eval()
        out = []
        with torch.no_grad():
            for i in range(0, len(items), 8):
                chunk = items[i:i + 8]
                feats = processor.feature_extractor([read_audio(p) for p, _ in chunk],
                                                    sampling_rate=16000, return_tensors="pt").input_features
                ids = m.generate(input_features=feats, language=args.language, task="transcribe",
                                 max_new_tokens=128)
                out += processor.batch_decode(ids, skip_special_tokens=True)
        return [o.strip() for o in out]

    import jiwer
    norm = lambda s: " ".join("".join(c for c in s.lower() if c.isalnum() or c.isspace()).split())  # noqa: E731
    refs = [norm(t) for _, t in test]

    print("Measuring baseline accuracy…")
    base_wer = jiwer.wer(refs, [norm(h) for h in transcribe(model, test)])
    print(f"Baseline WER: {base_wer:.1%}")

    model = get_peft_model(model, LoraConfig(r=args.rank, lora_alpha=args.rank * 2, lora_dropout=0.05,
                                             target_modules=["q_proj", "k_proj", "v_proj", "out_proj"],
                                             bias="none"))
    model.print_trainable_parameters()
    optim = torch.optim.AdamW([p for p in model.parameters() if p.requires_grad], lr=args.lr, weight_decay=0.01)
    steps = args.epochs * math.ceil(len(train) / args.batch)
    sched = torch.optim.lr_scheduler.OneCycleLR(optim, max_lr=args.lr, total_steps=steps, pct_start=0.1)

    step, t0 = 0, time.time()
    for epoch in range(args.epochs):
        model.train()
        random.shuffle(train)
        losses = []
        for i in range(0, len(train), args.batch):
            feats, labels = batchify(train[i:i + args.batch], augment=True)
            loss = model(input_features=feats, labels=labels).loss
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            optim.step(), sched.step(), optim.zero_grad()
            losses.append(loss.item())
            step += 1
            if step % 5 == 0 or step == steps:
                rate = (time.time() - t0) / step
                print(f"epoch {epoch + 1}/{args.epochs} step {step}/{steps} loss {np.mean(losses[-5:]):.3f} "
                      f"· ~{(steps - step) * rate / 60:.0f} min left", flush=True)
        epoch_wer = jiwer.wer(refs, [norm(h) for h in transcribe(model, test)])
        print(f"== epoch {epoch + 1}: test WER {epoch_wer:.1%} (baseline {base_wer:.1%})")

    print("Merging and saving…")
    merged = model.merge_and_unload()
    hf_dir = cfg.data_dir / "models" / f"{args.name}-hf"
    merged.save_pretrained(hf_dir)
    processor.save_pretrained(hf_dir)

    ct2_dir = cfg.data_dir / "models" / f"{args.name}-ct2"
    from ctranslate2.converters import TransformersConverter
    TransformersConverter(str(hf_dir), copy_files=["tokenizer.json", "preprocessor_config.json"]) \
        .convert(str(ct2_dir), quantization="int8", force=True)

    final_wer = jiwer.wer(refs, [norm(h) for h in transcribe(merged, test)])
    print(f"\nDone. WER {base_wer:.1%} → {final_wer:.1%}")
    print(f"Model for the engine: {ct2_dir}")
    print("Set this in config.yaml:\n  stt:\n    model: " + str(ct2_dir).replace("\\", "/"))
    if final_wer >= base_wer:
        print("No improvement: record more varied clips (more lines, different times of day), then retrain.")


if __name__ == "__main__":
    main()
