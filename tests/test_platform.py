#!/usr/bin/env python3
"""Cross-platform behaviour, simulated: Windows has no SIGHUP, SIGKILL or killpg."""
import asyncio, os, re, signal, subprocess, sys, tempfile, threading, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from testlib import REAL_OPEN_PATH, avd, check, report


def test_paths():
    print("default folders per platform")
    home = tempfile.mkdtemp()
    appdata = tempfile.mkdtemp()
    termux = avd.resolve_paths(True, False, home)
    check("termux downloads", termux[0] == os.path.join(home, "storage", "shared", "download"), termux[0])
    check("termux output dir is the app folder",
          termux[1] == os.path.join(home, "storage", "shared", "download", "Any Video Downloader"), termux[1])
    check("termux config is ~/.config/anyvideodownloader",
          termux[2] == os.path.join(home, ".config", "anyvideodownloader"), termux[2])

    linux = avd.resolve_paths(False, False, home)
    check("linux/macos downloads", linux[0] == os.path.join(home, "Downloads"), linux[0])
    check("linux/macos config", linux[2] == os.path.join(home, ".config", "anyvideodownloader"), linux[2])

    windows = avd.resolve_paths(False, True, home, appdata)
    check("windows downloads", windows[0] == os.path.join(home, "Downloads"), windows[0])
    check("windows output dir", windows[1] == os.path.join(home, "Downloads", "Any Video Downloader"),
          windows[1])
    check("windows config in %APPDATA%", windows[2] == os.path.join(appdata, "anyvideodownloader"),
          windows[2])
    no_appdata = avd.resolve_paths(False, True, home, None)
    check("windows config without %APPDATA% falls back",
          no_appdata[2] == os.path.join(home, "AppData", "Roaming", "anyvideodownloader"), no_appdata[2])

    print("ffmpeg instructions per platform")
    check("termux", avd.ffmpeg_hint(True, False) == "pkg install ffmpeg", avd.ffmpeg_hint(True, False))
    check("windows", "winget" in avd.ffmpeg_hint(False, True), avd.ffmpeg_hint(False, True))
    check("linux/macos", "apt" in avd.ffmpeg_hint(False, False) and "brew" in avd.ffmpeg_hint(False, False),
          avd.ffmpeg_hint(False, False))

    print("this machine")
    check("module paths use the resolver",
          avd.OUT_DIR == (os.environ.get("AVD_OUT_DIR") or
                           avd.resolve_paths(avd.IS_TERMUX, avd.IS_WINDOWS, avd.HOME,
                                              os.environ.get("APPDATA"))[1]), avd.OUT_DIR)


def test_kill_on_windows():
    print("stopping a process the windows way")
    eng = avd.Engine(tempfile.mkdtemp(), 1, 720)
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    job = avd.Job("https://example.com/x")
    job.proc = proc
    errors = []
    old_hook = threading.excepthook
    threading.excepthook = lambda args: errors.append(args.exc_value)
    old_win, old_killpg = avd.IS_WINDOWS, os.killpg
    try:
        avd.IS_WINDOWS = True
        os.killpg = None                      # would raise TypeError if the POSIX path ran
        eng._kill(job)
        t0 = time.time()
        while time.time() - t0 < 6 and proc.poll() is None:
            time.sleep(0.05)
        check("process stopped", proc.poll() is not None, proc.poll())
        check("no POSIX killpg call", not errors, [repr(e) for e in errors])
    finally:
        avd.IS_WINDOWS, os.killpg = old_win, old_killpg
        threading.excepthook = old_hook
        if proc.poll() is None:
            proc.kill()


async def test_signal_guard():
    print("asyncio signal handlers unavailable (windows)")
    import asyncio.unix_events as unix_events
    orig_add = unix_events._UnixSelectorEventLoop.add_signal_handler
    orig_sighup = signal.SIGHUP
    avd.prepare = lambda *a, **k: None
    eng = avd.Engine(tempfile.mkdtemp(), 2, 720)
    eng.ytcmd = ["yt-dlp"]
    app = avd.AVD(eng, avd.Updater(eng, {}), {}, "skip")

    def no_signals(self, *args, **kwargs):
        raise NotImplementedError("Windows")

    unix_events._UnixSelectorEventLoop.add_signal_handler = no_signals
    signal.SIGHUP = None                       # as on Windows: the attribute is missing
    try:
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause(0.3)
            check("app still mounted", app.is_running and app.dash.is_mounted)
            check("dashboard renders", len(app.dash.cards) == 0)
    finally:
        unix_events._UnixSelectorEventLoop.add_signal_handler = orig_add
        signal.SIGHUP = orig_sighup


async def test_open_windows():
    print("opening a finished video")
    avd.prepare = lambda *a, **k: None
    eng = avd.Engine(tempfile.mkdtemp(), 2, 720)
    eng.ytcmd = ["yt-dlp"]
    app = avd.AVD(eng, avd.Updater(eng, {}), {}, "skip")
    path = os.path.join(tempfile.mkdtemp(), "video.mp4")
    open(path, "wb").write(b"x")
    # the UI path: testlib records instead of launching anything
    recorded = []
    real_open, avd.open_path = avd.open_path, lambda p: (recorded.append(p), True)[1]
    try:
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause(0.2)
            (j,), _ = eng.add(["https://youtu.be/x"])
            j.state, j.final_path = "done", path
            app.dash.select(j)
            await pilot.pause(0.2)
            app.dash.action_open()
            await pilot.pause(0.2)
            check("open asks the opener with the final path", recorded == [path], recorded)
            j.final_path = os.path.join(tempfile.mkdtemp(), "gone.mp4")
            app.dash.action_open()
            await pilot.pause(0.1)
            check("missing file is ignored", recorded == [path], recorded)
    finally:
        avd.open_path = real_open

    # the real opener: Windows uses os.startfile, others use the opener program
    calls = []
    had = hasattr(os, "startfile")
    if not had:
        os.startfile = lambda p: calls.append(p)
    try:
        check("open_path succeeds on a file", REAL_OPEN_PATH(path) is True)
        if not had:
            check("windows path calls os.startfile", calls == [path], calls)
    finally:
        if not had:
            del os.startfile
    real_which, avd.shutil.which = avd.shutil.which, lambda name: None
    try:
        check("open_path says False when there is no opener", REAL_OPEN_PATH(path) is False)
    finally:
        avd.shutil.which = real_which


def test_windows_launcher():
    print("AVD.bat launcher")
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "AVD.bat")
    raw = open(path, "rb").read()
    check("bat file is CRLF only", raw.count(b"\n") > 0 and raw.count(b"\n") == raw.count(b"\r\n"),
          (raw.count(b"\n"), raw.count(b"\r\n")))
    try:
        text, ok_ascii = raw.decode("ascii"), True
    except UnicodeDecodeError:
        text, ok_ascii = raw.decode("utf-8", "replace"), False
    check("bat file is plain ASCII", ok_ascii)
    low = text.lower()
    lines = text.split("\r\n")
    labels = {line[1:].split()[0].lower() for line in lines if line.startswith(":")}
    refs = set()
    for line in lines:
        for m in re.finditer(r"\b(?:call|goto)\s+:([A-Za-z0-9_]+)", line, re.I):
            refs.add(m.group(1).lower())
    check("every goto/call target exists", not (refs - labels), sorted(refs - labels))
    depth = 0
    for line in lines:
        if not line.strip().lower().startswith("rem"):
            s = re.sub(r'"[^"]*"', "", line)
            depth += s.count("(") - s.count(")")
    check("parentheses balanced", depth == 0, depth)
    check("checks for the python launcher", "py -3 --version" in low)
    check("checks python.exe on PATH", "where python" in low)
    check("ignores the Microsoft Store placeholder", "\\windowsapps\\python.exe" in low)
    check("tries python versions newest first", "for %%v in (3.14 3.13 3.12 3.11)" in low)
    check("installs python with winget", "winget install --id python.python.%1" in low)
    check("tries per-user first (no admin prompt)", "--scope user" in low)
    check("accepts winget agreements (unattended)", low.count("--accept-source-agreements") >= 1)
    check("finds python installed moments ago (PATH not refreshed)",
          "%localappdata%\\programs\\python\\python3*" in low)
    check("falls back to Chocolatey", "choco install python" in low)
    check("falls back to the download page", "python.org/downloads" in low)
    check("re-checks after installing", low.count("call :find_python") >= 3)
    check("runs the app with the arguments", "%py% app.py %*" in low)


def main():
    test_paths()
    test_windows_launcher()
    test_kill_on_windows()
    asyncio.run(test_signal_guard())
    asyncio.run(test_open_windows())
    return report("platform")


if __name__ == "__main__":
    raise SystemExit(main())
