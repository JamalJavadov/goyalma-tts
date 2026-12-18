"""GöyAlma TTS local app server (standard library only).

Serves the interface and a small JSON API on 127.0.0.1 for the desktop shell (WKWebView on
macOS, an Edge app window on Windows). Every API call carries a per-launch random token, and
the Host header must be the loopback address, so web pages in a browser cannot drive it.
The voice engine runs in a separate worker process inside the downloaded runtime.
"""
import argparse
import json
import mimetypes
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import uuid
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(APP_DIR))
import setup_runtime as rt  # noqa: E402

VERSION = rt.MANIFEST["version"]
UI_DIR = APP_DIR / "ui"
DEFAULT_VOICE = {"id": "goyalma", "name": "GöyAlma səsi", "audio": str(APP_DIR / "voice" / "goyalma.wav"),
                 "text": (APP_DIR / "voice" / "goyalma.txt").read_text(encoding="utf-8").strip(), "builtin": True}
ITEM_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}_[0-9]{6}(?:-[0-9]+)?$")
VOICE_RE = re.compile(r"^[a-f0-9]{12}$")
DEFAULT_SETTINGS = {"speed": 1.0, "pause": 0.35, "para_pause": 0.7, "max_pause": 0.25, "quality": "normal",
                    "numbers": True, "mp3": True, "voice": "goyalma", "draft": "", "intonation": True, "notify": True}
STYLES = ("yn", "wh", "ex")   # yes/no question, question with a question word, exclamation (textplan.sentence_style)

# Quality modes: the same model with fewer or more refinement steps. Generation time grows linearly
# with the step count (measured: 8 → 16 → 32 steps ≈ 1× → 2× → 4×).
class ItemGone(ValueError):
    """A history item whose folder no longer exists on disk."""


MAX_TEXT_CHARS = 200000  # ≈ 3.5 hours of speech; audio is finished block by block, so length is not a memory problem
MAX_ENGINE_RESTARTS = 2
MODES = {"high": 32, "normal": 16, "fast": 8}
MODE_ORDER = ("high", "normal", "fast")
COMFORT_RTF = 2.0        # a mode is recommended when 1 minute of speech takes at most about 2 minutes
LOW_RAM_GB = 6.0         # below this only the fast mode is recommended
DEFAULT_PER_STEP = {"cuda": 0.03, "mps": 0.05, "cpu": 0.35}  # rough figures if the measurement is skipped
DEFAULT_CPS = 14.5       # characters per second of speech at speed 1.0
PERF_VERSION = 2         # 2: 1.1.1 re-runs the check once, so Windows users hear a correct greeting
# The first-run greeting doubles as the speed measurement. The spoken text spells names the way the
# Azerbaijani model pronounces them; the screen shows the normal spelling.
GREETING_SPOKEN = ("Salam! Göy Alma Yutub kanalından hər kəsə salamlar. "
                   "Səsləndirmə proqramı artıq kompüterinizdə hazırdır.")
GREETING_DISPLAY = ("Salam! GöyAlma YouTube kanalından hər kəsə salamlar. "
                    "Səsləndirmə proqramı artıq kompüterinizdə hazırdır.")
# about one typical text chunk long, so the fixed per-call overhead does not dominate the measurement
PROBE_TEXT = ("Bu qısa cümlə kompüterin sürətini ölçmək üçündür. "
              "Nəticəyə görə sizin üçün ən uyğun rejim seçiləcək.")


def hw_key(hw):
    return "|".join(str(hw.get(k, "")) for k in ("os", "arch", "accelerator", "cpu_count", "chip")) + \
        f"|{round(float(hw.get('ram_gb') or 0))}"


class Perf:
    """Measured speed of this computer (perf.json in the data folder).

    per_step = model seconds per second of speech per refinement step, so a mode's real-time factor is
    per_step × steps. Refined after every finished job, so estimates follow the actual computer."""

    def __init__(self):
        self.path = rt.data_dir() / "perf.json"
        self.lock = threading.Lock()
        self.data = read_json(self.path, {})

    def valid(self, hw):
        d = self.data
        return d.get("version") == PERF_VERSION and d.get("hw_key") == hw_key(hw) and float(d.get("per_step") or 0) > 0

    @staticmethod
    def recommend(per_step, hw):
        if 0 < float(hw.get("ram_gb") or 0) < LOW_RAM_GB:
            return "fast"
        for mode in MODE_ORDER:
            if per_step * MODES[mode] <= COMFORT_RTF:
                return mode
        return "fast"

    def save(self, **fields):
        with self.lock:
            self.data.update(fields, version=PERF_VERSION)
            write_json(self.path, self.data)

    def per_step(self, device=None):
        return float(self.data.get("per_step") or DEFAULT_PER_STEP.get(device or "cpu", 0.35))

    def cps(self):
        return float(self.data.get("cps") or DEFAULT_CPS)

    def load_seconds(self):
        return float(self.data.get("load_seconds") or 30.0)

    def estimate(self, chars, speed, mode, loaded):
        """Seconds to voice `chars` characters: model time + post-processing (+ model loading)."""
        speech = chars / self.cps() / max(speed, 0.1)
        rtf = self.per_step() * MODES.get(mode, 16)
        return speech * rtf + 1.0 + 0.03 * speech + (0.0 if loaded else self.load_seconds())

    def observe(self, steps, model_seconds, gen_audio_seconds, chars=0, speech_seconds=0.0, speed=1.0):
        if not steps or gen_audio_seconds < 2.0 or model_seconds <= 0:
            return
        new = model_seconds / gen_audio_seconds / steps
        with self.lock:
            old = float(self.data.get("per_step") or new)
            self.data["per_step"] = round(old * 0.6 + new * 0.4, 5)
            if chars and speech_seconds > 2.0:
                cps = chars / (speech_seconds * max(speed, 0.1))
                if 6.0 <= cps <= 30.0:
                    self.data["cps"] = round(self.cps() * 0.7 + cps * 0.3, 3)
            self.data["samples"] = int(self.data.get("samples", 0)) + 1
            write_json(self.path, self.data)

    def observe_load(self, seconds):
        if seconds and seconds > 0:
            with self.lock:
                old = float(self.data.get("load_seconds") or seconds)
                self.data["load_seconds"] = round(old * 0.5 + seconds * 0.5, 1)
                write_json(self.path, self.data)

    def public(self):
        d = self.data
        return {"per_step": self.per_step(d.get("device")), "cps": self.cps(), "load_seconds": self.load_seconds(),
                "recommended": d.get("recommended", "normal"), "source": d.get("source", "measured"),
                "device_label": d.get("device_label", ""), "modes": {m: MODES[m] for m in MODE_ORDER},
                "comfort_rtf": COMFORT_RTF}


def log(msg):
    try:
        with open(rt.logs_dir() / "app.log", "a", encoding="utf-8") as f:
            f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {msg}\n")
    except Exception:
        pass


def read_json(path, default):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return default


def write_json(path, value):
    path = Path(path)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


# ---------------------------------------------------------------- voices
class Voices:
    def __init__(self):
        self.dir = rt.data_dir() / "voices"
        self.dir.mkdir(exist_ok=True)
        self.index = self.dir / "voices.json"
        self.lock = threading.Lock()

    def custom(self):
        return [v for v in read_json(self.index, []) if (self.dir / v.get("file", "")).is_file()]

    def all(self):
        out = [DEFAULT_VOICE]
        for v in self.custom():
            styles = {k: {"audio": str(self.dir / s["file"]), "text": s["text"]}
                      for k, s in (v.get("styles") or {}).items() if k in STYLES and (self.dir / s.get("file", "")).is_file()}
            out.append(dict(v, audio=str(self.dir / v["file"]), builtin=False, styles=styles))
        return out

    def get(self, vid):
        return next((v for v in self.all() if v["id"] == vid), None)

    def add_style(self, vid, style, data, text):
        """Store one intonation sample (WAV recorded in the app) of a custom voice, replacing an older one."""
        if style not in STYLES:
            raise ValueError("Naməlum intonasiya növü.")
        text = " ".join(text.split())
        if len(text) < 8 or len(data) < 20000:
            raise ValueError("İntonasiya nümunəsi çox qısadır.")
        with self.lock:
            items = read_json(self.index, [])
            v = next((v for v in items if v["id"] == vid), None)
            if not v:
                raise ValueError("Səs tapılmadı.")
            file = f"{vid}-{style}.wav"
            (self.dir / file).write_bytes(data)
            v.setdefault("styles", {})[style] = {"file": file, "text": text}
            write_json(self.index, items)

    def add(self, name, filename, data, text):
        ext = Path(filename).suffix.lower()
        if ext not in {".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".aiff", ".aif", ".caf", ".webm"}:
            raise ValueError("Bu audio formatı dəstəklənmir. WAV, MP3, M4A, FLAC və ya OGG seçin.")
        vid = uuid.uuid4().hex[:12]
        (self.dir / f"{vid}{ext}").write_bytes(data)
        with self.lock:
            items = read_json(self.index, [])
            items.append({"id": vid, "name": name.strip()[:60] or "Mənim səsim", "file": f"{vid}{ext}",
                          "text": " ".join(text.split()), "added": datetime.now().isoformat(timespec="seconds")})
            write_json(self.index, items)
        return vid

    def delete(self, vid):
        with self.lock:
            items = read_json(self.index, [])
            keep = [v for v in items if v["id"] != vid]
            for v in items:
                if v["id"] == vid:
                    (self.dir / v["file"]).unlink(missing_ok=True)
                    for st in (v.get("styles") or {}).values():
                        (self.dir / st.get("file", "-")).unlink(missing_ok=True)
            write_json(self.index, keep)


# ---------------------------------------------------------------- engine worker
class Engine:
    """One persistent worker process; one command at a time."""

    def __init__(self):
        self.proc = None
        self.lock = threading.Lock()      # serialises commands
        self.listener = None
        self.state = "stopped"            # stopped | loading | ready
        self.device = ""
        self.device_label = ""
        self.finished = threading.Event()
        self.result = None
        self.stderr = None

    def _start(self):
        if self.proc and self.proc.poll() is None:
            return
        self.stderr = open(rt.logs_dir() / "engine.log", "a", encoding="utf-8")
        self.stderr.write(f"\n=== engine start {datetime.now():%Y-%m-%d %H:%M:%S}\n"); self.stderr.flush()
        env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
        # "-I" (isolated) makes Python ignore PYTHONIOENCODING, so on Windows the worker would read its
        # stdin in the ANSI code page (cp1252/cp1254) and turn "ə ı ş ç ğ ö ü" into garbage like "É™".
        # "-X utf8" is a command-line option, so it still applies in isolated mode.
        cmd = [str(rt.runtime_python()), "-X", "utf8", "-I", str(APP_DIR / "engine_worker.py"), "--model", str(rt.model_dir()),
               "--cache", str(rt.data_dir() / "voices" / "cache")]
        # Windows: below-normal priority keeps the desktop responsive; idle cores still go to the engine
        flags = rt.NO_WINDOW | (0x00004000 if rt.IS_WIN else 0)  # BELOW_NORMAL_PRIORITY_CLASS
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.stderr,
                                     text=True, encoding="utf-8", env=env, bufsize=1, creationflags=flags)
        self.state = "loading"
        threading.Thread(target=self._read, args=(self.proc,), daemon=True, name="engine-reader").start()

    def _read(self, proc):
        for line in proc.stdout:
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            kind = ev.get("event")
            if kind == "ready":
                self.state, self.device, self.device_label = "ready", ev.get("device", ""), ev.get("device_label", "")
            if self.listener:
                try:
                    self.listener(ev)
                except Exception as exc:
                    log(f"listener error {exc}")
            if kind in ("done", "prepared", "probed", "error"):
                self.result = ev
                self.finished.set()
        code = proc.wait()
        if proc is self.proc:
            self.state = "stopped"
            if not self.finished.is_set():
                self.result = {"event": "error", "message": f"Səs mühərriki gözlənilmədən dayandı (kod {code}). "
                                                            "Ətraflı: loglar/engine.log", "crashed": True}
                self.finished.set()

    def run(self, command, listener):
        """Send a command and block until it finishes. Returns the terminal event."""
        with self.lock:
            try:
                rt.ensure_vc_runtime(log)
            except RuntimeError as exc:
                return {"event": "error", "message": str(exc), "user": True}
            self._start()
            self.listener = listener
            self.finished.clear()
            self.result = None
            try:
                # ASCII-only JSON (\uXXXX escapes): the text survives any pipe encoding unchanged
                self.proc.stdin.write(json.dumps(command, ensure_ascii=True) + "\n")
                self.proc.stdin.flush()
            except (BrokenPipeError, OSError):
                return {"event": "error", "message": "Səs mühərriki başlamadı. Ətraflı: loglar/engine.log"}
            self.finished.wait()
            self.listener = None
            return self.result

    def kill(self):
        proc = self.proc
        if proc and proc.poll() is None:
            try:
                proc.kill()
            except Exception:
                pass
        self.state = "stopped"


# ---------------------------------------------------------------- application
class App:
    def __init__(self, platform_name):
        self.platform = platform_name
        self.token = secrets.token_urlsafe(24)
        self.voices = Voices()
        self.engine = Engine()
        self.setup = rt.Setup(warmup=self._warmup)
        self.settings_path = rt.data_dir() / "settings.json"
        self.settings = dict(DEFAULT_SETTINGS, **read_json(self.settings_path, {}))
        if self.settings.get("quality") not in MODES:
            self.settings["quality"] = "normal"
        self.perf = Perf()
        self.bench = {"state": "idle", "acknowledged": True}
        self.job = None
        self.job_lock = threading.Lock()
        self.cancel_requested = False
        self.last_ping = None
        self.started = time.time()
        self.update = None
        threading.Thread(target=self._check_update, daemon=True).start()

    # ------------------------------------------------------------ setup / warmup
    def _warmup(self, progress):
        progress("Model yaddaşa yüklənir… (bir neçə dəqiqə çəkə bilər)", 0.2)
        voice = DEFAULT_VOICE

        def listener(ev):
            if ev.get("event") == "ready":
                progress("Səs nümunəsi hazırlanır…", 0.7)
        res = self.engine.run({"cmd": "prepare", "id": "warmup", "voice": voice}, listener)
        if res.get("event") != "prepared":
            raise RuntimeError(res.get("message", "Səs mühərriki işə düşmədi"))

    # ------------------------------------------------------------ state
    def state(self):
        hw = rt.hardware()
        ready = rt.is_ready()
        with self.job_lock:
            job = dict(self.job) if self.job else None
        if job and job.get("eta_until"):
            job["eta_seconds"] = max(0, int(job["eta_until"] - time.time()))
        perf_ok = self.perf.valid(hw)
        bench = self.bench_snapshot()
        welcome = ready and (not perf_ok or bench["state"] in ("running", "failed") or
                             (bench["state"] == "done" and not bench["acknowledged"]))
        return {"version": VERSION, "platform": self.platform, "ready": ready, "hardware": hw,
                "setup": self.setup.snapshot(), "engine": {"state": self.engine.state, "device": self.engine.device,
                                                           "label": self.engine.device_label or hw.get("accelerator_label", "")},
                "job": job, "output_dir": str(rt.output_dir()), "update": self.update,
                "website": rt.MANIFEST.get("website"), "perf": self.perf.public() if perf_ok else None,
                "bench": bench, "welcome": welcome, "on_battery": rt.on_battery(),
                "greeting": GREETING_DISPLAY, "history_rev": self.history_rev()}

    # ------------------------------------------------------------ speed check + greeting
    def bench_snapshot(self):
        with self.job_lock:
            b = dict(self.bench)
        if b.get("eta_until"):
            b["eta_seconds"] = max(0, int(b["eta_until"] - time.time()))
        b.pop("eta_until", None)
        return b

    def _bench_set(self, **kw):
        with self.job_lock:
            self.bench.update(kw)

    def start_bench(self):
        if not rt.is_ready():
            raise ValueError("Əvvəlcə quraşdırma tamamlanmalıdır.")
        with self.job_lock:
            if self.job and self.job["status"] == "running":
                raise ValueError("Səsləndirmə gedir. Bitəndən sonra yoxlayın.")
            if self.bench.get("state") == "running":
                return
            self.bench = {"state": "running", "stage": "prepare", "progress": 0.03, "error": "",
                          "acknowledged": False, "started": time.time(), "greeting": False}
        threading.Thread(target=self._bench_run, daemon=True, name="bench").start()

    def _bench_run(self):
        hw = rt.hardware()
        voice = {"name": DEFAULT_VOICE["name"], "audio": DEFAULT_VOICE["audio"], "text": DEFAULT_VOICE["text"]}
        load = {"seconds": None}
        try:
            def on_prepare(ev):
                if ev.get("event") == "ready":
                    load["seconds"] = ev.get("seconds")
                    self._bench_set(progress=0.25)
            res = self.engine.run({"cmd": "prepare", "id": "bench", "voice": voice}, on_prepare)
            if res.get("event") != "prepared":
                raise RuntimeError(res.get("message", "Səs mühərriki işə düşmədi"))

            self._bench_set(stage="probe", progress=0.3)
            res = self.engine.run({"cmd": "probe", "id": "bench", "voice": voice, "text": PROBE_TEXT, "steps": 8}, None)
            if res.get("event") != "probed" or not res.get("gen_audio_seconds"):
                raise RuntimeError(res.get("message", "Sürət ölçülmədi"))
            probe = (res["model_seconds"], res["gen_audio_seconds"] * res["steps"])
            per_step = probe[0] / probe[1]
            device, device_label = res.get("device", ""), res.get("device_label", "")
            rec = Perf.recommend(per_step, hw)
            self.perf.save(per_step=round(per_step, 5), device=device, device_label=device_label,
                           **({"load_seconds": round(load["seconds"], 1)} if load["seconds"] else {}))

            # greeting in the recommended mode: the user hears the quality they get by default
            predicted = self.perf.estimate(len(GREETING_SPOKEN), 1.0, rec, True)
            self._bench_set(stage="greeting", progress=0.5, mode=rec, eta_until=time.time() + predicted)
            out = rt.data_dir() / "welcome"
            shutil.rmtree(out, ignore_errors=True)
            res = self.engine.run({"cmd": "generate", "id": "bench-greeting", "text": GREETING_SPOKEN, "out_dir": str(out),
                                   "voice": voice, "speed": 1.0, "pause": 0.35, "para_pause": 0.7, "max_pause": 0.25,
                                   "steps": MODES[rec], "numbers": True, "mp3": False}, None)
            greeting = res.get("event") == "done" and (out / "voice.wav").is_file()
            cps = None
            if greeting and res.get("gen_audio_seconds"):
                # both measurements together, weighted by how much speech each produced
                per_step = (probe[0] + res["model_seconds"]) / (probe[1] + res["gen_audio_seconds"] * res["steps"])
                if res.get("speech_seconds"):
                    cps = len(GREETING_SPOKEN) / res["speech_seconds"]
                    cps = cps if 6.0 <= cps <= 30.0 else None
                if per_step * MODES[rec] > COMFORT_RTF * 1.5:   # much slower than the short probe suggested
                    rec = Perf.recommend(per_step, hw)
            elif not greeting:
                log(f"bench greeting failed: {res}")
            self.perf.save(hw_key=hw_key(hw), per_step=round(per_step, 5), recommended=rec, source="measured",
                           measured=datetime.now().isoformat(timespec="seconds"), samples=0,
                           **({"cps": round(cps, 3)} if cps else {}))
            self.settings["quality"] = rec
            write_json(self.settings_path, self.settings)
            self._bench_set(state="done", stage="done", progress=1.0, recommended=rec, greeting=greeting,
                            eta_until=None)
            log(f"bench done: per_step={per_step:.4f} device={device} recommended={rec}")
        except Exception as exc:
            log(f"bench failed: {exc!r}")
            self._bench_set(state="failed", error=str(exc), eta_until=None)

    def skip_bench(self):
        """Use rough defaults when the check cannot run; estimates are then approximate."""
        if self.bench.get("state") == "running":
            raise ValueError("Yoxlama gedir.")
        hw = rt.hardware()
        acc = hw.get("accelerator", "cpu")
        per_step = DEFAULT_PER_STEP.get(acc, 0.35)
        rec = Perf.recommend(per_step, hw)
        self.perf.save(hw_key=hw_key(hw), per_step=per_step, recommended=rec, source="default", device=acc,
                       measured=datetime.now().isoformat(timespec="seconds"), samples=0)
        self.settings["quality"] = rec
        write_json(self.settings_path, self.settings)
        self._bench_set(state="done", acknowledged=True, recommended=rec, greeting=False)

    def ack_bench(self):
        self._bench_set(acknowledged=True)

    def _check_update(self):
        url = rt.MANIFEST.get("update_url")
        if not url:
            return
        try:
            req = urllib.request.Request(url, headers={"User-Agent": f"GoyAlmaTTS/{VERSION}"})
            with urllib.request.urlopen(req, timeout=10) as r:
                info = json.loads(r.read(65536).decode("utf-8"))
            latest = str(info.get("version", ""))
            if latest and tuple(int(x) for x in re.findall(r"\d+", latest)[:3]) > tuple(int(x) for x in VERSION.split(".")):
                page = str(info.get("url") or rt.MANIFEST.get("website"))
                if page.startswith("https://"):
                    self.update = {"version": latest, "url": page, "notes": str(info.get("notes", ""))[:400]}
        except Exception:
            pass

    # ------------------------------------------------------------ history
    def items(self):
        out = []
        root = rt.output_dir()
        for folder in sorted(root.iterdir(), reverse=True) if root.exists() else []:
            if not folder.is_dir() or not ITEM_RE.match(folder.name):
                continue
            voice, raw = folder / "voice.wav", folder / "raw.wav"
            if not voice.exists() and not raw.exists():
                continue
            info = read_json(folder / "info.json", {})
            try:
                text = (folder / "text.txt").read_text(encoding="utf-8")
            except Exception:
                text = ""
            out.append({"id": folder.name, "date": datetime.strptime(folder.name[:17], "%Y-%m-%d_%H%M%S").isoformat(),
                        "preview": text[:220], "chars": len(text), "seconds": info.get("seconds"),
                        "voice": info.get("voice", ""), "mp3": (folder / "voice.mp3").exists(),
                        "has_voice": voice.exists(), "suspect": info.get("suspect_chunks", [])})
        return out[:200]

    def item_folder(self, item):
        if not isinstance(item, str) or not ITEM_RE.match(item):
            raise ValueError("Yanlış element")
        folder = rt.output_dir() / item
        if not folder.is_dir():
            raise ItemGone("Bu səs artıq kompüterdə yoxdur (silinib və ya köçürülüb). Siyahı yeniləndi.")
        return folder

    def history_rev(self):
        """A cheap fingerprint of the output folder. The window compares it on every status poll and
        reloads the list when voices were added, removed or changed outside it (Finder, Explorer,
        another window), so a card never points at files that are gone."""
        root = rt.output_dir()
        parts = []
        try:
            with os.scandir(root) as it:
                for e in it:
                    if e.is_dir() and ITEM_RE.match(e.name):
                        try:
                            parts.append(f"{e.name}:{int(e.stat().st_mtime)}")
                        except OSError:
                            pass
        except OSError:
            return ""
        parts.sort()
        return f"{len(parts)}-{abs(hash(tuple(parts))) % 10**12}"

    # ------------------------------------------------------------ generation
    def generate(self, body):
        if not rt.is_ready():
            raise ValueError("Əvvəlcə quraşdırma tamamlanmalıdır.")
        text = str(body.get("text", "")).strip()
        if not text:
            raise ValueError("Mətn boşdur.")
        if len(text) > MAX_TEXT_CHARS:
            raise ValueError("Mətn çox uzundur (maksimum 200 000 simvol). Hissələrə bölün.")
        voice = self.voices.get(str(body.get("voice", "goyalma")))
        if not voice:
            raise ValueError("Səs tapılmadı.")
        opts = {k: body.get(k, self.settings.get(k)) for k in DEFAULT_SETTINGS if k != "draft"}
        styles = (voice.get("styles") or {}) if opts.get("intonation", True) else {}
        speed = min(1.6, max(0.7, float(opts["speed"])))
        pause = min(1.2, max(0.05, float(opts["pause"])))
        para_pause = min(2.0, max(0.1, float(opts["para_pause"])))
        max_pause = float(opts["max_pause"])
        max_pause = None if max_pause <= 0 else min(1.5, max(0.08, max_pause))
        mode = opts["quality"] if opts["quality"] in MODES else "normal"
        steps = MODES[mode]
        predicted = self.perf.estimate(len(text), speed, mode, self.engine.state == "ready")
        with self.job_lock:
            if self.job and self.job["status"] == "running":
                raise ValueError("Artıq bir səsləndirmə gedir.")
            if self.bench.get("state") == "running":
                raise ValueError("Kompüter yoxlanılır. Bir az sonra yenidən cəhd edin.")
            name = datetime.now().strftime("%Y-%m-%d_%H%M%S")
            folder, n = rt.output_dir() / name, 1
            while folder.exists():
                n += 1
                folder = rt.output_dir() / f"{name}-{n}"
            folder.mkdir(parents=True)
            (folder / "text.txt").write_text(text, encoding="utf-8")
            jid = folder.name
            self.cancel_requested = False
            self.job = {"id": jid, "status": "running", "progress": 0.0, "stage": "Səs modeli hazırlanır…",
                        "error": "", "started": time.time(), "chars": len(text), "eta_seconds": None,
                        "eta_until": time.time() + predicted, "predicted": round(predicted, 1), "mode": mode}
        command = {"cmd": "generate", "id": jid, "text": text, "out_dir": str(folder),
                   "voice": {"name": voice["name"], "audio": voice["audio"], "text": voice["text"]}
                            | ({"styles": styles} if styles else {}),
                   "speed": speed, "pause": pause, "para_pause": para_pause, "max_pause": max_pause,
                   "steps": steps, "numbers": bool(opts["numbers"]), "mp3": bool(opts["mp3"])}
        threading.Thread(target=self._run_job, args=(command, folder, mode, speed), daemon=True, name="job").start()
        return jid

    def _run_job(self, command, folder, mode, speed):
        jid = command["id"]
        chars = len(command["text"])

        def listener(ev):
            kind = ev.get("event")
            if kind == "ready":
                self.perf.observe_load(ev.get("seconds"))
            with self.job_lock:
                job = self.job
                if not job or job["id"] != jid:
                    return
                now = time.time()
                if kind == "loading":
                    job["stage"] = "Səs modeli yaddaşa yüklənir…"
                elif kind == "ready":
                    job["eta_until"] = now + self.perf.estimate(chars, speed, mode, True)
                elif kind == "progress":
                    done, total = ev.get("done", 0), max(1, ev.get("total", 1))
                    cd, ct = ev.get("chars_done", 0), max(1, ev.get("chars_total", 1))
                    job["progress"] = 0.03 + 0.92 * (cd / ct if ct > 1 else done / total)
                    job["stage"] = (f"Hissə {done + 1} / {total}" if done < total else "Səs emal olunur…")
                    job["label"] = ev.get("label", "")
                    if 0 < cd < ct and ev.get("model_seconds"):
                        # measured pace of this very job: model seconds per character so far
                        remaining = (ct - cd) * ev["model_seconds"] / cd
                        job["eta_until"] = now + remaining + 1.0 + 0.03 * chars / self.perf.cps()
                    elif cd >= ct:
                        job["eta_until"] = now + 1.0 + 0.03 * chars / self.perf.cps()
                elif kind == "retry":
                    job["stage"] = f"Hissə {ev.get('chunk')} keyfiyyət yoxlamasından keçmədi, yenidən yaradılır…"

        res = self.engine.run(command, listener)
        # The engine saves every finished chunk, so after a crash (GPU driver reset, out of memory) the
        # same command continues where it stopped instead of starting the whole text again.
        restarts = 0
        while res.get("crashed") and not self.cancel_requested and restarts < MAX_ENGINE_RESTARTS:
            restarts += 1
            log(f"job {jid}: engine stopped ({res.get('message')}); continuing, attempt {restarts}")
            with self.job_lock:
                if self.job and self.job["id"] == jid:
                    self.job["stage"] = "Səs mühərriki yenidən başladılır, iş qaldığı yerdən davam edir…"
            time.sleep(2.0)
            res = self.engine.run(command, listener)
        with self.job_lock:
            job = self.job
            if self.cancel_requested:
                job.update(status="cancelled", stage="Dayandırıldı", progress=0.0)
                shutil.rmtree(folder, ignore_errors=True)
            elif res.get("event") == "done":
                job.update(status="done", progress=1.0, stage="Hazırdır", seconds=res.get("seconds"),
                           elapsed=res.get("elapsed"), suspect=res.get("suspect", []), eta_until=None)
            else:
                job.update(status="failed", stage="Alınmadı", error=res.get("message", "Naməlum xəta"),
                           user_error=bool(res.get("user")))
                if not (folder / "voice.wav").exists():
                    shutil.rmtree(folder, ignore_errors=True)
                log(f"job {jid} failed: {res}")
            if job.get("eta_until") and job["status"] != "running":
                job["eta_until"] = None
        if res.get("event") == "done":
            self.perf.observe(res.get("steps"), res.get("model_seconds", 0), res.get("gen_audio_seconds", 0),
                              chars, res.get("speech_seconds", 0), speed)

    def cancel(self):
        with self.job_lock:
            if self.job and self.job["status"] == "running":
                self.cancel_requested = True
                self.job["stage"] = "Dayandırılır…"
        self.engine.kill()

    # ------------------------------------------------------------ desktop actions
    def reveal(self, path: Path):
        if rt.IS_MAC:
            subprocess.Popen(["open", "-R", str(path)])
        elif rt.IS_WIN:
            subprocess.Popen(["explorer", "/select,", str(path)], creationflags=rt.NO_WINDOW)

    def open_path(self, path: Path):
        if rt.IS_MAC:
            subprocess.Popen(["open", str(path)])
        elif rt.IS_WIN:
            os.startfile(str(path))  # noqa

    def open_url(self, url):
        if not url.startswith("https://"):
            return
        if rt.IS_MAC:
            subprocess.Popen(["open", url])
        elif rt.IS_WIN:
            os.startfile(url)  # noqa

    def delete_item(self, folder: Path):
        """Permanently remove one history item from disk (not to the Trash), so the space is freed."""
        root = rt.output_dir().resolve()
        if folder.is_symlink():
            folder.unlink()
            return
        target = folder.resolve()
        if target.parent != root or not ITEM_RE.match(target.name):
            raise ValueError("Yanlış element")

        def make_writable(func, path, _exc):
            # Windows: read-only files block deletion; clear the flag and retry once.
            os.chmod(path, 0o700)
            func(path)

        last = None
        for attempt in range(6):
            try:
                if not target.exists():
                    return
                shutil.rmtree(target, **({"onexc": make_writable} if sys.version_info >= (3, 12) else {"onerror": make_writable}))
                return
            except OSError as ex:
                # A file can still be open for a moment (player, antivirus scan); wait and retry.
                last = ex
                time.sleep(0.25 * (attempt + 1))
        raise OSError(f"Səsi silmək alınmadı: {last}")

    def save_settings(self, body):
        for k, v in body.items():
            if k not in DEFAULT_SETTINGS:
                continue
            d = DEFAULT_SETTINGS[k]
            if isinstance(d, bool):
                ok = isinstance(v, bool)
            elif isinstance(d, float):
                ok = isinstance(v, (int, float)) and not isinstance(v, bool)
            else:
                ok = isinstance(v, str)
            if ok and k == "quality" and v not in MODES:
                ok = False
            if ok:
                self.settings[k] = v
        self.settings["draft"] = str(self.settings.get("draft", ""))[:MAX_TEXT_CHARS]
        write_json(self.settings_path, self.settings)

    def shutdown(self):
        self.setup.cancel()
        self.engine.kill()


# ---------------------------------------------------------------- HTTP
class Handler(BaseHTTPRequestHandler):
    server_version = "GoyAlmaTTS"
    sys_version = ""
    app: App = None
    port = 0

    def log_message(self, fmt, *args):
        pass

    # ------------------------------------------------------------ helpers
    def _host_ok(self):
        host = self.headers.get("Host", "")
        return host in (f"127.0.0.1:{self.port}", f"localhost:{self.port}")

    def _token_ok(self, query):
        token = self.headers.get("X-Token") or (query.get("t") or [""])[0]
        return secrets.compare_digest(token, self.app.token)

    def _send(self, code, body=b"", ctype="application/json; charset=utf-8", extra=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, value, code=200):
        self._send(code, json.dumps(value, ensure_ascii=False).encode("utf-8"))

    def _error(self, message, code=400):
        self._json({"error": message}, code)

    def _body(self, limit=1 << 20):
        n = int(self.headers.get("Content-Length") or 0)
        if n > limit:
            raise ValueError("Fayl çox böyükdür.")
        return self.rfile.read(n) if n else b""

    # ------------------------------------------------------------ static
    def _static(self, path):
        if path in ("", "/"):
            path = "/index.html"
        target = (UI_DIR / path.lstrip("/")).resolve()
        if UI_DIR.resolve() not in target.parents or not target.is_file():
            return self._send(404, b"not found", "text/plain")
        ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "image/svg+xml"):
            ctype += "; charset=utf-8"
        csp = ("default-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:; style-src 'self' 'unsafe-inline'; "
               "script-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self._send(200, target.read_bytes(), ctype, {"Content-Security-Policy": csp})

    def _file(self, path: Path, download_name=None):
        size = path.stat().st_size
        ctype = {".wav": "audio/wav", ".mp3": "audio/mpeg"}.get(path.suffix, "application/octet-stream")
        start, end = 0, size - 1
        rng = self.headers.get("Range")
        code = 200
        if rng:
            m = re.match(r"bytes=(\d*)-(\d*)", rng)
            if m:
                if m.group(1):
                    start = int(m.group(1)); end = int(m.group(2)) if m.group(2) else size - 1
                elif m.group(2):
                    start = max(0, size - int(m.group(2)))
                end = min(end, size - 1)
                if start > end:
                    self.send_response(416); self.send_header("Content-Range", f"bytes */{size}"); self.end_headers(); return
                code = 206
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        self.send_header("Cache-Control", "no-store")
        if code == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        if download_name:
            self.send_header("Content-Disposition", "attachment; filename*=UTF-8''" + urllib.parse.quote(download_name))
        self.end_headers()
        if self.command == "HEAD":
            return
        with open(path, "rb") as f:
            f.seek(start)
            left = end - start + 1
            while left > 0:
                block = f.read(min(1 << 16, left))
                if not block:
                    break
                try:
                    self.wfile.write(block)
                except (BrokenPipeError, ConnectionResetError):
                    return
                left -= len(block)

    # ------------------------------------------------------------ routing
    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        if not self._host_ok():
            return self._send(403, b"forbidden", "text/plain")
        url = urllib.parse.urlparse(self.path)
        query = urllib.parse.parse_qs(url.query)
        if not url.path.startswith("/api/"):
            return self._static(url.path)
        if not self._token_ok(query):
            return self._error("token", 403)
        app = self.app
        try:
            if url.path == "/api/health":
                return self._json({"ok": True, "version": VERSION})
            if url.path == "/api/state":
                return self._json(app.state())
            if url.path == "/api/history":
                return self._json({"items": app.items()})
            if url.path == "/api/settings":
                return self._json(app.settings)
            if url.path == "/api/voices":
                return self._json({"voices": [{k: v[k] for k in ("id", "name", "builtin")}
                                              | {"text": v["text"], "styles": sorted(v.get("styles") or {})}
                                              for v in app.voices.all()]})
            if url.path == "/api/text":
                folder = app.item_folder(query.get("item", [""])[0])
                return self._json({"text": (folder / "text.txt").read_text(encoding="utf-8")})
            if url.path == "/api/audio":
                folder = app.item_folder(query.get("item", [""])[0])
                kind = query.get("kind", ["voice"])[0]
                name = {"voice": "voice.wav", "raw": "raw.wav", "mp3": "voice.mp3"}.get(kind)
                if not name:
                    return self._error("Fayl tapılmadı", 404)
                if not (folder / name).is_file():
                    raise ItemGone("Bu səsin faylı artıq kompüterdə yoxdur. Siyahı yeniləndi.")
                dl = None
                if query.get("download"):
                    dl = f"GoyAlma-TTS-{folder.name}{Path(name).suffix}"
                return self._file(folder / name, dl)
            if url.path == "/api/welcome-audio":
                path = rt.data_dir() / "welcome" / "voice.wav"
                if not path.is_file():
                    return self._error("Fayl tapılmadı", 404)
                return self._file(path)
            if url.path == "/api/voice-sample":
                voice = app.voices.get(query.get("id", [""])[0])
                if not voice:
                    return self._error("Səs tapılmadı", 404)
                return self._file(Path(voice["audio"]))
            return self._error("not found", 404)
        except ItemGone as exc:
            return self._json({"error": str(exc), "gone": True}, 410)
        except ValueError as exc:
            return self._error(str(exc))
        except Exception as exc:
            log(f"GET {url.path} failed: {exc!r}")
            return self._error(f"Xəta: {exc}", 500)

    def do_POST(self):
        if not self._host_ok():
            return self._send(403, b"forbidden", "text/plain")
        url = urllib.parse.urlparse(self.path)
        if not self._token_ok({}):
            return self._error("token", 403)
        if url.path not in ("/api/voices/upload", "/api/voices/style") and not (self.headers.get("Content-Type") or "").startswith("application/json"):
            return self._error("content-type", 415)
        app = self.app
        try:
            if url.path == "/api/voices/style":
                data = self._body(limit=10 << 20)
                app.voices.add_style(urllib.parse.unquote(self.headers.get("X-Voice-Id", "")),
                                     urllib.parse.unquote(self.headers.get("X-Voice-Style", "")), data,
                                     urllib.parse.unquote(self.headers.get("X-Voice-Text", "")))
                return self._json({"ok": True})
            if url.path == "/api/voices/upload":
                data = self._body(limit=40 << 20)
                name = urllib.parse.unquote(self.headers.get("X-Voice-Name", ""))
                text = urllib.parse.unquote(self.headers.get("X-Voice-Text", ""))
                filename = urllib.parse.unquote(self.headers.get("X-Filename", "voice.wav"))
                if len(" ".join(text.split())) < 10:
                    raise ValueError("Nümunədə deyilən sözləri tam yazın.")
                if len(data) < 20000:
                    raise ValueError("Audio fayl çox kiçikdir.")
                return self._json({"id": app.voices.add(name, filename, data, text)})
            raw = self._body()
            body = json.loads(raw.decode("utf-8")) if raw else {}
            if url.path == "/api/diag":       # recording diagnostics from the voice dialog (numbers only, no audio)
                log("diag " + json.dumps(body, ensure_ascii=False)[:1500])
                return self._json({"ok": True})
            if url.path == "/api/ping":
                app.last_ping = time.time()
                return self._json({"ok": True})
            if url.path == "/api/setup/start":
                app.setup.start()
                return self._json({"ok": True})
            if url.path == "/api/setup/cancel":
                app.setup.cancel()
                return self._json({"ok": True})
            if url.path == "/api/bench/start":
                app.start_bench()
                return self._json({"ok": True})
            if url.path == "/api/bench/ack":
                app.ack_bench()
                return self._json({"ok": True})
            if url.path == "/api/bench/skip":
                app.skip_bench()
                return self._json({"ok": True})
            if url.path == "/api/generate":
                return self._json({"id": app.generate(body)})
            if url.path == "/api/cancel":
                app.cancel()
                return self._json({"ok": True})
            if url.path == "/api/settings":
                app.save_settings(body)
                return self._json({"ok": True})
            if url.path == "/api/reveal":
                folder = app.item_folder(body.get("item"))
                target = folder / ("voice.wav" if (folder / "voice.wav").exists() else "raw.wav")
                app.reveal(target)
                return self._json({"ok": True})
            if url.path == "/api/open-output":
                app.open_path(rt.output_dir())
                return self._json({"ok": True})
            if url.path == "/api/open-logs":
                app.open_path(rt.logs_dir())
                return self._json({"ok": True})
            if url.path == "/api/open-url":
                app.open_url(str(body.get("url", "")))
                return self._json({"ok": True})
            if url.path == "/api/delete":
                if app.job and app.job.get("status") == "running" and app.job.get("id") == body.get("item"):
                    raise ValueError("Gedən işi silmək olmaz.")
                try:
                    app.delete_item(app.item_folder(body.get("item")))
                except ItemGone:
                    pass   # already gone (deleted in Finder/Explorer): the goal is reached
                return self._json({"ok": True})
            if url.path == "/api/voices/delete":
                vid = str(body.get("id", ""))
                if not VOICE_RE.match(vid):
                    raise ValueError("Yanlış səs")
                app.voices.delete(vid)
                return self._json({"ok": True})
            if url.path == "/api/quit":
                self._json({"ok": True})
                threading.Thread(target=lambda: (time.sleep(0.2), stop(app)), daemon=True).start()
                return
            return self._error("not found", 404)
        except ItemGone as exc:
            return self._json({"error": str(exc), "gone": True}, 410)
        except ValueError as exc:
            return self._error(str(exc))
        except Exception as exc:
            log(f"POST {url.path} failed: {exc!r}")
            return self._error(f"Xəta: {exc}", 500)


_server = None


def stop(app):
    try:
        app.shutdown()
    finally:
        if _server:
            threading.Thread(target=_server.shutdown, daemon=True).start()


def parent_alive(pid):
    if rt.IS_WIN:
        import ctypes
        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        code = ctypes.c_ulong()
        ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
        ctypes.windll.kernel32.CloseHandle(handle)
        return code.value == 259  # STILL_ACTIVE
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def watchdog(app, parent_pid, heartbeat):
    while True:
        time.sleep(2)
        if parent_pid and not parent_alive(parent_pid):
            log("parent gone, exiting")
            return stop(app)
        if heartbeat:
            now = time.time()
            busy = (app.job and app.job.get("status") == "running") or app.setup.state == "running"
            if app.last_ping is None and now - app.started > 180:
                log("no window connected, exiting")
                return stop(app)
            if app.last_ping is not None and now - app.last_ping > (30 if not busy else 45):
                log("window closed, exiting")
                return stop(app)


def serve(platform_name, port=0, parent_pid=0, heartbeat=False, on_ready=None):
    """Start the server; blocks until shutdown. on_ready(port, token) is called once listening."""
    global _server
    app = App(platform_name)
    Handler.app = app
    _server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    _server.daemon_threads = True
    Handler.port = _server.server_address[1]
    write_json(rt.data_dir() / "instance.json", {"port": Handler.port, "token": app.token, "pid": os.getpid()})
    log(f"GöyAlma TTS {VERSION} listening on {Handler.port} ({platform_name})")
    if parent_pid or heartbeat:
        threading.Thread(target=watchdog, args=(app, parent_pid, heartbeat), daemon=True).start()
    if on_ready:
        on_ready(Handler.port, app.token)
    try:
        _server.serve_forever(poll_interval=0.5)
    finally:
        app.shutdown()
        try:
            inst = read_json(rt.data_dir() / "instance.json", {})
            if inst.get("pid") == os.getpid():
                (rt.data_dir() / "instance.json").unlink(missing_ok=True)
        except Exception:
            pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--platform", default="mac" if rt.IS_MAC else "win" if rt.IS_WIN else "other")
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--parent-pid", type=int, default=0)
    ap.add_argument("--heartbeat", action="store_true")
    a = ap.parse_args()

    def ready(port, token):
        print(f"READY {port} {token}", flush=True)
    serve(a.platform, a.port, a.parent_pid, a.heartbeat, ready)


if __name__ == "__main__":
    main()
