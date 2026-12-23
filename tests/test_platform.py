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
    check("falls back to the official installer download",
          "invoke-webrequest" in low and "python-3.12.8-amd64.exe" in low)
    check("runs the installer unattended, per-user, with PATH",
          "/quiet installallusers=0 prependpath=1 include_launcher=1" in low)
    check("re-checks python after the installer", low.count("call :find_python") >= 4)
    check("falls back to the download page", "python.org/downloads" in low)
    check("re-checks after installing", low.count("call :find_python") >= 3)
    check("runs the app with the arguments", "%py% app.py %*" in low)

    print("avd command shim")
    check("uses the per-user WindowsApps folder",
          "%localappdata%\\microsoft\\windowsapps" in low and "avd.cmd" in low)
    check("creates the shim folder if missing", 'mkdir "%shim_dir%"' in low)
    check("writes a shim that calls AVD.bat --quiet", low.count('avd.bat" --quiet') >= 2)
    check("the shim is refreshed every run (folder may move)",
          low.count('>>"%shim_dir%\\avd.cmd" echo call') >= 2)
    check("recognises --quiet before launching",
          'if /i "%~1"=="--quiet" goto :run_quiet' in low)
    check("a quiet run gets no extra arguments", ":run_quiet\r\n%py% app.py\r\n" in low)
    quiet_block = text.split("\r\n:run_quiet\r\n", 1)[1].split("\r\n:install_path_entry\r\n", 1)[0]
    check("a quiet run never pauses", "pause" not in quiet_block.lower(), quiet_block)
    check("the first run tells the user about the avd command", 'type "avd"' in low)
    check("does not recreate the shim on a quiet run",
          'if /i "%~1"=="--quiet" exit /b 0' in low)


def test_windows_ffmpeg_install():
    print("windows ffmpeg auto-install")
    import zipfile
    tmp = tempfile.mkdtemp()
    bin_dir = os.path.join(tmp, "bin")
    os.makedirs(bin_dir)
    zip_path = os.path.join(tmp, "ffmpeg.zip")
    with zipfile.ZipFile(zip_path, "w") as z:
        z.writestr("ffmpeg-7.0-essentials_build/bin/ffmpeg.exe", b"MZ ffmpeg")
        z.writestr("ffmpeg-7.0-essentials_build/bin/ffprobe.exe", b"MZ ffprobe")
        z.writestr("ffmpeg-7.0-essentials_build/README.txt", "hi")
    check("archive extraction pulls ffmpeg.exe + ffprobe.exe",
          avd.extract_ffmpeg_zip(zip_path, bin_dir) is True)
    check("ffmpeg.exe written",
          open(os.path.join(bin_dir, "ffmpeg.exe"), "rb").read() == b"MZ ffmpeg")
    check("ffprobe.exe written", os.path.isfile(os.path.join(bin_dir, "ffprobe.exe")))
    check("nothing else written", sorted(os.listdir(bin_dir)) == ["ffmpeg.exe", "ffprobe.exe"],
          os.listdir(bin_dir))
    bad = os.path.join(tmp, "bad.zip")
    open(bad, "wb").write(b"not a zip")
    check("a bad archive is reported, not raised", avd.extract_ffmpeg_zip(bad, bin_dir) is False)
    empty = os.path.join(tmp, "empty.zip")
    with zipfile.ZipFile(empty, "w") as z:
        z.writestr("readme.txt", "nothing")
    check("a zip without ffmpeg.exe is reported", avd.extract_ffmpeg_zip(empty, bin_dir) is False)

    fake_bin = tempfile.mkdtemp()
    log = os.path.join(fake_bin, "winget.log")
    wg = os.path.join(fake_bin, "winget")
    open(wg, "w").write(f'#!/bin/sh\necho "$@" >> "{log}"\nexit 0\n')
    os.chmod(wg, 0o755)
    old_path = os.environ.get("PATH", "")
    try:
        os.environ["PATH"] = fake_bin + os.pathsep + old_path
        check("winget_install succeeds", avd.winget_install("Gyan.FFmpeg") is True)
        args = open(log).read().strip()
        for part in ("install", "--id Gyan.FFmpeg", "--exact", "--source winget", "--silent",
                      "--accept-package-agreements", "--accept-source-agreements"):
            check(f"winget args include {part}", part in args, args)
    finally:
        os.environ["PATH"] = old_path

    old_path = os.environ.get("PATH", "")
    try:
        os.environ["PATH"] = tempfile.mkdtemp()         # no winget here
        check("winget_install is False without winget", avd.winget_install("Gyan.FFmpeg") is False)
    finally:
        os.environ["PATH"] = old_path

    calls = []
    real_install, real_which = avd.install_ffmpeg_windows, avd.shutil.which
    avd.install_ffmpeg_windows = lambda: (calls.append(1), False)[1]
    avd.shutil.which = lambda name: None
    try:
        check("ensure_ffmpeg_windows falls back to the static download",
              avd.ensure_ffmpeg_windows() is False and calls == [1], calls)
    finally:
        avd.install_ffmpeg_windows, avd.shutil.which = real_install, real_which

    old_path = os.environ.get("PATH", "")
    real_bin = avd.local_bin_dir()
    os.makedirs(real_bin, exist_ok=True)
    try:
        os.environ["PATH"] = "/usr/bin"
        avd.add_local_bin_to_path()
        check("the app's bin folder is added to PATH",
              os.environ["PATH"].startswith(real_bin + os.pathsep), os.environ["PATH"])
        avd.add_local_bin_to_path()
        check("added only once", os.environ["PATH"].count(real_bin) == 1, os.environ["PATH"])
    finally:
        os.environ["PATH"] = old_path


def main():
    test_paths()
    test_windows_launcher()
    test_windows_ffmpeg_install()
    test_kill_on_windows()
    asyncio.run(test_signal_guard())
    asyncio.run(test_open_windows())
    return report("platform")


if __name__ == "__main__":
    raise SystemExit(main())
