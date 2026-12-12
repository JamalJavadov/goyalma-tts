"""GöyAlma TTS — Windows launcher (run with pythonw.exe from the install folder).

Starts the local server and opens the interface in a dedicated Microsoft Edge app window
(Edge ships with Windows 10/11; Chrome or the default browser are fallbacks). A second launch
reuses the running instance. The server stops by itself shortly after the window is closed.
  launch.pyw          open the app
  launch.pyw --quit   ask a running instance to quit (used by the installer before updating)
"""
import json
import os
import subprocess
import sys
import urllib.request
from pathlib import Path

APP = Path(__file__).resolve().parent
sys.path.insert(0, str(APP))


def message(text, title="GöyAlma TTS", error=True):
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, text, title, 0x10 if error else 0x40)
    except Exception:
        pass


def running_instance(rt):
    """(port, token) of a live server started earlier, or None."""
    try:
        inst = json.loads((rt.data_dir() / "instance.json").read_text(encoding="utf-8"))
        req = urllib.request.Request(f"http://127.0.0.1:{inst['port']}/api/health",
                                     headers={"X-Token": inst["token"]})
        with urllib.request.urlopen(req, timeout=2) as r:
            if json.loads(r.read()).get("ok"):
                return inst["port"], inst["token"]
    except Exception:
        return None


def find_browser():
    env = os.environ
    roots = [env.get("ProgramFiles(x86)"), env.get("ProgramFiles"), env.get("LOCALAPPDATA")]
    for rel in (r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe",
                r"BraveSoftware\Brave-Browser\Application\brave.exe"):
        for root in filter(None, roots):
            p = Path(root) / rel
            if p.exists():
                return p
    return None


def open_window(rt, port, token):
    url = f"http://127.0.0.1:{port}/?platform=win#{token}"
    browser = find_browser()
    if browser:
        profile = rt.data_dir() / "window"
        subprocess.Popen([str(browser), f"--app={url}", f"--user-data-dir={profile}", "--window-size=1280,860",
                          "--no-first-run", "--no-default-browser-check", "--disable-sync",
                          "--disable-features=Translate,msEdgeSidebarV2,msUndersideButton,EdgeCollections",
                          "--disable-background-mode", "--autoplay-policy=no-user-gesture-required"],
                         creationflags=0x08000000)
    else:
        import webbrowser
        webbrowser.open(url)


def main():
    import setup_runtime as rt
    if "--quit" in sys.argv:
        inst = running_instance(rt)
        if inst:
            req = urllib.request.Request(f"http://127.0.0.1:{inst[0]}/api/quit", data=b"{}", method="POST",
                                         headers={"X-Token": inst[1], "Content-Type": "application/json"})
            try:
                urllib.request.urlopen(req, timeout=3).read()
            except Exception:
                pass
        return
    # one instance at a time
    import ctypes
    ctypes.windll.kernel32.CreateMutexW(None, False, "Local\\GoyAlmaTTS")
    if ctypes.windll.kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
        for _ in range(20):
            inst = running_instance(rt)
            if inst:
                return open_window(rt, *inst)
            import time
            time.sleep(0.5)
        return
    import server
    server.serve("win", heartbeat=True, on_ready=lambda port, token: open_window(rt, port, token))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # pythonw has no console: show what went wrong
        import traceback
        try:
            import setup_runtime as rt
            (rt.logs_dir() / "launcher.log").write_text(traceback.format_exc(), encoding="utf-8")
        except Exception:
            pass
        message(f"GöyAlma TTS açıla bilmədi:\n\n{exc}")
