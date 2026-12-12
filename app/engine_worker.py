"""GöyAlma TTS engine worker.

Runs inside the downloaded runtime (PyTorch + OmniVoice). Loads the Azerbaijani model once
and serves jobs: one JSON object per line on stdin, events as JSON lines on stdout.
Everything else (library chatter, warnings) goes to stderr, which the app logs.

  {"cmd": "prepare", "voice": {...}}          load model and build the voice prompt
  {"cmd": "generate", "id": ..., "text": ..., "out_dir": ..., "voice": {...}, ...}
  {"cmd": "probe", "id": ..., "text": ..., "voice": {...}, "steps": 8}   timed speed measurement, no files

Events: loading, ready, progress, retry, done, probed, error.
Timing fields (model_seconds, gen_audio_seconds) measure the model alone, so the app can estimate
how long a text takes in each quality mode on this computer.
"""
import os
import sys

for _k, _v in {"HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1", "TOKENIZERS_PARALLELISM": "false",
               "PYTORCH_ENABLE_MPS_FALLBACK": "1", "HF_HUB_DISABLE_TELEMETRY": "1"}.items():
    os.environ[_k] = _v

# Protocol channel = a private copy of stdout; fd 1 is pointed at stderr so stray prints
# from libraries can never corrupt the event stream.
_proto = os.fdopen(os.dup(1), "w", encoding="utf-8", buffering=1)
os.dup2(2, 1)
# Commands arrive as UTF-8 JSON. Never depend on the system code page (Windows: cp1252/cp1254).
sys.stdin.reconfigure(encoding="utf-8", errors="strict")
sys.stderr.reconfigure(encoding="utf-8", errors="backslashreplace")
sys.stdout = sys.stderr

import argparse
import hashlib
import json
import random
import tempfile
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import audio_post  # noqa: E402
import textplan  # noqa: E402

MAX_REF_SECONDS = 15.0


def emit(event, **fields):
    _proto.write(json.dumps({"event": event, **fields}, ensure_ascii=False) + "\n")
    _proto.flush()


def plausible(text, seconds, speed):
    """Characters per second of natural Azerbaijani reading; outside means skipped or stretched speech."""
    rate = len(text) / max(seconds, 0.05) / max(speed, 0.1)
    return 7.0 <= rate <= 26.0, round(rate, 1)


class Engine:
    def __init__(self, model_dir: Path, cache_dir: Path, device_pref: str):
        self.model_dir, self.cache_dir, self.device_pref = model_dir, cache_dir, device_pref
        self.model = None
        self.device = None
        self.half = False
        self.reloads = 0
        self.prompts = {}

    # ------------------------------------------------------------ model
    def pick_device(self):
        import torch
        if self.device_pref in ("cpu", "cuda", "mps"):
            return self.device_pref
        if torch.backends.mps.is_available():
            return "mps"
        if torch.cuda.is_available():
            return "cuda"
        return "cpu"

    def describe(self):
        import torch
        if self.device == "cuda":
            p = torch.cuda.get_device_properties(0)
            return f"NVIDIA {p.name.replace('NVIDIA ', '')} · {p.total_memory / 2**30:.0f} GB"
        if self.device == "mps":
            return "Apple Silicon GPU (Metal)"
        return f"Prosessor (CPU) · {os.cpu_count()} nüvə"

    @staticmethod
    def cpu_threads():
        """PyTorch's default is one thread per physical core; keep one core free on 4+ core machines
        so the computer stays responsive while a long text is being voiced."""
        import torch
        n = torch.get_num_threads()
        return max(1, n - 1) if n >= 4 else max(1, n)

    def _from_pretrained(self, device, half):
        import torch
        from omnivoice import OmniVoice
        return OmniVoice.from_pretrained(str(self.model_dir), device_map=device,
                                         dtype=torch.float16 if half else torch.float32,
                                         local_files_only=True, load_asr=False)

    def load(self, allow_half=True):
        if self.model is not None:
            return
        import torch
        emit("loading", message="Səs modeli yaddaşa yüklənir…")
        device = self.pick_device()
        if device == "cpu":
            torch.set_num_threads(self.cpu_threads())
        # NVIDIA: half precision halves the GPU memory (≈1.7 GB instead of ≈3.3 GB), so 4 GB cards fit,
        # and it is faster. A bad half-precision result is detected in generate() and reloaded in full.
        half = allow_half and device == "cuda"
        t0 = time.monotonic()
        try:
            try:
                model = self._from_pretrained(device, half)
            except Exception as exc:
                if not half:
                    raise
                print(f"[engine] cuda half precision failed ({exc}); trying full precision", file=sys.stderr, flush=True)
                torch.cuda.empty_cache()
                half = False
                model = self._from_pretrained(device, False)
        except Exception as exc:  # GPU without enough memory or an unsupported driver: fall back to CPU
            if device == "cpu":
                raise
            print(f"[engine] {device} failed ({exc}); falling back to CPU", file=sys.stderr, flush=True)
            if device == "cuda":
                torch.cuda.empty_cache()
            device, half = "cpu", False
            torch.set_num_threads(self.cpu_threads())
            model = self._from_pretrained("cpu", False)
        self.model, self.device, self.half = model, device, half
        emit("ready", device=device, device_label=self.describe(), seconds=round(time.monotonic() - t0, 1),
             half=half)

    def reload_full_precision(self):
        import torch
        print("[engine] half precision produced invalid audio; reloading in full precision", file=sys.stderr, flush=True)
        self.model = None
        self.reloads += 1
        self.prompts.clear()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
        self.load(allow_half=False)

    def synth(self, text, prompt, speed, steps):
        """One model call. Returns (audio float32, model seconds). Half-precision failures fall back once."""
        import numpy as np
        import torch
        for _ in range(2):
            t = time.monotonic()
            audio = self.model.generate(text=text, language="az", voice_clone_prompt=prompt, speed=speed,
                                        num_step=steps, guidance_scale=2.0, denoise=True,
                                        postprocess_output=True, normalize_text=False)[0]
            if self.device == "mps":
                torch.mps.synchronize()
            elif self.device == "cuda":
                torch.cuda.synchronize()
            elapsed = time.monotonic() - t
            audio = np.asarray(audio, dtype=np.float32).reshape(-1)
            bad = not len(audio) or not np.isfinite(audio).all() or float(np.max(np.abs(audio))) < 1e-4
            if bad and self.half:
                voice = getattr(self, "_voice", None)
                self.reload_full_precision()
                prompt = self.prompt(voice)
                continue
            if not np.isfinite(audio).all():
                audio = np.nan_to_num(audio)
            return audio, elapsed
        return audio, elapsed

    # ------------------------------------------------------------ voice
    def prompt(self, voice):
        """Voice-clone prompt for {"audio": path, "text": transcript}; cached on disk by content."""
        self._voice = voice
        audio_path = Path(voice["audio"])
        ref_text = " ".join(str(voice["text"]).split())
        digest = hashlib.sha256(audio_path.read_bytes() + b"\n" + ref_text.encode()).hexdigest()[:16]
        if digest in self.prompts:
            return self.prompts[digest]
        from omnivoice import VoiceClonePrompt
        cached = self.cache_dir / f"prompt-{digest}.pt"
        if cached.exists():
            try:
                self.prompts[digest] = VoiceClonePrompt.load(str(cached))
                return self.prompts[digest]
            except Exception:
                cached.unlink(missing_ok=True)
        import numpy as np
        import soundfile as sf
        sr = 24000
        audio, _ = audio_post.load_any(audio_path, sr)
        audio = audio[: int(MAX_REF_SECONDS * sr)]
        trimmed, _, _ = audio_post.trim_edges(audio, sr, lead=0.05, tail=0.15)
        if len(trimmed) < sr * 2:
            raise ValueError("Səs nümunəsi çox qısadır. Ən azı 3 saniyəlik aydın danışıq lazımdır.")
        seconds = len(trimmed) / sr
        rate = len(ref_text.replace(" ", "")) / max(seconds, 0.1)
        if not 6.0 <= rate <= 24.0:
            raise ValueError("Nümunənin mətni səslə uyğun gəlmir. Nümunədə deyilən sözləri tam və dəqiq yazın "
                             f"({len(ref_text)} simvol / {seconds:.1f} saniyə). 15 saniyədən uzun nümunənin yalnız "
                             "ilk 15 saniyəsi istifadə olunur.")
        level = audio_post.integrated_lufs(trimmed, sr)
        if level is not None:
            trimmed = trimmed * np.float32(10 ** ((-20.0 - level) / 20))
        peak = float(np.max(np.abs(trimmed)))
        if peak > 0.98:
            trimmed = trimmed * np.float32(0.98 / peak)
        with tempfile.TemporaryDirectory() as tmp:
            wav = Path(tmp) / "ref.wav"
            sf.write(str(wav), trimmed, sr, subtype="PCM_16")
            prompt = self.model.create_voice_clone_prompt(ref_audio=str(wav), ref_text=ref_text)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        try:
            prompt.save(str(cached))
        except Exception:
            pass
        self.prompts[digest] = prompt
        return prompt

    # ------------------------------------------------------------ generate
    def generate(self, job):
        import numpy as np
        import soundfile as sf
        import torch
        self.load()
        prompt = self.prompt(job["voice"])
        speed = float(job.get("speed", 1.0))
        steps = int(job.get("steps", 32))
        max_pause = job.get("max_pause")
        plan = textplan.plan(job["text"], float(job.get("pause", 0.35)), float(job.get("para_pause", 0.7)),
                             bool(job.get("numbers", True)))
        if not plan:
            raise ValueError("Mətn boşdur.")
        out_dir = Path(job["out_dir"])
        sr = self.model.sampling_rate
        seed0 = int(job.get("seed", 42))
        t0 = time.monotonic()
        clips, log = [], []
        chars_total = sum(len(c) for _, c, _ in plan)
        chars_done = 0
        model_seconds = gen_audio = 0.0
        for n, (pi, chunk, pause) in enumerate(plan):
            emit("progress", id=job["id"], done=n, total=len(plan), label=chunk[:80],
                 chars_done=chars_done, chars_total=chars_total, model_seconds=round(model_seconds, 2))
            best = None
            for attempt in range(3):
                seed = seed0 + attempt
                torch.manual_seed(seed); np.random.seed(seed); random.seed(seed)
                seen = self.reloads
                audio, took = self.synth(chunk, prompt, speed, steps)
                if self.reloads != seen:
                    prompt = self.prompt(job["voice"])
                model_seconds += took
                gen_audio += len(audio) / sr
                trimmed, _, _ = audio_post.trim_edges(audio, sr)
                ok, rate = plausible(chunk, len(trimmed) / sr, speed)
                cand = {"audio": trimmed, "seed": seed, "rate": rate, "ok": ok}
                if best is None or (ok and not best["ok"]) or (ok == best["ok"] and abs(rate - 15) < abs(best["rate"] - 15)):
                    best = cand
                if ok:
                    break
                emit("retry", id=job["id"], chunk=n + 1, rate=rate)
            capped, removed = audio_post.cap_pauses(best["audio"], sr, max_pause)
            clips.append(capped)
            chars_done += len(chunk)
            log.append({"paragraph": pi, "text": chunk, "pause_before": pause, "seed": best["seed"],
                        "chars_per_second": best["rate"], "rate_ok": best["ok"],
                        "pause_removed_seconds": round(removed, 2), "seconds": round(len(capped) / sr, 2)})
        emit("progress", id=job["id"], done=len(plan), total=len(plan), label="Səs emal olunur…",
             chars_done=chars_total, chars_total=chars_total, model_seconds=round(model_seconds, 2))

        levels = [audio_post.speech_db(c, sr) for c in clips]
        known = sorted(v for v in levels if v is not None)
        target = known[len(known) // 2] if known else None
        pieces = []
        for clip, level, (_, _, pause), entry in zip(clips, levels, plan, log):
            gain = 0.0 if target is None or level is None else max(-6.0, min(6.0, target - level))
            entry["gain_db"] = round(gain, 2)
            if pieces and pause > 0:
                pieces.append(np.zeros(int(pause * sr), dtype=np.float32))
            pieces.append(audio_post.fade(clip * np.float32(10 ** (gain / 20)), sr))
        raw = np.concatenate(pieces)
        peak = float(np.max(np.abs(raw))) if len(raw) else 0.0
        if peak > 0.98:
            raw = raw * np.float32(0.98 / peak)
        out_dir.mkdir(parents=True, exist_ok=True)
        sf.write(str(out_dir / "raw.wav"), raw, sr, subtype="PCM_24")
        final, mastering = audio_post.master(raw, sr)
        sf.write(str(out_dir / "voice.wav"), final, audio_post.OUTPUT_RATE, subtype="PCM_24")
        mp3 = bool(job.get("mp3", True)) and audio_post.write_mp3(out_dir / "voice.mp3", final, audio_post.OUTPUT_RATE)
        seconds = round(len(final) / audio_post.OUTPUT_RATE, 2)
        info = {
            "app": "GöyAlma TTS", "model": "LocalDoc/omnivoice-azerbaijani@66d98af8 (CC BY-NC 4.0)",
            "device": self.device, "half_precision": self.half, "voice": job["voice"].get("name", ""),
            "speed": speed, "steps": steps, "model_seconds": round(model_seconds, 2),
            "pause": job.get("pause"), "para_pause": job.get("para_pause"), "max_pause": max_pause,
            "numbers_as_words": bool(job.get("numbers", True)), "seed": seed0, "seconds": seconds,
            "mastering": mastering, "mp3": mp3, "chunks": log,
            "suspect_chunks": [i + 1 for i, e in enumerate(log) if not e["rate_ok"]],
            "elapsed_seconds": round(time.monotonic() - t0, 1),
        }
        (out_dir / "info.json").write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
        emit("done", id=job["id"], seconds=seconds, elapsed=info["elapsed_seconds"], mp3=mp3,
             suspect=info["suspect_chunks"], steps=steps, speed=speed, model_seconds=round(model_seconds, 3),
             gen_audio_seconds=round(gen_audio, 3), speech_seconds=round(sum(e["seconds"] for e in log), 3),
             device=self.device)

    # ------------------------------------------------------------ speed measurement
    def probe(self, job):
        """Time one model call at a given step count. The first call after loading is slower (kernel
        compilation, caches), so a tiny warm-up call runs first and is not counted."""
        import numpy as np
        import torch
        self.load()
        prompt = self.prompt(job["voice"])
        steps = int(job.get("steps", 8))
        torch.manual_seed(7); np.random.seed(7); random.seed(7)
        self.synth(str(job.get("warm_text") or "Salam."), prompt, 1.0, 4)
        if self.reloads:
            prompt = self.prompt(job["voice"])
        torch.manual_seed(42); np.random.seed(42); random.seed(42)
        audio, took = self.synth(str(job["text"]), prompt, 1.0, steps)
        sr = self.model.sampling_rate
        emit("probed", id=job.get("id"), steps=steps, model_seconds=round(took, 3),
             gen_audio_seconds=round(len(audio) / sr, 3), chars=len(job["text"]), device=self.device,
             device_label=self.describe())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--cache", required=True)
    ap.add_argument("--device", default="auto")
    a = ap.parse_args()
    engine = Engine(Path(a.model), Path(a.cache), a.device)
    emit("hello", pid=os.getpid())
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        job = {}
        try:
            job = json.loads(line)
            if job.get("cmd") == "prepare":
                engine.load()
                if job.get("voice"):
                    emit("progress", id=job.get("id", "prepare"), done=0, total=1, label="Səs nümunəsi hazırlanır…")
                    engine.prompt(job["voice"])
                emit("prepared", id=job.get("id", "prepare"), device=engine.device, device_label=engine.describe())
            elif job.get("cmd") == "generate":
                engine.generate(job)
            elif job.get("cmd") == "probe":
                engine.probe(job)
            elif job.get("cmd") == "quit":
                break
        except Exception as exc:
            traceback.print_exc(file=sys.stderr)
            user = isinstance(exc, ValueError)
            emit("error", id=job.get("id"), message=str(exc) if user else f"{type(exc).__name__}: {exc}",
                 user=user)


if __name__ == "__main__":
    main()
