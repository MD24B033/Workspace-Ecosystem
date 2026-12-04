"""One-time download of the local models (about 0.9 GB total), into <data_dir>/models.

  kokoro-v1.0.onnx       ~310 MB   (--int8 gives an 88 MB model; on an i7-1165G7 it was 3x SLOWER, so the default is better)
  voices-v1.0.bin         ~27 MB
  openWakeWord models      ~5 MB
  Whisper "small" (int8) ~460 MB   (downloaded by faster-whisper)
After this, the engine runs with no internet connection.
"""
import argparse
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from voice_engine.config import load_config  # noqa: E402

KOKORO = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"


def fetch(url: str, dest: Path):
    if dest.exists() and dest.stat().st_size > 0:
        print(f"✓ {dest.name} already present")
        return
    print(f"↓ {url}")
    tmp = dest.with_suffix(dest.suffix + ".part")

    def hook(n, bs, total):
        if total > 0:
            print(f"\r  {min(100, n * bs * 100 // total)}% of {total / 1e6:.0f} MB", end="", flush=True)
    urllib.request.urlretrieve(url, tmp, hook)
    tmp.rename(dest)
    print()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--int8", action="store_true", help="smaller int8 Kokoro model (was slower on an i7-1165G7)")
    ap.add_argument("--skip-whisper", action="store_true")
    args = ap.parse_args()
    cfg = load_config()
    models = cfg.data_dir / "models"
    models.mkdir(parents=True, exist_ok=True)

    kname = "kokoro-v1.0.int8.onnx" if args.int8 else "kokoro-v1.0.onnx"
    fetch(KOKORO + kname, models / kname)
    fetch(KOKORO + "voices-v1.0.bin", models / "voices-v1.0.bin")
    if args.int8:
        print(f"→ set tts.kokoro.model_path: models/{kname} in config.yaml")

    import openwakeword
    openwakeword.utils.download_models(model_names=[cfg.wake.get("model", "hey_jarvis")])
    print("✓ wake word model")

    if not args.skip_whisper:
        from faster_whisper import WhisperModel
        WhisperModel(cfg.stt["model"], device="cpu", compute_type="int8",
                     download_root=str(models / "whisper"))
        print(f"✓ whisper {cfg.stt['model']}")
    print(f"\nAll models in {models}")


if __name__ == "__main__":
    main()
