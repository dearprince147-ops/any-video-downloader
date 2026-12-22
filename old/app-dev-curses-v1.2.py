#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Any Video Downloader (AVD) v1.2  -  multi-link video downloader with a live dashboard.

Built for Termux (works on any Linux with Python 3.8+, yt-dlp and ffmpeg).

  python app.py                      interactive start
  python app.py LINK1 LINK2 LINK3    queue links straight away
  python app.py -n 3                 3 videos at a time
  python app.py -q 480               skip the quality question (360/480/720)
  python app.py --update             force a dependency update now
  python app.py --no-update          skip the automatic yt-dlp update

Dashboard keys
  Up/Down   select a download        Left   pause selected
  Right     resume selected          Space  pause/resume toggle
  a         add link(s)              x      cancel/remove selected (asks first)
  t         retry failed/cancelled   c      clear finished from the list
  + / -     change simultaneous downloads        p / r   pause / resume all
  q         quit (asks first; unfinished downloads are remembered)

Quality: you pick 360p, 480p or 720p each session (h264 + aac preferred). If a site
has nothing that small, the closest available size is used.
Pause = yt-dlp is stopped and the partial file is kept; resume continues from it
(if the server supports it - the dashboard tells you when it does not).
"""

import argparse
import atexit
import collections
import curses
import importlib
import importlib.util
import itertools
import json
import locale
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import unicodedata

APP_NAME = "Any Video Downloader"
SHORT_NAME = "AVD"
VERSION = "1.2"

# ----------------------------------------------------------------------------
# Settings you may want to change
# ----------------------------------------------------------------------------
HOME = os.path.expanduser("~")
OUT_DIR = os.environ.get("AVD_OUT_DIR") or os.path.join(HOME, "storage", "shared", "download")
CONF_DIR = os.environ.get("AVD_HOME") or os.path.join(HOME, ".config", "anyvideodownloader")

FORMAT = "bv*+ba/b"
QUALITIES = (360, 480, 720)
DEFAULT_QUALITY = 720
LEGACY_QUALITY = 1080       # downloads saved by v1.1 finish the way they started

DEFAULT_PARALLEL = 2
MAX_PARALLEL = 8
AUTO_RETRIES = 3            # automatic retries for network-type failures
RETRY_BACKOFF = (5, 15, 30)  # seconds
STALL_TIMEOUT = int(os.environ.get("AVD_STALL_TIMEOUT", "90"))  # no output this long -> restart yt-dlp
UPDATE_EVERY_HOURS = 24     # auto-update yt-dlp at most this often
MIN_FREE_MB = 300           # new downloads are held below this much free space

SETTINGS_PATH = os.path.join(CONF_DIR, "settings.json")
QUEUE_PATH = os.path.join(CONF_DIR, "queue.json")
LOG_PATH = os.path.join(CONF_DIR, "avd.log")

IS_TERMUX = "com.termux" in os.environ.get("PREFIX", "") or bool(os.environ.get("TERMUX_VERSION"))
UTF = "utf" in (getattr(sys.stdout, "encoding", None) or "").lower()
ELL = "…" if UTF else "..."
BAR_FULL, BAR_EMPTY = ("━", "─") if UTF else ("#", "-")
DOT = "·" if UTF else "-"
ARROW_DOWN = "↓" if UTF else "v"
HLINE = "─" if UTF else "-"
OK_MARK = "✓" if UTF else "OK"

RUNNING_STATES = ("starting", "downloading", "processing", "stopping")
UNFINISHED_STATES = RUNNING_STATES + ("queued", "paused", "retrying")


# ----------------------------------------------------------------------------
# Small helpers
# ----------------------------------------------------------------------------
def log(msg):
    try:
        os.makedirs(CONF_DIR, exist_ok=True)
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")
    except OSError:
        pass


def rotate_log():
    try:
        if os.path.getsize(LOG_PATH) > 1_000_000:
            os.replace(LOG_PATH, LOG_PATH + ".old")
    except OSError:
        pass


def load_json(path, default):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def save_json(path, data):
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=1)
        os.replace(tmp, path)
    except OSError as e:
        log(f"save_json failed for {path}: {e}")


def fmt_bytes(n):
    if n is None:
        return "?"
    n = float(n)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if n < 1024 or unit == "TiB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024


def fmt_speed(bps):
    return "--" if not bps else fmt_bytes(bps) + "/s"


def fmt_eta(sec):
    if sec is None or sec < 0 or sec > 99 * 3600:
        return "--:--"
    sec = int(sec)
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def num(s):
    try:
        return float(s)
    except (TypeError, ValueError):
        return None


def _cw(ch):
    if unicodedata.combining(ch):
        return 0
    return 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1


def dw(s):
    return sum(_cw(c) for c in s)


def fit(s, width):
    if width <= 0:
        return ""
    out, used = [], 0
    for ch in s:
        c = _cw(ch)
        if used + c > width:
            break
        out.append(ch)
        used += c
    return "".join(out)


def trunc(s, width):
    if dw(s) <= width:
        return s
    return fit(s, max(0, width - len(ELL))) + ELL


def tail_fit(s, width):
    out, used = [], 0
    for ch in reversed(s):
        c = _cw(ch)
        if used + c > width:
            break
        out.append(ch)
        used += c
    return "".join(reversed(out))


def clean(s, strip=True):
    s = re.sub(r"[\x00-\x1f\x7f-\x9f]+", " ", s or "")
    s = s.strip() if strip else s
    if not UTF:
        s = s.encode("ascii", "replace").decode("ascii")
    return s


def codec_name(vc):
    v = (vc or "").lower()
    for pre, name in (("avc", "h264"), ("h264", "h264"), ("vp09", "vp9"), ("vp9", "vp9"), ("vp8", "vp8"),
                      ("av01", "av1"), ("hvc", "hevc"), ("hev", "hevc")):
        if v.startswith(pre):
            return name
    return ""


def short_url(u):
    return re.sub(r"^https?://(www\.)?", "", u)


def parse_links(text):
    """Split on whitespace; return (valid_urls, rejected_tokens)."""
    text = re.sub(r"\x1b\[20[01]~", "", text or "")
    good, bad = [], []
    for tok in text.split():
        tok = tok.strip("<>\"'()[]{}")
        if not tok:
            continue
        if re.match(r"^https?://[^\s/]+", tok, re.I):
            good.append(tok)
        elif tok.lower().startswith("www."):
            good.append("https://" + tok)
        else:
            bad.append(tok)
    return good, bad


# ----------------------------------------------------------------------------
# Dependencies (install on first run, update when stale)
# ----------------------------------------------------------------------------
def say(msg=""):
    print(msg, flush=True)


def paint(text, code):
    """ANSI colour for the start-up screen (plain text when not a terminal)."""
    return f"\033[{code}m{text}\033[0m" if sys.stdout.isatty() else text


def banner():
    title = f"{SHORT_NAME}  v{VERSION}"
    width = max(len(title), len(APP_NAME)) + 6
    tl, tr, bl, br, h, v = "╭╮╰╯─│" if UTF else "++++-|"
    say()
    say(paint(f"  {tl}{h * width}{tr}", "36"))
    for text, code in ((title, "1;36"), (APP_NAME, "0")):
        say(paint(f"  {v}", "36") + paint(text.center(width), code) + paint(v, "36"))
    say(paint(f"  {bl}{h * width}{br}", "36"))


def run_live(cmd, env=None):
    say("  $ " + " ".join(cmd))
    try:
        return subprocess.run(cmd, env=env).returncode == 0
    except OSError as e:
        say(f"  ! could not run {cmd[0]}: {e}")
        return False


def pkg_install(*pkgs):
    if not IS_TERMUX or not shutil.which("pkg"):
        return False
    env = dict(os.environ, DEBIAN_FRONTEND="noninteractive")
    if run_live(["pkg", "install", "-y", *pkgs], env):
        return True
    say("  Retrying after refreshing package lists...")
    run_live(["pkg", "update", "-y"], env)
    return run_live(["pkg", "install", "-y", *pkgs], env)


def pip_install(*pkgs):
    cmd = [sys.executable, "-m", "pip", "install", "-U", "--disable-pip-version-check", "--no-input",
           "--retries", "2", "--timeout", "20", *pkgs]
    r = None
    for extra in ([], ["--break-system-packages"]):
        try:
            r = subprocess.run(cmd + extra, capture_output=True, text=True)
        except OSError as e:
            say(f"  ! pip could not run: {e}")
            return False
        if r.returncode == 0:
            return True
        if "externally-managed" not in (r.stdout + r.stderr).lower():
            break
    for line in (r.stdout + r.stderr).strip().splitlines()[-6:]:
        say("    " + line)
    return False


def ytdlp_cmd():
    importlib.invalidate_caches()
    if importlib.util.find_spec("yt_dlp"):
        return [sys.executable, "-m", "yt_dlp"]
    exe = shutil.which("yt-dlp")
    return [exe] if exe else None


def ytdlp_version(cmd):
    try:
        r = subprocess.run(cmd + ["--version"], capture_output=True, text=True, timeout=60)
        return r.stdout.strip() if r.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        return None


def ytdlp_supports(cmd, flag):
    try:
        r = subprocess.run(cmd + ["--help"], capture_output=True, text=True, timeout=60)
        return flag in r.stdout
    except (OSError, subprocess.SubprocessError):
        return False


def find_js_runtime():
    """Return the yt-dlp runtime name (deno/node/bun/quickjs) that is installed, or None."""
    for exe, name in (("deno", "deno"), ("node", "node"), ("bun", "bun"), ("qjs", "quickjs")):
        if shutil.which(exe):
            return name
    return None


def install_ytdlp():
    say("  (this can take a few minutes on first run)")
    if pip_install("yt-dlp[default]"):
        return True
    say("  Full install failed - retrying with the core package...")
    if pip_install("yt-dlp"):
        pip_install("yt-dlp-ejs")  # best effort: YouTube challenge solver
        return True
    if IS_TERMUX:
        say("  pip failed - trying Termux's own package...")
        return pkg_install("yt-dlp")
    return False


def installed_version():
    """yt-dlp version read from package metadata - no subprocess, so it is instant."""
    try:
        from importlib import metadata
        importlib.invalidate_caches()
        return metadata.version("yt-dlp")
    except Exception:
        return None


def js_flags(cmd, settings):
    """--js-runtimes flags; the slow 'yt-dlp --help' probe runs once per yt-dlp version."""
    js = find_js_runtime()
    if not js or js == "deno":
        return []
    key = f"{installed_version() or shutil.which('yt-dlp')}|{js}"
    cache = settings.get("js_probe")
    if not isinstance(cache, dict) or cache.get("key") != key:
        cache = {"key": key, "ok": ytdlp_supports(cmd, "--js-runtimes")}
        settings["js_probe"] = cache
    return ["--js-runtimes", js] if cache.get("ok") else []


def ensure_dependencies(update_mode, settings):
    """update_mode: 'auto' | 'force' | 'skip'. Exits if something essential is missing.

    Returns (yt-dlp command, update_in_background). Silent when everything is fine."""
    if sys.version_info < (3, 8):
        sys.exit("Python 3.8+ is required.")

    def need_pip():
        if importlib.util.find_spec("pip") is None:
            say("• pip missing - installing")
            pkg_install("python-pip")

    # ffmpeg (needed to merge video + audio)
    if not shutil.which("ffmpeg"):
        say("• ffmpeg missing - installing")
        pkg_install("ffmpeg")
        if not shutil.which("ffmpeg"):
            sys.exit("ffmpeg is required to merge video and audio. Install it"
                     + (": pkg install ffmpeg" if IS_TERMUX else " with your package manager."))

    # JavaScript runtime (YouTube needs one)
    if not find_js_runtime():
        say("• JS runtime (node) missing - installing (YouTube needs it)")
        pkg_install("nodejs")
        if not find_js_runtime():
            say("  ! No JavaScript runtime found: YouTube may fail, other sites are fine.")

    # yt-dlp: only a missing install or --update blocks; the daily update runs later
    stale = time.time() - float(settings.get("last_update", 0)) > UPDATE_EVERY_HOURS * 3600
    cmd = ytdlp_cmd()
    background = False
    if cmd is None:
        say("• yt-dlp missing - installing")
        need_pip()
        if not install_ytdlp() or ytdlp_cmd() is None:
            sys.exit("Could not install yt-dlp. Check your internet connection and run again.")
        settings["last_update"] = time.time()
    elif update_mode == "force":
        say("• yt-dlp ........ updating")
        need_pip()
        if install_ytdlp():
            settings["last_update"] = time.time()
        else:
            say("  ! Update failed (offline?). Continuing with the installed version.")
    elif update_mode == "auto" and stale:
        background = True
    cmd = ytdlp_cmd()
    if importlib.util.find_spec("yt_dlp_ejs") is None and find_js_runtime():
        say("  ! yt-dlp-ejs not installed: YouTube may fail. Fix: python -m pip install -U 'yt-dlp[default]'")
    return cmd, background


def background_update(engine, settings):
    """Daily yt-dlp update while the dashboard is already open. New downloads wait for it."""
    cmd = [sys.executable, "-m", "pip", "install", "-U", "--disable-pip-version-check", "--no-input",
           "--retries", "1", "--timeout", "15", "yt-dlp[default]"]
    ok, out = False, ""
    try:
        for extra in ([], ["--break-system-packages"]):
            r = subprocess.run(cmd + extra, capture_output=True, text=True, timeout=240,
                               stdin=subprocess.DEVNULL, start_new_session=True)
            ok, out = r.returncode == 0, r.stdout + r.stderr
            if ok or "externally-managed" not in out.lower():
                break
        engine.ytcmd = ytdlp_cmd() or engine.ytcmd
        engine.extra_flags = js_flags(engine.ytcmd, settings)
        if ok:
            settings["last_update"] = time.time()
            engine.event("yt-dlp is up to date", "good")
        else:
            log("background update failed: " + out[-600:])
            engine.event("yt-dlp update failed - using installed version", "warn")
    except Exception as ex:
        log(f"background update error: {ex!r}")
        engine.event("yt-dlp update failed - using installed version", "warn")
    finally:
        engine.updating = False


def ensure_storage(out_dir):
    shared = os.path.join(HOME, "storage", "shared")
    if IS_TERMUX and out_dir.startswith(os.path.join(HOME, "storage")) and not os.path.isdir(shared):
        say("Storage access is not set up. Running termux-setup-storage - tap ALLOW on the popup...")
        if shutil.which("termux-setup-storage"):
            subprocess.run(["termux-setup-storage"])
            for _ in range(60):
                if os.path.isdir(shared):
                    break
                time.sleep(0.5)
    try:
        os.makedirs(out_dir, exist_ok=True)
        probe = os.path.join(out_dir, ".avd_write_test")
        with open(probe, "w") as f:
            f.write("ok")
        os.remove(probe)
        return out_dir
    except OSError as e:
        fallback = os.path.join(HOME, "downloads")
        os.makedirs(fallback, exist_ok=True)
        say(f"! Cannot write to {out_dir} ({e}).")
        say(f"  Saving to {fallback} instead.")
        return fallback


def wake_lock(on):
    exe = shutil.which("termux-wake-lock" if on else "termux-wake-unlock")
    if not exe:
        return False
    try:
        return subprocess.run([exe], timeout=10, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


# ----------------------------------------------------------------------------
# Error classification (honest, human-readable reasons)
# ----------------------------------------------------------------------------
UPDATE_HINT = " - try: python app.py --update"
PERMANENT_ERRORS = [
    (r"no space left on device|errno 28", "Out of storage space", False),
    (r"permission denied|errno 13|read-only file system", "Cannot write to the save folder", False),
    (r"unsupported url", "Link not supported (is it a video page?)", False),
    (r"private video|video is private", "Video is private", False),
    (r"video unavailable|not available in your country|blocked it|has been removed|no longer available"
     r"|been terminated|does not exist", "Video unavailable (removed, blocked or region-locked)", False),
    (r"sign in to confirm|not a bot|login required|please log in", "Site asks for sign-in / bot check", True),
    (r"members-only|join this channel|premium", "Members-only / premium video", False),
    (r"age-restricted|confirm your age|inappropriate for some users", "Age-restricted (needs login)", False),
    (r"http error 404", "Not found (HTTP 404)", False),
    (r"http error 403|forbidden", "Access denied (HTTP 403)", True),
    (r"requested format is not available|no video formats found", "No downloadable format found", True),
    (r"unable to extract|nsig|signature extraction|challenge", "Site changed; extractor failed", True),
]
TRANSIENT_RE = re.compile(
    r"timed out|timeout|connection (reset|refused|aborted)|reset by peer|remote end closed|incompleteread"
    r"|eof occurred|ssl|temporary failure|name or service not known|nodename nor servname"
    r"|network is unreachable|no route to host|getaddrinfo|http error (5\d\d|429)|too many requests"
    r"|try again", re.I)


def classify_failure(job, rc):
    errs = [l for l in job.tail if l.startswith("ERROR")]
    text = "\n".join(errs or list(job.tail)).lower()
    raw = (errs[-1] if errs else (job.tail[-1] if job.tail else f"yt-dlp exited with code {rc}"))
    raw = re.sub(r"^ERROR:\s*", "", raw)
    if job.state == "processing":
        return "Merging/finalizing failed (ffmpeg)", raw, False
    for pat, msg, hint in PERMANENT_ERRORS:
        if re.search(pat, text):
            return msg + (UPDATE_HINT if hint else ""), raw, False
    if rc is not None and rc < 0:
        return f"yt-dlp was killed (signal {-rc}); Android may have stopped it", raw, True
    if TRANSIENT_RE.search(text):
        return "Network problem", raw, True
    return trunc(raw, 80), raw, False


# ----------------------------------------------------------------------------
# Job + engine
# ----------------------------------------------------------------------------
class Job:
    _ids = itertools.count(1)

    def __init__(self, url, title=None, res=DEFAULT_QUALITY):
        self.res = res
        self.id = next(Job._ids)
        self.url = url
        self.title = title
        self.state = "queued"
        self.proc = None
        self.intent = None          # pause | cancel | quit | stall
        self.attempt = 0
        self.retry_at = 0.0
        self.error = None           # friendly reason
        self.error_raw = None
        self.note = None
        self.note_t = 0.0
        self.final_path = None
        self.final_size = None
        self.already = False
        self.phase = ""
        self.quality = None
        self.stream_count = 1
        self.tail = collections.deque(maxlen=14)
        self.reset_progress()

    def live_speed(self, now=None):
        """Speed only counts while data is actually flowing (no stale numbers on a stalled job)."""
        return self.speed if (now or time.time()) - self.last_activity < 3 else None

    def reset_progress(self):
        self.kind = None            # video | audio | both | media
        self.downloaded = 0
        self.total = None
        self.total_est = False
        self.frag_i = None
        self.frag_n = None
        self.speed = None
        self.eta = None
        self.samples = collections.deque()
        self.last_activity = time.time()


class Engine:
    def __init__(self, out_dir, parallel, ytcmd, res=DEFAULT_QUALITY, flags=()):
        self.res = res              # quality chosen for this session
        self.updating = False
        self.out_dir = out_dir
        self.parallel = parallel
        self.ytcmd = ytcmd
        self.jobs = []
        self.lock = threading.RLock()
        self.dirty = False
        self.free_bytes = None
        self.low_space = False
        self._space_t = 0.0
        self.extra_flags = list(flags)
        self.events = collections.deque(maxlen=20)   # (text, kind) shown on the status line

    def event(self, text, kind="info"):
        self.events.append((text, kind))

    # ---- queue management -------------------------------------------------
    def add(self, urls, res=None):
        added, dups = [], 0
        with self.lock:
            live = {j.url for j in self.jobs if j.state in UNFINISHED_STATES}
            for u in urls:
                if u in live:
                    dups += 1
                    continue
                j = Job(u, res=res or self.res)
                self.jobs.append(j)
                added.append(j)
                live.add(u)
            self.dirty = True
        return added, dups

    def counts(self):
        c = collections.Counter(j.state for j in self.jobs)
        c["running"] = sum(c[s] for s in RUNNING_STATES)
        return c

    def total_speed(self):
        return sum((j.live_speed() or 0) for j in self.jobs if j.state == "downloading")

    def unfinished(self):
        return [j for j in self.jobs if j.state in UNFINISHED_STATES]

    def save_queue(self):
        with self.lock:
            items = [{"url": j.url, "title": j.title, "res": j.res} for j in self.jobs if j.state in UNFINISHED_STATES]
            self.dirty = False
        save_json(QUEUE_PATH, items)

    # ---- user actions ---------------------------------------------------------
    def pause(self, j):
        with self.lock:
            if j.state in ("starting", "downloading"):
                j.intent = "pause"
                j.state = "stopping"
                self._kill(j)
                return f"Pausing #{j.id}..."
            if j.state in ("queued", "retrying"):
                j.state = "paused"
                self.dirty = True
                return f"Paused #{j.id}"
            if j.state == "processing":
                return "Can't pause while merging/finalizing - it only takes a moment"
            if j.state == "stopping":
                return "Already stopping..."
            return f"#{j.id} is {j.state}; nothing to pause"

    def resume(self, j):
        with self.lock:
            if j.state == "paused":
                j.state = "queued"
                j.attempt = 0
                self.dirty = True
                return f"Resuming #{j.id} (starts when a slot is free)"
            if j.state == "stopping":
                return "Still pausing - try again in a second"
            return f"#{j.id} is {j.state}; nothing to resume"

    def toggle(self, j):
        if j.state in ("paused",):
            return self.resume(j)
        return self.pause(j)

    def cancel(self, j):
        with self.lock:
            if j.state in ("starting", "downloading", "processing"):
                j.intent = "cancel"
                j.state = "stopping"
                self._kill(j)
                return f"Cancelling #{j.id} (partial file is kept)"
            if j.state in ("queued", "paused", "retrying"):
                j.state = "cancelled"
                self.dirty = True
                return f"Cancelled #{j.id}"
            if j.state in ("failed",):
                self.jobs.remove(j)
                self.dirty = True
                return f"Removed #{j.id} from the list"
            return f"#{j.id} is already {j.state}"

    def retry(self, j):
        with self.lock:
            if j.state in ("failed", "cancelled"):
                j.state, j.attempt, j.error, j.error_raw = "queued", 0, None, None
                j.tail.clear()
                self.dirty = True
                return f"Re-queued #{j.id}"
            return "Retry only applies to failed or cancelled downloads"

    def clear_finished(self):
        with self.lock:
            before = len(self.jobs)
            self.jobs = [j for j in self.jobs if j.state not in ("done", "cancelled")]
            return before - len(self.jobs)

    def pause_all(self):
        n = 0
        with self.lock:
            for j in list(self.jobs):
                if j.state in ("starting", "downloading", "queued", "retrying"):
                    self.pause(j)
                    n += 1
        return n

    def resume_all(self):
        n = 0
        with self.lock:
            for j in self.jobs:
                if j.state == "paused":
                    self.resume(j)
                    n += 1
        return n

    # ---- scheduler (called ~10x/sec by the UI) -------------------------------------
    def tick(self):
        now = time.time()
        with self.lock:
            if now - self._space_t > 5:
                self._space_t = now
                try:
                    self.free_bytes = shutil.disk_usage(self.out_dir).free
                    self.low_space = self.free_bytes < MIN_FREE_MB * 1024 * 1024
                except OSError:
                    self.free_bytes, self.low_space = None, False
            for j in self.jobs:
                if j.state == "retrying" and now >= j.retry_at:
                    j.state = "queued"
                if (j.state in ("starting", "downloading") and j.proc and j.intent is None
                        and now - j.last_activity > STALL_TIMEOUT):
                    log(f"#{j.id} stalled {STALL_TIMEOUT}s - restarting")
                    j.intent = "stall"
                    self._kill(j)
            running = sum(1 for j in self.jobs if j.state in RUNNING_STATES)
            if self.low_space or self.updating:
                return
            for j in self.jobs:
                if running >= self.parallel:
                    break
                if j.state == "queued":
                    self._start(j)
                    running += 1

    # ---- process handling ---------------------------------------------------------------
    def build_cmd(self, url, res):
        # the size is part of the name, so a second quality is not mistaken for "already downloaded"
        suffix = "" if res == LEGACY_QUALITY else f" {res}p"
        tmpl = ("download:AVD|%(progress.status)s|%(progress.downloaded_bytes)s|%(progress.total_bytes)s"
                "|%(progress.total_bytes_estimate)s|%(progress.speed)s|%(progress.eta)s"
                "|%(progress.fragment_index)s|%(progress.fragment_count)s|%(info.vcodec)s|%(info.acodec)s"
                "|%(info.height)s|%(info.fps)s|%(info.title)s")
        return (list(self.ytcmd) + [
            "-f", FORMAT, "-S", f"res:{res},fps:60,vcodec:h264,acodec:aac",
            "--merge-output-format", "mp4",
            "--no-playlist", "--newline", "--windows-filenames",
            "--retries", "10", "--fragment-retries", "10", "--socket-timeout", "30",
            "-N", "4",
            "-o", os.path.join(self.out_dir, f"%(title).150B [%(id)s]{suffix}.%(ext)s"),
            "--progress-template", tmpl,
            "--progress-template", "postprocess:AVD|PP|%(progress.status)s|%(progress.postprocessor)s",
        ] + self.extra_flags + ["--", url])

    def _start(self, j):
        j.reset_progress()
        j.intent = None
        j.note = None
        j.tail.clear()
        env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
        try:
            proc = subprocess.Popen(self.build_cmd(j.url, j.res), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    stdin=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace",
                                    bufsize=1, start_new_session=True, env=env)
        except OSError as e:
            j.state, j.error, j.error_raw = "failed", "Could not start yt-dlp", str(e)
            log(f"#{j.id} start failed: {e}")
            self.dirty = True
            return
        j.proc = proc
        j.state = "starting"
        self.dirty = True
        log(f"#{j.id} started: {j.url}")
        threading.Thread(target=self._reader, args=(j, proc), daemon=True).start()

    def _kill(self, j):
        proc = j.proc
        if not proc:
            return

        def run():
            for sig, wait in ((signal.SIGINT, 5), (signal.SIGTERM, 4), (signal.SIGKILL, 3)):
                try:
                    os.killpg(proc.pid, sig)
                except (ProcessLookupError, PermissionError):
                    return
                t0 = time.time()
                while time.time() - t0 < wait:
                    if proc.poll() is not None:
                        return
                    time.sleep(0.1)

        threading.Thread(target=run, daemon=True).start()

    def _reader(self, j, proc):
        try:
            for raw in proc.stdout:
                line = raw.rstrip("\r\n")
                if line:
                    j.last_activity = time.time()
                    self._parse(j, line)
        except Exception as e:  # never let a reader thread die silently
            log(f"#{j.id} reader error: {e!r}")
        rc = proc.wait()
        self._finish(j, rc)

    def _parse(self, j, line):
        if line.startswith("AVD|"):
            p = line.split("|", 13)
            if p[1] == "PP":
                if len(p) > 3 and p[2] == "started":
                    j.state = "processing"
                    name = p[3]
                    j.phase = ("Merging video + audio" if name == "Merger" else
                               "Fixing container" if name.startswith("Fixup") else "Finalizing file")
                return
            if len(p) < 14:
                return
            with self.lock:
                if j.state in ("starting", "downloading"):
                    j.state = "downloading"
                vc, ac = p[9], p[10]
                kind = ("audio" if vc == "none" else "video" if ac == "none"
                        else "both" if vc not in ("NA", "") else "media")
                if kind != j.kind:
                    j.samples.clear()
                j.kind = kind
                dl, tot, est = num(p[2]), num(p[3]), num(p[4])
                j.downloaded = int(dl or 0)
                j.total, j.total_est = (tot, False) if tot else (est, True) if est else (None, False)
                j.frag_i = int(num(p[7])) if num(p[7]) is not None else None
                j.frag_n = int(num(p[8])) if num(p[8]) is not None else None
                title = clean(p[13])
                if title and title != "NA":
                    j.title = title
                h, fps = num(p[11]), num(p[12])
                if h and not j.quality and kind in ("video", "both"):
                    codec = codec_name(vc)
                    j.quality = f"{int(h)}p{int(fps) if fps and fps > 30 else ''}" + (f" {codec}" if codec else "")
                now = time.time()
                if p[1] == "downloading":
                    j.samples.append((now, j.downloaded))
                    while j.samples and now - j.samples[0][0] > 5:
                        j.samples.popleft()
                    t0, b0 = j.samples[0]
                    ys = num(p[5])
                    if now - t0 >= 0.5 and j.downloaded >= b0:
                        j.speed = (j.downloaded - b0) / (now - t0)
                    else:
                        j.speed = ys
                    if j.total and j.speed and j.speed > 0:
                        j.eta = max(0, (j.total - j.downloaded) / j.speed)
                    else:
                        j.eta = num(p[6])
            return

        j.tail.append(line)
        if line.startswith(("ERROR", "WARNING")):
            log(f"#{j.id} {line}")
        m = re.search(r"Downloading \d+ format\(s\): (\S+)", line)
        if m:  # "75+group_aud-audio_1" = two separate streams that get merged
            j.stream_count = max(1, len(m.group(1).split("+")))
        m = re.match(r"\[download\] Destination: (.+)", line)
        if m:
            j.final_path = j.final_path or m.group(1)
            if not re.search(r"\.f[\w-]+\.\w+$", m.group(1)):
                j.final_path = m.group(1)
        m = re.match(r'\[Merger\] Merging formats into "(.+)"', line)
        if m:
            j.final_path = m.group(1)
            j.state, j.phase = "processing", "Merging video + audio"
        m = re.match(r"\[download\] (.+) has already been downloaded", line)
        if m:
            j.already = True
            if not re.search(r"\.f[\w-]+\.\w+$", m.group(1)):
                j.final_path = m.group(1)
        m = re.search(r"Resuming download at byte (\d+)", line)
        if m:
            j.note, j.note_t = f"resumed from {fmt_bytes(int(m.group(1)))}", time.time()
            self.event(f"#{j.id} resumed from {fmt_bytes(int(m.group(1)))} (partial file reused)", "good")
        if "Unable to resume" in line or "unable to resume" in line:
            j.note, j.note_t = "server can't resume: restarting this stream", time.time()
            self.event(f"#{j.id} server can't resume - this stream restarts from 0", "warn")
        m = re.search(r"Retrying \((\d+)/(\d+)\)", line)
        if m:
            j.note, j.note_t = f"connection issue, retrying {m.group(1)}/{m.group(2)}", time.time()
        if line.startswith(("[Fixup", "[MoveFiles]", "[Metadata]", "[FFmpeg")) and j.state != "processing":
            j.state, j.phase = "processing", "Finalizing file"

    def _finish(self, j, rc):
        with self.lock:
            intent, j.intent, j.proc = j.intent, None, None
            j.speed = j.eta = None
            j.samples.clear()
            if rc == 0:
                j.state = "done"
                j.error = None
                if j.final_path and os.path.isfile(j.final_path):
                    j.final_size = os.path.getsize(j.final_path)
                    j.title = j.title or os.path.basename(j.final_path)
                log(f"#{j.id} done: {j.final_path}")
                self.event(f"#{j.id} finished" + (f" ({fmt_bytes(j.final_size)})" if j.final_size else ""), "good")
            elif intent in ("pause", "quit"):
                j.state = "paused"
                log(f"#{j.id} paused/stopped")
            elif intent == "cancel":
                j.state = "cancelled"
                log(f"#{j.id} cancelled")
            elif intent == "stall":
                self._schedule_retry(j, f"No data for {STALL_TIMEOUT}s")
            else:
                friendly, raw, transient = classify_failure(j, rc)
                j.error_raw = raw
                if transient and j.attempt < AUTO_RETRIES:
                    self._schedule_retry(j, friendly)
                else:
                    j.state, j.error = "failed", friendly
                    log(f"#{j.id} FAILED rc={rc}: {friendly} | {raw}")
                    self.event(f"#{j.id} FAILED: {friendly}", "bad")
            self.dirty = True

    def _schedule_retry(self, j, why):
        j.attempt += 1
        if j.attempt > AUTO_RETRIES:
            j.state, j.error = "failed", why + " (gave up after retries)"
            return
        wait = RETRY_BACKOFF[min(j.attempt - 1, len(RETRY_BACKOFF) - 1)]
        j.state, j.retry_at, j.error = "retrying", time.time() + wait, why
        log(f"#{j.id} retry {j.attempt}/{AUTO_RETRIES} in {wait}s ({why})")
        self.event(f"#{j.id} {why} - auto-retry {j.attempt}/{AUTO_RETRIES} in {wait}s", "warn")

    def shutdown(self, timeout=12):
        with self.lock:
            live = [j for j in self.jobs if j.proc]
            for j in live:
                j.intent = "quit"
                self._kill(j)
        t0 = time.time()
        while time.time() - t0 < timeout and any(j.proc for j in self.jobs):
            time.sleep(0.1)
        self.save_queue()


# ----------------------------------------------------------------------------
# Dashboard
# ----------------------------------------------------------------------------
class Dashboard:
    def __init__(self, engine, settings):
        self.e = engine
        self.settings = settings
        self.sel = 0
        self.scroll = 0
        self.mode = "normal"        # normal | input | confirm
        self.buf = ""
        self.confirm = None         # (text, callback)
        self.msg = ("", 0, 0)
        self.running = True
        self.last_save = 0.0

    # --- drawing helpers ---------------------------------------------------------------
    def flash(self, text, color=0, secs=6):
        self.msg = (text, time.time() + secs, color)

    def put(self, y, x, text, attr=0):
        h, w = self.scr.getmaxyx()
        if y < 0 or y >= h or x >= w - 1:
            return
        try:
            self.scr.addstr(y, x, fit(clean(text, strip=False), w - x - 1), attr)
        except curses.error:
            pass

    def init_colors(self):
        self.col = collections.defaultdict(int)
        try:
            if curses.has_colors():
                curses.start_color()
                try:
                    curses.use_default_colors()
                    bg = -1
                except curses.error:
                    bg = curses.COLOR_BLACK
                for i, c in enumerate((curses.COLOR_GREEN, curses.COLOR_YELLOW, curses.COLOR_RED,
                                       curses.COLOR_CYAN, curses.COLOR_MAGENTA), 1):
                    curses.init_pair(i, c, bg)
                curses.init_pair(6, curses.COLOR_BLACK, curses.COLOR_CYAN)
                self.col["head"] = curses.color_pair(6)
                self.col.update(green=curses.color_pair(1), yellow=curses.color_pair(2),
                                red=curses.color_pair(3), cyan=curses.color_pair(4),
                                magenta=curses.color_pair(5))
        except curses.error:
            pass
        self.col["dim"] = curses.A_DIM

    STATE_COLOR = {"downloading": "cyan", "starting": "cyan", "processing": "magenta", "done": "green",
                   "paused": "yellow", "retrying": "yellow", "stopping": "yellow", "failed": "red",
                   "queued": "dim", "cancelled": "dim"}

    ICONS = {"downloading": "↓", "starting": "…", "processing": "*", "done": "✓", "paused": "‖",
             "retrying": "↻", "stopping": "…", "failed": "✗", "queued": "○", "cancelled": "-"}

    def label(self, j, now):
        s = j.state
        if s == "processing":
            return "FINISHING" if "Final" in j.phase or "Fix" in j.phase else "MERGING"
        if s == "stopping":
            return {"pause": "PAUSING", "cancel": "CANCELLING"}.get(j.intent, "STOPPING")
        if s == "retrying":
            return f"RETRY {j.attempt}/{AUTO_RETRIES} in {max(0, int(j.retry_at - now))}s"
        return s.upper()

    @staticmethod
    def stage_text(j):
        kind = {"video": "Video", "audio": "Audio", "both": "Vid+Aud", "media": "File"}.get(j.kind, "Stream")
        if j.stream_count > 1 and j.kind in ("video", "audio"):
            return f"{kind} {2 if j.kind == 'audio' else 1}/{j.stream_count}"
        return kind

    @staticmethod
    def frac(j):
        if j.total and j.total > 0:
            return min(1.0, j.downloaded / j.total), j.total_est
        if j.frag_n and j.frag_i is not None:
            return min(1.0, j.frag_i / j.frag_n), True
        return None, False

    def bar(self, frac, width, now):
        width = max(4, width)
        if frac is None:  # unknown size: moving marker, never pretend a percentage
            pos = int(now * 4) % width
            return BAR_EMPTY * pos + BAR_FULL + BAR_EMPTY * (width - pos - 1) + "  "
        n = int(round(frac * width))
        return BAR_FULL * n + BAR_EMPTY * (width - n) + "  "

    def job_lines(self, j, w, now):
        """Return [(text, attr)] for the 2nd and 3rd lines of a job."""
        c = self.col
        st = j.state
        color = c[self.STATE_COLOR.get(st, "dim")]
        frac, est = self.frac(j)

        def bar_line(f, e, stage, extra=""):
            pct = ("  ---  " if f is None else (f" ~{f * 100:3.0f}% " if e else f"{f * 100:5.1f}% "))
            lead = f"{stage:<11} "
            bw = w - 4 - len(lead) - 2 - len(pct) - len(extra)
            if bw < 8:
                lead = ""
                bw = w - 4 - 2 - len(pct) - len(extra)
            return f"{lead}{self.bar(f, bw, now)}{pct}{extra}"

        if st in ("downloading", "starting") and (j.total or j.frag_n or j.downloaded):
            l2 = (bar_line(frac, est, self.stage_text(j)), color)
            parts = []
            if j.total:
                parts.append(f"{fmt_bytes(j.downloaded)} / {fmt_bytes(j.total)}" + (" (est.)" if est else ""))
            else:
                parts.append(f"{fmt_bytes(j.downloaded)} (size unknown)")
            if j.frag_n and not j.total:
                parts.append(f"frag {j.frag_i}/{j.frag_n}")
            spd = j.live_speed(now)
            parts += [f"{ARROW_DOWN} {fmt_speed(spd)}", f"ETA {fmt_eta(j.eta if spd else None)}"]
            if j.note and now - j.note_t < 12:
                parts.append(j.note)
            parts.append(j.quality or f"max {j.res}p")
            idle = now - j.last_activity
            if idle > 10:
                return [l2, (f"No data for {int(idle)}s - restarts at {STALL_TIMEOUT}s",
                             c["yellow"])]
            line, room = "", w - 5
            for part in parts:  # keep whole items only, most important first
                cand = f"{line}  {part}" if line else part
                if dw(cand) > room:
                    break
                line = cand
            return [l2, (line or trunc(parts[0], room), 0)]
        if st == "starting":
            return [("Contacting site and picking best format...", color), (short_url(j.url), c["dim"])]
        if st == "queued":
            why = ("Held: low storage space" if self.e.low_space else
                   "Waiting for yt-dlp update..." if self.e.updating else "Waiting for a free slot")
            return [(why, c["red"] if self.e.low_space else c["dim"]), (short_url(j.url), c["dim"])]
        if st == "paused":
            if frac is not None:
                txt = f"Paused at {'~' if est else ''}{frac * 100:.0f}% of {self.stage_text(j)} - partial file kept"
            else:
                txt = "Paused before the download started"
            return [(txt, color), ("Press Right (or Space) to resume", c["dim"])]
        if st == "retrying":
            return [(j.error or "Network problem", color), (j.error_raw or short_url(j.url), c["dim"])]
        if st == "processing":
            return [(f"{j.phase} - no % available, usually takes seconds", color), (short_url(j.url), c["dim"])]
        if st == "stopping":
            return [("Stopping yt-dlp (partial file is kept)...", color), (short_url(j.url), c["dim"])]
        if st == "done":
            top = bar_line(1.0, False, "Complete", f"{OK_MARK} {fmt_bytes(j.final_size)}" if j.final_size else "")
            if j.already:
                top = "Already in your folder - nothing to download" + (f" ({fmt_bytes(j.final_size)})" if j.final_size else "")
            where = os.path.basename(j.final_path) if j.final_path else "(file name not reported by yt-dlp)"
            return [(top, color), (where, c["dim"])]
        if st == "failed":
            return [(j.error or "Failed", color), (j.error_raw or short_url(j.url), c["dim"])]
        if st == "cancelled":
            return [("Cancelled - partial file kept. Press t to queue it again", color), (short_url(j.url), c["dim"])]
        return [("", 0), ("", 0)]

    def draw_job(self, y, j, selected, w, now):
        label = self.label(j, now)
        title = j.title or short_url(j.url)
        mark = ("▶" if UTF else ">") if selected else " "
        icon = self.ICONS.get(j.state, " ") if UTF else " "
        line1 = f"{mark}{j.id:>2} {icon} {label} {DOT} {title}"
        attr = self.col[self.STATE_COLOR.get(j.state, "dim")]
        if selected:
            attr |= curses.A_REVERSE | curses.A_BOLD
        line1 = trunc(clean(line1, strip=False), w - 2)
        self.put(y, 0, line1 + " " * max(0, w - 2 - dw(line1)), attr)
        for k, (text, a) in enumerate(self.job_lines(j, w, now)):
            self.put(y + 1 + k, 2, trunc(text, w - 4), a)

    def help_lines(self, w):
        items = [f"{'↑↓' if UTF else 'Up/Dn'} select", f"{'←' if UTF else 'Left'} pause",
                 f"{'→' if UTF else 'Right'} resume", "a add", "x cancel", "t retry", "c clear done",
                 "+/- slots", "p/r all", "q quit"]
        lines, cur = [], ""
        for it in items:
            if cur and dw(cur) + 2 + dw(it) > w - 2:
                lines.append(cur)
                cur = it
            else:
                cur = f"{cur}  {it}" if cur else it
        lines.append(cur)
        return lines[:3]

    def draw(self):
        s = self.scr
        s.erase()
        h, w = s.getmaxyx()
        now = time.time()
        c = self.col
        if h < 9 or w < 28:
            self.put(0, 0, "Window too small - enlarge or rotate", c["yellow"])
            s.refresh()
            return
        with self.e.lock:
            jobs = list(self.e.jobs)
            cnt = self.e.counts()
        spd = self.e.total_speed()
        head = c["head"] | curses.A_BOLD if c["head"] else curses.A_REVERSE | curses.A_BOLD
        sp = f"{ARROW_DOWN} {fmt_speed(spd)} "
        left = f" {SHORT_NAME} {DOT} {self.e.res}p"
        if dw(f" {APP_NAME} {DOT} {self.e.res}p") + dw(sp) + 2 < w:
            left = f" {APP_NAME} {DOT} {self.e.res}p"
        self.put(0, 0, left + " " * max(1, w - 1 - dw(left) - dw(sp)) + sp, head)
        r, q, pz, dn, fl, sl = cnt["running"], cnt["queued"] + cnt["retrying"], cnt["paused"], cnt["done"], cnt["failed"], self.e.parallel
        for cand in (f"Slots {sl}  Run {r}  Wait {q}  Pause {pz}  Done {dn}  Fail {fl}",
                     f"Run {r}/{sl}  Wait {q}  Pause {pz}  Done {dn}  Fail {fl}",
                     f"R{r}/{sl} W{q} P{pz} D{dn} F{fl}"):
            if dw(cand) <= w - 2:
                break
        self.put(1, 0, cand)
        if self.e.low_space:
            self.put(2, 0, f"LOW STORAGE: {fmt_bytes(self.e.free_bytes)} free - new downloads on hold", c["red"] | curses.A_BOLD)
        else:
            self.put(2, 0, "Save to: " + tail_fit(self.e.out_dir, w - 12), c["dim"])
        hl = self.help_lines(w)
        nf = len(hl)
        body_top, body_h = 4, h - nf - 6
        vis = max(1, body_h // 3)
        if jobs:
            self.sel = max(0, min(self.sel, len(jobs) - 1))
            self.scroll = max(0, min(self.scroll, max(0, len(jobs) - vis)))
            if self.sel < self.scroll:
                self.scroll = self.sel
            elif self.sel >= self.scroll + vis:
                self.scroll = self.sel - vis + 1
        rng = f" {self.scroll + 1}-{min(len(jobs), self.scroll + vis)} of {len(jobs)} " if len(jobs) > vis else ""
        self.put(3, 0, HLINE * (w - 1))
        if rng:
            self.put(3, max(0, w - 2 - len(rng)), rng, c["dim"])
        if not jobs:
            self.put(body_top + 1, 2, "No downloads yet.", c["dim"])
            self.put(body_top + 2, 2, "Press  a  and paste one or more links.", c["dim"])
        for i in range(self.scroll, min(len(jobs), self.scroll + vis)):
            self.draw_job(body_top + (i - self.scroll) * 3, jobs[i], i == self.sel, w, now)

        self.put(h - nf - 2, 0, HLINE * (w - 1))
        my = h - nf - 1  # message / prompt line
        if self.mode == "input":
            prefix = "Link(s) > "
            self.put(my, 0, prefix + tail_fit(self.buf, w - len(prefix) - 3) + "_", curses.A_BOLD)
            hl = ["Paste links separated by spaces", "Enter = add   Esc = cancel"]
        elif self.mode == "confirm":
            self.put(my, 0, self.confirm[0] + "  (y/n)", c["yellow"] | curses.A_BOLD)
        else:
            text, until, col = self.msg
            if text and now < until:
                self.put(my, 0, text, col)
            elif jobs and not self.e.unfinished():
                bad = cnt["failed"]
                self.put(my, 0, f"{OK_MARK} All finished" + (f", {bad} failed (t = retry)" if bad else "")
                         + " | a add, q quit", c["red"] if bad else c["green"])
        for k, line in enumerate(hl):
            self.put(h - len(hl) + k, 0, line, c["dim"])
        s.refresh()

    # --- input -------------------------------------------------------------------------------
    def selected(self):
        with self.e.lock:
            if 0 <= self.sel < len(self.e.jobs):
                return self.e.jobs[self.sel]
        return None

    def ask(self, text, cb):
        self.mode, self.confirm = "confirm", (text, cb)

    def submit_links(self):
        good, bad = parse_links(self.buf)
        added, dups = self.e.add(good)
        parts = []
        if added:
            parts.append(f"Added {len(added)}")
        if dups:
            parts.append(f"{dups} duplicate")
        if bad:
            parts.append(f"{len(bad)} not a link ({trunc(bad[0], 14)})")
        if not parts:
            parts.append("Nothing added")
        self.flash(", ".join(parts), self.col["red"] if bad and not added else self.col["green"], 8)
        self.buf, self.mode = "", "normal"

    def handle_input_key(self, k):
        if isinstance(k, str):
            if k in ("\n", "\r"):
                # a multi-line paste arrives as fast keystrokes: treat that newline as a space
                self.scr.timeout(40)
                try:
                    nxt = self.scr.get_wch()
                    curses.unget_wch(nxt)
                    self.buf += " "
                except curses.error:
                    self.submit_links()
                finally:
                    self.scr.timeout(150)
            elif k == "\x1b":
                self.buf, self.mode = "", "normal"
            elif k in ("\x7f", "\b"):
                self.buf = self.buf[:-1]
            elif k == "\x15":
                self.buf = ""
            elif k == "\t":
                self.buf += " "
            elif k.isprintable():
                self.buf += k
        elif k in (curses.KEY_BACKSPACE, 263):
            self.buf = self.buf[:-1]
        elif k == curses.KEY_ENTER:
            self.submit_links()

    def request_quit(self):
        if self.e.unfinished():
            self.ask("Quit? Unfinished downloads are saved for next run", self.quit_now)
        else:
            self.running = False

    def quit_now(self):
        self.running = False

    def handle_key(self, k):
        e, c = self.e, self.col
        if self.mode == "input":
            return self.handle_input_key(k)
        if self.mode == "confirm":
            cb = self.confirm[1]
            self.mode, self.confirm = "normal", None
            if isinstance(k, str) and k.lower() == "y":
                cb()
            else:
                self.flash("Cancelled - nothing changed", c["dim"], 3)
            return
        j = self.selected()
        n = len(e.jobs)
        if k == curses.KEY_UP:
            self.sel = max(0, self.sel - 1)
        elif k == curses.KEY_DOWN:
            self.sel = min(max(0, n - 1), self.sel + 1)
        elif k == curses.KEY_LEFT and j:
            self.flash(e.pause(j), c["yellow"])
        elif k == curses.KEY_RIGHT and j:
            self.flash(e.resume(j), c["green"])
        elif isinstance(k, str):
            ch = k.lower()
            if ch == " " and j:
                self.flash(e.toggle(j), c["yellow"])
            elif ch == "a":
                self.mode, self.buf = "input", ""
            elif ch == "x" and j:
                if j.state in ("done", "cancelled"):
                    self.flash("Already finished - press c to clear finished items", c["dim"])
                else:
                    q = (f"Remove failed #{j.id} from the list?" if j.state == "failed"
                         else f"Cancel #{j.id}? Partial file stays on disk")
                    self.ask(q,
                             lambda j=j: self.flash(e.cancel(j), c["yellow"]))
            elif ch == "t" and j:
                self.flash(e.retry(j), c["green"])
            elif ch == "c":
                self.flash(f"Cleared {e.clear_finished()} finished item(s) from the list", c["dim"])
            elif ch in ("+", "="):
                e.parallel = min(MAX_PARALLEL, e.parallel + 1)
                self.flash(f"Downloading up to {e.parallel} at a time", c["cyan"])
            elif ch in ("-", "_"):
                e.parallel = max(1, e.parallel - 1)
                self.flash(f"Up to {e.parallel} at a time (running ones finish)", c["cyan"])
            elif ch == "p":
                self.flash(f"Paused {e.pause_all()} download(s)", c["yellow"])
            elif ch == "r":
                self.flash(f"Resumed {e.resume_all()} download(s)", c["green"])
            elif ch == "q":
                self.request_quit()

    # --- main loop -----------------------------------------------------------------------------
    def run(self):
        os.environ.setdefault("ESCDELAY", "25")
        curses.wrapper(self._main)

    def _main(self, scr):
        self.scr = scr
        try:
            curses.curs_set(0)
        except curses.error:
            pass
        self.init_colors()
        scr.keypad(True)
        scr.timeout(150)

        def stop(*_):
            self.running = False
        for sig in (signal.SIGTERM, signal.SIGHUP):
            try:
                signal.signal(sig, stop)
            except (ValueError, OSError):
                pass

        while self.running:
            try:
                self.e.tick()
                while self.e.events:
                    text, kind = self.e.events.popleft()
                    self.flash(text, self.col[{"good": "green", "warn": "yellow", "bad": "red"}.get(kind, "cyan")], 8)
                self.draw()
                try:
                    k = scr.get_wch()
                except curses.error:
                    k = None
                if k is not None and k != curses.KEY_RESIZE:
                    self.handle_key(k)
                if self.e.dirty and time.time() - self.last_save > 1.5:
                    self.last_save = time.time()
                    self.e.save_queue()
            except KeyboardInterrupt:
                if self.mode == "confirm":
                    self.running = False  # second Ctrl-C = really quit
                else:
                    self.mode = "normal"
                    self.request_quit()
            except curses.error as ex:
                log(f"curses error: {ex}")
                time.sleep(0.2)


# ----------------------------------------------------------------------------
# Start-up
# ----------------------------------------------------------------------------
def ask_int(prompt, default, lo, hi):
    while True:
        raw = input(f"{prompt} [{default}]: ").strip()
        if not raw:
            return default
        if raw.isdigit() and lo <= int(raw) <= hi:
            return int(raw)
        print(f"  Please enter a number from {lo} to {hi}.")


def ask_quality(default):
    say()
    say(paint("Video quality for this session", "1"))
    for i, q in enumerate(QUALITIES, 1):
        say(f"  {paint(str(i), '1;36')}  {q}p")
    default = default if default in QUALITIES else DEFAULT_QUALITY
    while True:
        raw = input(f"Choose 1-{len(QUALITIES)} [{default}p]: ").strip().lower().rstrip("p")
        if not raw:
            return default
        if raw.isdigit():
            n = int(raw)
            if n in QUALITIES:
                return n
            if 1 <= n <= len(QUALITIES):
                return QUALITIES[n - 1]
        say("  Enter 1, 2, 3 (or 360, 480, 720).")


def read_links_prompt(prompt):
    """input() that also swallows the extra lines of a multi-line paste."""
    text = input(prompt)
    try:
        import select
        while select.select([sys.stdin], [], [], 0.25)[0]:
            more = sys.stdin.readline()
            if not more:
                break
            text += " " + more
    except (OSError, ValueError, ImportError):
        pass
    return text


def flush_stdin():
    try:
        import termios
        termios.tcflush(sys.stdin.fileno(), termios.TCIFLUSH)
    except Exception:
        pass


def ask_yes(prompt, default=True):
    raw = input(f"{prompt} [{'Y/n' if default else 'y/N'}]: ").strip().lower()
    return default if not raw else raw.startswith("y")


def summary(engine):
    jobs = engine.jobs
    done = [j for j in jobs if j.state == "done"]
    failed = [j for j in jobs if j.state == "failed"]
    left = engine.unfinished()
    say(f"\n{APP_NAME} finished: {len(done)} done, {len(failed)} failed, {len(left)} unfinished.")
    for j in done:
        say(f"  {OK_MARK} {j.final_path or j.title or j.url}")
    for j in failed:
        say(f"  x {j.url}\n      {j.error}")
    if left:
        say(f"  {len(left)} unfinished download(s) are saved - run the app again to continue them.")
    say(f"  Folder: {engine.out_dir}")


def main():
    ap = argparse.ArgumentParser(prog="app.py", description=f"{APP_NAME} v{VERSION}")
    ap.add_argument("links", nargs="*", help="links to queue right away")
    ap.add_argument("-n", "--parallel", type=int, help=f"videos at a time (1-{MAX_PARALLEL})")
    ap.add_argument("-q", "--quality", type=int, choices=QUALITIES, help="video height, skips the question")
    ap.add_argument("-o", "--out", help="save folder (default: %(default)s)", default=OUT_DIR)
    ap.add_argument("--update", action="store_true", help="force a dependency update now")
    ap.add_argument("--no-update", action="store_true", help="skip the automatic yt-dlp update")
    ap.add_argument("--version", action="version", version=f"{APP_NAME} {VERSION}")
    args = ap.parse_args()

    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        sys.exit(f"{APP_NAME} needs an interactive terminal (run it directly in Termux).")
    try:
        locale.setlocale(locale.LC_ALL, "")
    except locale.Error:
        pass
    rotate_log()
    log(f"--- {APP_NAME} {VERSION} started ---")

    banner()
    settings = load_json(SETTINGS_PATH, {})
    if not isinstance(settings, dict):
        settings = {}
    first_run = "last_update" not in settings
    if first_run:
        say("\nFirst run: setting things up.")
    mode = "force" if args.update else "skip" if args.no_update else "auto"
    try:
        ytcmd, update_later = ensure_dependencies(mode, settings)
        out_dir = ensure_storage(args.out)
        if shutil.which("termux-wake-lock"):    # in the background: the call can be slow
            locker = threading.Thread(target=wake_lock, args=(True,), daemon=True)
            locker.start()
            atexit.register(lambda: (locker.join(5), wake_lock(False)))

        res = args.quality or ask_quality(settings.get("quality", DEFAULT_QUALITY))
        settings["quality"] = res
        engine = Engine(out_dir, DEFAULT_PARALLEL, ytcmd, res, js_flags(ytcmd, settings))
        saved = load_json(QUEUE_PATH, [])
        if isinstance(saved, list) and saved:
            say(f"Found {len(saved)} unfinished download(s) from your last session.")
            if ask_yes("Continue them (at their original quality)?"):
                for it in saved:
                    if isinstance(it, dict) and it.get("url"):
                        engine.add([it["url"]], res=it.get("res", LEGACY_QUALITY))
            else:
                save_json(QUEUE_PATH, [])
        if args.parallel:
            engine.parallel = max(1, min(MAX_PARALLEL, args.parallel))
        else:
            engine.parallel = ask_int(f"How many videos at a time? (1-{MAX_PARALLEL})",
                                      int(settings.get("parallel", DEFAULT_PARALLEL)), 1, MAX_PARALLEL)
        settings["parallel"] = engine.parallel
        save_json(SETTINGS_PATH, settings)

        text = " ".join(args.links)
        if not args.links:
            text = read_links_prompt("Paste link(s) separated by spaces (Enter to open the dashboard empty):\n> ")
        good, bad = parse_links(text)
        for b in bad:
            say(f"  skipped (not a link): {b}")
        engine.add(good)
    except (KeyboardInterrupt, EOFError):
        sys.exit("\nCancelled.")

    flush_stdin()  # stray keystrokes must never become dashboard commands
    dash = Dashboard(engine, settings)
    if update_later:
        engine.updating = True
        engine.event("Updating yt-dlp - downloads start right after", "info")
        threading.Thread(target=background_update, args=(engine, settings), daemon=True).start()
    try:
        dash.run()
    finally:
        say("\nStopping downloads (partial files are kept)...")
        engine.shutdown()
        settings["parallel"] = engine.parallel
        save_json(SETTINGS_PATH, settings)
    summary(engine)


if __name__ == "__main__":
    main()
