"""First-run setup for GöyAlma TTS (standard library only).

Installs everything the voice engine needs into the per-user data folder:
  1. a private copy of the bundled Python runtime,
  2. PyTorch (Apple GPU on Mac, CUDA when an NVIDIA GPU is present on Windows, else CPU),
  3. the OmniVoice libraries, pinned to the versions the app was built and tested with,
  4. the Azerbaijani OmniVoice model (≈3.2 GB) from Hugging Face, resumable, SHA-256 verified,
  5. a first model load and voice preparation.
The library downloads and the model download run in parallel.
"""
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
MANIFEST = json.loads((APP_DIR / "manifest.json").read_text(encoding="utf-8"))
IS_WIN = os.name == "nt"
IS_MAC = sys.platform == "darwin"
NO_WINDOW = 0x08000000 if IS_WIN else 0  # CREATE_NO_WINDOW


# ---------------------------------------------------------------- locations
def data_dir() -> Path:
    override = os.environ.get("GOYALMA_TTS_HOME")
    if override:
        path = Path(override)
        path.mkdir(parents=True, exist_ok=True)
        return path
    if IS_WIN:
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    elif IS_MAC:
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    path = base / "GoyAlma TTS"
    path.mkdir(parents=True, exist_ok=True)
    return path


def documents_dir() -> Path:
    if IS_WIN:
        try:
            import ctypes
            buf = ctypes.create_unicode_buffer(260)
            if ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buf) == 0 and buf.value:
                return Path(buf.value)
        except Exception:
            pass
    return Path.home() / "Documents"


def output_dir() -> Path:
    override = os.environ.get("GOYALMA_TTS_HOME")
    path = Path(override) / "Output" if override else documents_dir() / "GoyAlma TTS"
    path.mkdir(parents=True, exist_ok=True)
    return path


def runtime_dir() -> Path:
    # short names on Windows keep PyTorch's deep paths under the 260-character limit
    return data_dir() / ("rt" if IS_WIN else "runtime")


def runtime_root() -> Path:
    return runtime_dir() / ("py" if IS_WIN else "python")


def runtime_python() -> Path:
    return runtime_root() / "python.exe" if IS_WIN else runtime_root() / "bin" / "python3"


def model_dir() -> Path:
    return data_dir() / "model"


def logs_dir() -> Path:
    path = data_dir() / "logs"
    path.mkdir(parents=True, exist_ok=True)
    return path


def bundled_python_root() -> Path:
    """The Python the app ships with (the one running this module)."""
    return Path(sys.base_prefix)


# ---------------------------------------------------------------- hardware
def _run(cmd, timeout=8):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                              creationflags=NO_WINDOW).stdout.strip()
    except Exception:
        return ""


def total_ram_gb() -> float:
    try:
        if IS_MAC:
            return int(_run(["sysctl", "-n", "hw.memsize"]) or 0) / 2 ** 30
        if IS_WIN:
            import ctypes

            class MEM(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            m = MEM(); m.dwLength = ctypes.sizeof(MEM)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
            return m.ullTotalPhys / 2 ** 30
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2 ** 30
    except Exception:
        return 0.0


def nvidia_gpu():
    """(name, memory GB) of the first NVIDIA GPU, or None."""
    exe = shutil.which("nvidia-smi")
    if not exe and IS_WIN:
        cand = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "nvidia-smi.exe"
        exe = str(cand) if cand.exists() else None
    if not exe:
        return None
    out = _run([exe, "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"])
    if not out:
        return None
    name, _, mem = out.splitlines()[0].partition(",")
    try:
        return name.strip(), round(float(mem) / 1024, 1)
    except ValueError:
        return name.strip(), 0.0


_HW = None


def hardware() -> dict:
    global _HW
    if _HW is not None:
        return _HW
    machine = platform.machine().lower()
    info = {"os": "macOS" if IS_MAC else "Windows" if IS_WIN else platform.system(),
            "os_version": platform.mac_ver()[0] if IS_MAC else platform.version(),
            "arch": machine, "cpu_count": os.cpu_count() or 1, "ram_gb": round(total_ram_gb(), 1),
            "free_disk_gb": round(shutil.disk_usage(data_dir()).free / 2 ** 30, 1)}
    if IS_MAC:
        chip = _run(["sysctl", "-n", "machdep.cpu.brand_string"])
        info["chip"] = chip
        info["accelerator"] = "mps" if machine == "arm64" else "cpu"
        info["accelerator_label"] = f"{chip} · GPU (Metal)" if machine == "arm64" else chip
        info["supported"] = machine == "arm64"
        info["unsupported_reason"] = "" if machine == "arm64" else \
            "Bu Mac Intel prosessorludur. GöyAlma TTS Apple Silicon (M1 və daha yeni) Mac-lər üçündür."
    else:
        gpu = nvidia_gpu() if IS_WIN else None
        info["chip"] = platform.processor()
        if gpu and gpu[1] >= 3.5:
            info["accelerator"], info["accelerator_label"] = "cuda", f"NVIDIA {gpu[0].replace('NVIDIA ', '')} · {gpu[1]:.0f} GB"
        else:
            info["accelerator"] = "cpu"
            info["accelerator_label"] = f"Prosessor (CPU) · {info['cpu_count']} nüvə"
        ok64 = machine in ("amd64", "x86_64")
        info["supported"] = ok64
        info["unsupported_reason"] = "" if ok64 else "64-bit Windows (x64) tələb olunur."
    info["low_ram"] = 0 < info["ram_gb"] < 7.5
    return info


_BATTERY = (0.0, False)


def on_battery() -> bool:
    """True when a laptop runs on battery (checked at most every 20 s)."""
    global _BATTERY
    if time.time() - _BATTERY[0] < 20:
        return _BATTERY[1]
    value = False
    try:
        if IS_MAC:
            value = "'Battery Power'" in _run(["pmset", "-g", "batt"], timeout=3)
        elif IS_WIN:
            import ctypes

            class SPS(ctypes.Structure):
                _fields_ = [("ACLineStatus", ctypes.c_ubyte), ("BatteryFlag", ctypes.c_ubyte),
                            ("BatteryLifePercent", ctypes.c_ubyte), ("SystemStatusFlag", ctypes.c_ubyte),
                            ("BatteryLifeTime", ctypes.c_ulong), ("BatteryFullLifeTime", ctypes.c_ulong)]
            st = SPS()
            if ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(st)):
                value = st.ACLineStatus == 0 and st.BatteryFlag != 128  # 128 = no system battery
    except Exception:
        value = False
    _BATTERY = (time.time(), value)
    return value


# ---------------------------------------------------------------- Microsoft Visual C++ runtime (Windows)
# PyTorch's DLLs (c10.dll, torch_cpu.dll …) import MSVCP140.dll, which neither the torch wheel nor the
# bundled Python ships. Without the Visual C++ 2015-2022 x64 runtime Windows refuses to load torch
# ("WinError 126 … c10.dll"). The installer bundles Microsoft's vc_redist.x64.exe; this is the in-app fallback.
VC_DLLS = ("msvcp140.dll", "vcruntime140.dll", "vcruntime140_1.dll")


def vc_runtime_ok() -> bool:
    if not IS_WIN:
        return True
    system32 = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
    return all((system32 / name).exists() for name in VC_DLLS)


def vc_redist_path() -> Path:
    return APP_DIR.parent / "redist" / "vc_redist.x64.exe"


VC_MISSING_MESSAGE = ("Kompüterdə «Microsoft Visual C++ Runtime» quraşdırılmayıb — səs mühərriki onsuz işləmir. "
                      "Açılan Windows pəncərəsində icazə verin və ya GöyAlma TTS quraşdırıcısını yenidən işə salın.")


def ensure_vc_runtime(log=None) -> None:
    """Install the bundled Visual C++ runtime if it is missing. Raises RuntimeError if it stays missing."""
    if vc_runtime_ok():
        return
    exe = vc_redist_path()
    if exe.exists():
        try:
            # the Microsoft bundle asks for administrator rights itself (UAC prompt)
            code = subprocess.run([str(exe), "/install", "/passive", "/norestart"], timeout=900).returncode
            if log:
                log(f"vc_redist exit code {code}")
        except Exception as exc:
            if log:
                log(f"vc_redist failed: {exc}")
    if not vc_runtime_ok():
        raise RuntimeError(VC_MISSING_MESSAGE)


# ---------------------------------------------------------------- state markers
def _runtime_signature() -> str:
    rt = MANIFEST["runtime"]
    acc = hardware()["accelerator"]
    raw = json.dumps([rt, acc, (APP_DIR / "constraints.txt").read_text(encoding="utf-8"), sys.version],
                     sort_keys=True)
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def _model_signature() -> str:
    return MANIFEST["model"]["id"]


def runtime_ready() -> bool:
    marker = runtime_dir() / "ready.json"
    try:
        return json.loads(marker.read_text())["signature"] == _runtime_signature() and runtime_python().exists()
    except Exception:
        return False


def model_ready() -> bool:
    marker = model_dir() / "ready.json"
    try:
        return json.loads(marker.read_text())["id"] == _model_signature() and all(
            (model_dir() / f.get("dest", f["path"])).stat().st_size == f["size"] for f in MANIFEST["model"]["files"])
    except Exception:
        return False


def is_ready() -> bool:
    return runtime_ready() and model_ready()


# ---------------------------------------------------------------- setup job
class Cancelled(Exception):
    pass


class Setup:
    """Thread-safe setup job; the UI polls snapshot()."""

    STEPS = [("check", "Kompüter yoxlanılır"), ("runtime", "Python mühiti hazırlanır"),
             ("torch", "PyTorch quraşdırılır"), ("libs", "Səs kitabxanaları quraşdırılır"),
             ("model", "Azərbaycan səs modeli yüklənir (≈3.3 GB)"), ("verify", "Model yoxlanılır"),
             ("warmup", "Səs modeli ilk dəfə işə salınır")]

    def __init__(self, warmup=None):
        self.lock = threading.Lock()
        self.warmup = warmup  # callable(progress_fn) supplied by the server
        self.thread = None
        self.cancel_flag = threading.Event()
        self.procs = []
        self.reset()

    def reset(self):
        self.state = "idle"  # idle | running | done | failed | cancelled
        self.error = ""
        self.steps = {k: {"id": k, "title": t, "status": "pending", "detail": "", "progress": 0.0}
                      for k, t in self.STEPS}
        self.started = None
        self.bytes_total = sum(f["size"] for f in MANIFEST["model"]["files"])
        self.bytes_done = 0
        self.speed = 0.0

    def snapshot(self):
        with self.lock:
            order = [k for k, _ in self.STEPS]
            weights = {"check": 1, "runtime": 3, "torch": 22, "libs": 12, "model": 52, "verify": 4, "warmup": 6}
            total = sum(weights.values())
            done = sum(weights[k] * (1.0 if self.steps[k]["status"] in ("done", "skipped")
                                     else self.steps[k]["progress"]) for k in order)
            remaining = None
            if self.state == "running" and self.speed > 0 and self.steps["model"]["status"] == "running":
                remaining = int((self.bytes_total - self.bytes_done) / self.speed)
            return {"state": self.state, "error": self.error, "overall": round(done / total, 4),
                    "steps": [dict(self.steps[k]) for k in order], "model_bytes": self.bytes_done,
                    "model_total": self.bytes_total, "speed": self.speed, "eta_seconds": remaining}

    def _set(self, key, **kw):
        with self.lock:
            self.steps[key].update(kw)

    def start(self):
        with self.lock:
            if self.state == "running":
                return
        self.reset()
        self.cancel_flag.clear()
        self.state = "running"
        self.started = time.time()
        self.thread = threading.Thread(target=self._run, name="setup", daemon=True)
        self.thread.start()

    def cancel(self):
        self.cancel_flag.set()
        for p in list(self.procs):
            try:
                p.kill()
            except Exception:
                pass

    def _check_cancel(self):
        if self.cancel_flag.is_set():
            raise Cancelled()

    # -------------------------------------------------------- run
    def _run(self):
        log = logs_dir() / "setup.log"
        try:
            with open(log, "a", encoding="utf-8") as self.log:
                self.log.write(f"\n=== setup {time.strftime('%Y-%m-%d %H:%M:%S')} {json.dumps(hardware())}\n")
                self._step_check()
                errors = []

                user_cancel = self.cancel_flag  # set by cancel(); `abort` also stops the sibling job
                abort = threading.Event()

                def model_job():
                    try:
                        self._step_model()
                        self._step_verify()
                    except BaseException as exc:
                        errors.append(exc)
                        abort.set()
                        self.cancel()  # stop pip too; the real error is reported below

                model_thread = None
                if model_ready():
                    for k in ("model", "verify"):
                        self._set(k, status="skipped", detail="Artıq yüklənib", progress=1.0)
                else:
                    model_thread = threading.Thread(target=model_job, name="model-download", daemon=True)
                    model_thread.start()
                try:
                    if runtime_ready():
                        for k in ("runtime", "torch", "libs"):
                            self._set(k, status="skipped", detail="Artıq quraşdırılıb", progress=1.0)
                    else:
                        self._step_runtime()
                        self._step_torch()
                        self._step_libs()
                        (runtime_dir() / "ready.json").write_text(json.dumps(
                            {"signature": _runtime_signature(), "installed": time.strftime("%Y-%m-%d %H:%M:%S")}))
                except BaseException as exc:
                    if not abort.is_set():
                        errors.insert(0, exc)
                        self.cancel()  # stop the model download
                if model_thread:
                    model_thread.join()
                real = [e for e in errors if not isinstance(e, Cancelled)]
                if real:
                    raise real[0]
                if errors or user_cancel.is_set():
                    raise Cancelled()
                self._check_cancel()
                self._step_warmup()
            with self.lock:
                self.state = "done"
        except Cancelled:
            with self.lock:
                self.state, self.error = "cancelled", "Quraşdırma dayandırıldı. Yenidən başladanda qaldığı yerdən davam edəcək."
        except Exception as exc:
            with self.lock:
                self.state = "failed"
                self.error = friendly_error(exc)
                for s in self.steps.values():
                    if s["status"] == "running":
                        s["status"] = "failed"
            try:
                with open(log, "a", encoding="utf-8") as f:
                    import traceback
                    traceback.print_exc(file=f)
            except Exception:
                pass

    def _step_check(self):
        self._set("check", status="running")
        hw = hardware()
        hw["free_disk_gb"] = round(shutil.disk_usage(data_dir()).free / 2 ** 30, 1)
        if not hw["supported"]:
            raise RuntimeError(hw["unsupported_reason"])
        if not vc_runtime_ok():
            self._set("check", detail="Microsoft Visual C++ Runtime quraşdırılır…")
            ensure_vc_runtime(lambda m: (self.log.write(m + "\n"), self.log.flush()))
        need = 0.0 if model_ready() else 3.4
        need += 0.0 if runtime_ready() else (5.5 if hw["accelerator"] == "cuda" else 2.2)
        if hw["free_disk_gb"] < need + 1.0:
            raise RuntimeError(f"Diskdə kifayət qədər boş yer yoxdur: {need + 1:.0f} GB lazımdır, "
                               f"{hw['free_disk_gb']:.1f} GB boşdur.")
        self._set("check", status="done", progress=1.0, detail=hw["accelerator_label"])

    def _step_runtime(self):
        self._set("runtime", status="running", detail="Fayllar köçürülür…")
        target = runtime_root()
        if target.exists():
            shutil.rmtree(target, ignore_errors=True)
        (runtime_dir()).mkdir(parents=True, exist_ok=True)
        shutil.copytree(bundled_python_root(), target, symlinks=not IS_WIN,
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        self._check_cancel()
        self._set("runtime", status="done", progress=1.0, detail="Python " + platform.python_version())

    def _pip(self, key, args, base, span):
        """Run pip with machine-readable progress; maps downloads onto [base, base+span] of the step."""
        env = dict(os.environ)
        env.update({"PIP_DISABLE_PIP_VERSION_CHECK": "1", "PIP_NO_INPUT": "1", "PYTHONNOUSERSITE": "1",
                    "PIP_CACHE_DIR": str(data_dir() / "cache" / "pip")})
        cmd = [str(runtime_python()), "-I", "-m", "pip", "install", "--progress-bar", "raw",
               "--no-warn-script-location", "--prefer-binary"] + args
        self.log.write("$ " + " ".join(cmd) + "\n"); self.log.flush()
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                encoding="utf-8", errors="replace", env=env, creationflags=NO_WINDOW, bufsize=1)
        self.procs.append(proc)
        current, files = "", 0
        tail = []
        try:
            for line in proc.stdout:
                self.log.write(line)
                tail = (tail + [line.rstrip()])[-25:]
                m = re.match(r"Progress (\d+) of (\d+)", line)
                if m:
                    done, total = int(m.group(1)), max(1, int(m.group(2)))
                    self._set(key, progress=base + span * min(0.97, (files + done / total) / max(files + 1, 3)),
                              detail=f"{current} · {done / 2**20:.0f} / {total / 2**20:.0f} MB")
                    continue
                m = re.match(r"\s*Downloading (\S+?)(?:-\d[^ ]*)?(?:\.whl|\.tar\.gz)?(?: \((.+)\))?$", line.strip())
                if m and not line.strip().endswith(".metadata"):
                    current = m.group(1).split("-")[0]
                    files += 1
                elif line.startswith("Installing collected packages"):
                    self._set(key, detail="Paketlər quraşdırılır…", progress=base + span * 0.97)
                if self.cancel_flag.is_set():
                    proc.kill()
            proc.wait()
        finally:
            self.procs.remove(proc)
        self._check_cancel()
        if proc.returncode != 0:
            raise RuntimeError("Paket quraşdırılmadı:\n" + "\n".join(tail[-8:]))

    def _step_torch(self):
        self._set("torch", status="running", detail="Yüklənir…")
        rt = MANIFEST["runtime"]
        args = [f"torch=={rt['torch']}", f"torchaudio=={rt['torchaudio']}"]
        acc = hardware()["accelerator"]
        if acc == "cuda":
            args += ["--index-url", rt["cuda_index"], "--extra-index-url", "https://pypi.org/simple"]
        elif IS_WIN:
            args += ["--index-url", rt["cpu_index"], "--extra-index-url", "https://pypi.org/simple"]
        self._pip("torch", args, 0.0, 1.0)
        self._set("torch", status="done", progress=1.0,
                  detail={"cuda": "NVIDIA GPU (CUDA)", "mps": "Apple GPU (Metal)"}.get(acc, "CPU"))

    def _step_libs(self):
        self._set("libs", status="running", detail="Yüklənir…")
        rt = MANIFEST["runtime"]
        self._pip("libs", rt["packages"] + ["-c", str(APP_DIR / "constraints.txt")], 0.0, 1.0)
        shutil.rmtree(data_dir() / "cache" / "pip", ignore_errors=True)
        self._set("libs", status="done", progress=1.0, detail="OmniVoice, Transformers, SoundFile")

    # -------------------------------------------------------- model
    def _seed_candidates(self, f):
        """Already-downloaded copies (e.g. the developer's own machine) that can be reused after hashing."""
        roots = [os.environ.get("GOYALMA_TTS_MODEL_SEED", ""),
                 str(Path.home() / "LocalAI" / "OmniVoice-Azerbaijani" / "model")]
        for r in filter(None, roots):
            p = Path(r) / f.get("dest", f["path"])
            if p.is_file() and p.stat().st_size == f["size"]:
                yield p

    def _step_model(self):
        self._set("model", status="running", detail="Bağlantı qurulur…")
        mdir = model_dir()
        mdir.mkdir(parents=True, exist_ok=True)
        files = MANIFEST["model"]["files"]
        done_bytes = 0
        window = []  # (time, bytes) for speed
        for f in files:
            dest = mdir / f.get("dest", f["path"])
            dest.parent.mkdir(parents=True, exist_ok=True)
            if dest.exists() and dest.stat().st_size == f["size"] and (dest.with_suffix(dest.suffix + ".ok")).exists():
                done_bytes += f["size"]
                continue
            seeded = False
            for seed in self._seed_candidates(f):
                self._set("model", detail=f"Mövcud nüsxə yoxlanılır: {dest.name}")
                if sha256_file(seed, self.cancel_flag) == f["sha256"]:
                    tmp = dest.with_suffix(dest.suffix + ".part")
                    tmp.unlink(missing_ok=True)
                    try:
                        os.link(seed, tmp)
                    except OSError:
                        shutil.copyfile(seed, tmp)
                    os.replace(tmp, dest)
                    dest.with_suffix(dest.suffix + ".ok").write_text(f["sha256"])
                    seeded = True
                    break
            if seeded:
                done_bytes += f["size"]
                with self.lock:
                    self.bytes_done = done_bytes
                continue

            def progress(n, base=done_bytes):
                now = time.time()
                window.append((now, base + n))
                while window and now - window[0][0] > 6:
                    window.pop(0)
                speed = (window[-1][1] - window[0][1]) / max(window[-1][0] - window[0][0], 0.5) if len(window) > 1 else 0
                with self.lock:
                    self.bytes_done = base + n
                    self.speed = speed
                    self.steps["model"]["progress"] = (base + n) / self.bytes_total
                    self.steps["model"]["detail"] = (f"{(base + n) / 1e9:.2f} / {self.bytes_total / 1e9:.2f} GB"
                                                     + (f" · {speed / 2**20:.1f} MB/s" if speed else ""))
            url = f"https://huggingface.co/{f['repo']}/resolve/{f['rev']}/{f['path']}"
            download(url, dest, f["size"], f["sha256"], progress, self.cancel_flag, self.log)
            dest.with_suffix(dest.suffix + ".ok").write_text(f["sha256"])
            done_bytes += f["size"]
        with self.lock:
            self.bytes_done = done_bytes
        self._set("model", status="done", progress=1.0, detail=f"{self.bytes_total / 1e9:.2f} GB")

    def _step_verify(self):
        self._set("verify", status="running", detail="Fayllar tam yoxlanılır…")
        for f in MANIFEST["model"]["files"]:
            p = model_dir() / f.get("dest", f["path"])
            if not p.exists() or p.stat().st_size != f["size"]:
                raise RuntimeError(f"Model faylı natamamdır: {f['path']}")
        (model_dir() / "ready.json").write_text(json.dumps({"id": _model_signature(),
                                                            "installed": time.strftime("%Y-%m-%d %H:%M:%S")}))
        self._set("verify", status="done", progress=1.0, detail="SHA-256 uyğundur")

    def _step_warmup(self):
        self._set("warmup", status="running", detail="Model yaddaşa yüklənir…")
        if self.warmup:
            self.warmup(lambda detail, p=None: self._set("warmup", detail=detail, **({"progress": p} if p is not None else {})))
        self._set("warmup", status="done", progress=1.0, detail="Hazırdır")


def sha256_file(path: Path, cancel=None) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            if cancel is not None and cancel.is_set():
                raise Cancelled()
            block = fh.read(8 * 2 ** 20)
            if not block:
                return h.hexdigest()
            h.update(block)


def download(url, dest: Path, size: int, sha: str, progress, cancel, log, attempts=8):
    """Resumable HTTPS download to dest (via dest.part), verified by size and SHA-256."""
    part = dest.with_suffix(dest.suffix + ".part")
    headers = {"User-Agent": f"GoyAlmaTTS/{MANIFEST['version']} ({platform.system()})"}
    for attempt in range(1, attempts + 1):
        if cancel.is_set():
            raise Cancelled()
        have = part.stat().st_size if part.exists() else 0
        if have > size:
            part.unlink(); have = 0
        try:
            if have < size:
                req = urllib.request.Request(url, headers=dict(headers, **({"Range": f"bytes={have}-"} if have else {})))
                with urllib.request.urlopen(req, timeout=60) as resp:
                    if have and resp.status != 206:  # server ignored Range: start over
                        have = 0
                    with open(part, "ab" if have else "wb") as out:
                        while True:
                            if cancel.is_set():
                                raise Cancelled()
                            block = resp.read(2 ** 20)
                            if not block:
                                break
                            out.write(block)
                            have += len(block)
                            progress(have)
            if have != size:
                raise IOError(f"natamam yükləmə ({have} / {size})")
            progress(size)
            if sha256_file(part, cancel) != sha:
                part.unlink(missing_ok=True)
                raise IOError("SHA-256 uyğun gəlmədi, fayl yenidən yüklənəcək")
            os.replace(part, dest)
            return
        except Cancelled:
            raise
        except Exception as exc:
            log.write(f"download {url} attempt {attempt}: {exc}\n"); log.flush()
            if attempt == attempts:
                raise RuntimeError(f"Model yüklənmədi ({dest.name}): {exc}")
            for _ in range(min(30, 2 ** attempt)):
                if cancel.is_set():
                    raise Cancelled()
                time.sleep(1)


def friendly_error(exc) -> str:
    text = str(exc)
    low = text.lower()
    if any(k in low for k in ("urlopen error", "name or service", "getaddrinfo", "timed out", "connection")):
        return ("İnternet bağlantısı alınmadı. Bağlantını yoxlayıb «Yenidən cəhd et» düyməsini sıxın — "
                "yükləmə qaldığı yerdən davam edəcək.\n\n" + text)
    if "winerror 126" in low or "c10.dll" in low or "msvcp140" in low:
        return VC_MISSING_MESSAGE + "\n\n" + text
    if "no space" in low or "errno 28" in low:
        return "Diskdə yer qalmadı. Yer boşaldıb yenidən cəhd edin.\n\n" + text
    return text
