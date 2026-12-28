#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Any Video Downloader (AVD) v1.9 - full-screen downloader for Termux, Linux, macOS and Windows.

  python app.py [LINK ...]     open the dashboard (optionally with links queued)
  python app.py -q 480 -n 3    quality / downloads at once, for this run
  python app.py -q best        the highest the site has (360..2160 or best)
  python app.py --update       update yt-dlp now
  python app.py --no-update    skip the daily update

In the app: paste a link anywhere or press a, s for settings, ? for all keys.
"""

import argparse, collections, importlib, importlib.util, itertools, json, locale, os, re
import shutil, signal, subprocess, sys, threading, time
from urllib.parse import parse_qs, urlparse

APP_NAME, SHORT_NAME, VERSION = "Any Video Downloader", "AVD", "1.9"
TEXTUAL_SPEC = "textual>=8.2,<9"

IS_WINDOWS = sys.platform.startswith("win")
HOME = os.path.expanduser("~")
IS_TERMUX = "com.termux" in os.environ.get("PREFIX", "") or bool(os.environ.get("TERMUX_VERSION"))
UTF = "utf" in (getattr(sys.stdout, "encoding", None) or "").lower()

def resolve_paths(is_termux, is_windows, home, appdata=None):
    """The default folders for a platform: (downloads, output dir, config dir)."""
    downloads = (os.path.join(home, "storage", "shared", "download") if is_termux
                 else os.path.join(home, "Downloads"))
    out_dir = os.path.join(downloads, APP_FOLDER)
    conf_dir = (os.path.join(appdata or os.path.join(home, "AppData", "Roaming"), "anyvideodownloader")
                if is_windows else os.path.join(home, ".config", "anyvideodownloader"))
    return downloads, out_dir, conf_dir


def ffmpeg_hint(is_termux=IS_TERMUX, is_windows=IS_WINDOWS):
    if is_termux:
        return "pkg install ffmpeg"
    if is_windows:
        return "winget install ffmpeg  (or: choco install ffmpeg)"
    return "install it first, e.g. sudo apt install ffmpeg  /  brew install ffmpeg"


def js_runtime_hint(is_termux=IS_TERMUX, is_windows=IS_WINDOWS):
    if is_termux:
        return "pkg install nodejs"
    if is_windows:
        return "winget install DenoLand.Deno  (or: winget install OpenJS.NodeJS.LTS)"
    return "install deno or nodejs, e.g. sudo apt install nodejs  /  brew install deno"


APP_FOLDER = "Any Video Downloader"
PLAYLISTS_DIR = "Playlists"
MAX_PLAYLIST = 500                              # more than this and the picker gets unusable
UNAVAILABLE_TITLES = {"[private video]", "[deleted video]", "private video", "deleted video",
                       "[unavailable video]", "unavailable video"}
PLAYLIST_PATHS = ("/playlist", "/sets/", "/channel/", "/user/", "/c/", "/@", "/albums", "/album",
                  "/show/", "/series/")
DOWNLOADS, _OUT_DIR, _CONF_DIR = resolve_paths(IS_TERMUX, IS_WINDOWS, HOME, os.environ.get("APPDATA"))
OUT_DIR = os.environ.get("AVD_OUT_DIR") or _OUT_DIR
CONF_DIR = os.environ.get("AVD_HOME") or _CONF_DIR
SETTINGS_PATH = os.path.join(CONF_DIR, "settings.json")
QUEUE_PATH = os.path.join(CONF_DIR, "queue.json")
LOG_PATH = os.path.join(CONF_DIR, "avd.log")


def local_bin_dir():
    return os.path.join(CONF_DIR, "bin")


def add_local_bin_to_path():
    """Put ffmpeg we installed ourselves on this process's PATH."""
    bin_dir = local_bin_dir()
    if os.path.isdir(bin_dir) and bin_dir not in os.environ.get("PATH", "").split(os.pathsep):
        os.environ["PATH"] = bin_dir + os.pathsep + os.environ.get("PATH", "")


def add_winget_links_to_path():
    """winget's shims live in a folder that a running process does not have on PATH yet."""
    links = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.join(HOME, "AppData", "Local"),
                         "Microsoft", "WinGet", "Links")
    if os.path.isdir(links) and links not in os.environ.get("PATH", "").split(os.pathsep):
        os.environ["PATH"] = links + os.pathsep + os.environ.get("PATH", "")


add_local_bin_to_path()
QUALITIES, DEFAULT_QUALITY, LEGACY_QUALITY = (360, 480, 720, 1080, 1440, 2160), 720, 1080
BEST = "best"                                   # no resolution cap: whatever the site has
AUDIO_FORMATS = ("mp3", "wav", "keep")         # mp3/wav convert, keep = no re-encode
AUDIO_BITRATES = (128, 192, 320)
DEFAULT_AUDIO, DEFAULT_BITRATE = "mp3", 192
FORMAT = "bv*+ba/b"
DEFAULT_PARALLEL, MAX_PARALLEL = 2, 8
AUTO_RETRIES, RETRY_BACKOFF = 3, (5, 15, 30)
RATE_LIMIT_BACKOFF = (30, 60, 120)                 # 429s need a longer rest
STALL_TIMEOUT = int(os.environ.get("AVD_STALL_TIMEOUT", "90"))
START_STAGGER = 0.3                               # seconds between starting queued jobs
UPDATE_EVERY_HOURS, MIN_FREE_MB = 24, 300

# YouTube player clients, tried in order across automatic retries. visionos needs no JS
# player challenge; it can't play "made for kids" videos, hence the fallbacks - the
# last attempt leaves yt-dlp's own defaults alone.
YOUTUBE_HOSTS = ("youtube.com", "youtu.be", "youtube-nocookie.com")
YOUTUBE_CLIENTS = ("visionos", "ios_producer", "android,web")
RUNNING_STATES = ("starting", "downloading", "processing", "stopping")
UNFINISHED_STATES = RUNNING_STATES + ("queued", "paused", "retrying")
ALL_STATES = UNFINISHED_STATES + ("done", "failed", "cancelled")

INK, PANEL, RAISED, TRACK = "#15161a", "#1d1f25", "#2a2d36", "#3b3f4a"
TEXT, MUTED, BLUE, GREEN, AMBER, RED = "#e9e6df", "#8a8d98", "#5aa9ff", "#62c98f", "#e9b44c", "#ee6a6e"
BARS = ("#c9c9c9", "#cfc444", "#3fc1c0", "#58bf58", "#c25fc0", "#dd564f", "#4d6ae0")  # video colour bars
LOGO = (" ▄█████▄   ██     ██  ██████▄  ",
        "██     ██  ██     ██  ██    ██ ",
        "█████████  ██     ██  ██    ██ ",
        "██     ██   ▀█▄ ▄█▀   ██    ██ ",
        "██     ██     ▀█▀     ██████▀  ")
_SAVE_LOCK = threading.Lock()


def say(msg=""):
    print(msg, flush=True)


def save_json(path, data):
    with _SAVE_LOCK:
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path + ".tmp", "w", encoding="utf-8") as f:
                json.dump(data, f, indent=1)
            os.replace(path + ".tmp", path)
        except OSError as e:
            log(f"save_json failed for {path}: {e}")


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
        tok = tok.strip("<>\"'()[]{}").rstrip(",;.")
        if not tok:
            continue
        if re.match(r"^https?://[^\s/]+", tok, re.I):
            good.append(tok)
        elif tok.lower().startswith("www."):
            good.append("https://" + tok)
        elif re.match(r"^([\w-]+\.)+[a-z]{2,}/\S+$", tok, re.I):
            good.append("https://" + tok)
        else:
            bad.append(tok)
    return good, bad



def fmt_bytes(n):
    if n is None:
        return "?"
    n = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024


def vtuple(v):
    return tuple(int(x) for x in re.findall(r"\d+", v or ""))


def res_label(res):
    return f"{res}p" if isinstance(res, int) else "Best"


# ---------------------------------------------------------------- dependencies
def run_quiet(cmd, env=None, timeout=900):
    """Run without touching the screen. Returns (ok, output)."""
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=timeout,
                           stdin=subprocess.DEVNULL, start_new_session=True, env=env)
    except (OSError, subprocess.SubprocessError) as e:
        return False, str(e)
    return r.returncode == 0, r.stdout + r.stderr


def pkg_install(*pkgs):
    if not IS_TERMUX or not shutil.which("pkg"):
        return False
    env = dict(os.environ, DEBIAN_FRONTEND="noninteractive")
    ok, out = run_quiet(["pkg", "install", "-y", *pkgs], env)
    if not ok:
        run_quiet(["pkg", "update", "-y"], env)
        ok, out = run_quiet(["pkg", "install", "-y", *pkgs], env)
    if not ok:
        log("pkg failed: " + out[-600:])
    return ok


def pip_install(*pkgs):
    cmd = [sys.executable, "-m", "pip", "install", "-U", "--disable-pip-version-check", "--no-input",
           "--retries", "2", "--timeout", "20", *pkgs]
    ok, out = run_quiet(cmd)
    if not ok and "externally-managed" in out.lower():
        ok, out = run_quiet(cmd + ["--break-system-packages"])
    if not ok and not IS_TERMUX:        # a locked-down system Python: the user folder is always writable
        ok, out = run_quiet(cmd + ["--user"])
    if not ok:
        log("pip failed: " + out[-800:])
    return ok


def install_ytdlp():
    if pip_install("yt-dlp[default]"):
        return True
    if pip_install("yt-dlp"):
        pip_install("yt-dlp-ejs")
        return True
    return pkg_install("yt-dlp")


FFMPEG_WINDOWS_URLS = (
    "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip",
    "https://github.com/BtbN/FFmpeg-Builds/releases/latest/download/ffmpeg-master-latest-win64-gpl.zip",
)


def winget_install(package_id, timeout=900):
    if not shutil.which("winget"):
        return False
    ok, out = run_quiet(["winget", "install", "--id", package_id, "--exact", "--source", "winget",
                          "--accept-package-agreements", "--accept-source-agreements", "--silent"],
                         timeout=timeout)
    if not ok:
        log(f"winget failed for {package_id}: " + out[-600:])
    return ok


def extract_ffmpeg_zip(zip_path, bin_dir):
    """Pull ffmpeg.exe and ffprobe.exe out of a static build archive."""
    import zipfile
    found = False
    try:
        with zipfile.ZipFile(zip_path) as z:
            for name in ("ffmpeg.exe", "ffprobe.exe"):
                hit = next((m for m in z.namelist() if m.lower() == name or m.lower().endswith("/" + name)),
                           None)
                if hit:
                    with z.open(hit) as src, open(os.path.join(bin_dir, name), "wb") as dst:
                        shutil.copyfileobj(src, dst)
                    if name == "ffmpeg.exe":
                        found = True
    except (OSError, zipfile.BadZipFile) as e:
        log(f"ffmpeg extract failed: {e!r}")
        return False
    return found


def install_ffmpeg_windows():
    """Download a static ffmpeg build into the app's bin folder (Windows)."""
    from urllib.request import Request, urlopen
    bin_dir = local_bin_dir()
    os.makedirs(bin_dir, exist_ok=True)
    zip_path = os.path.join(bin_dir, "ffmpeg.zip")
    for url in FFMPEG_WINDOWS_URLS:
        try:
            req = Request(url, headers={"User-Agent": f"AVD/{VERSION}"})
            with urlopen(req, timeout=120) as r, open(zip_path, "wb") as f:
                shutil.copyfileobj(r, f)
        except (OSError, ValueError) as e:
            log(f"ffmpeg download failed ({url}): {e!r}")
            continue
        ok = extract_ffmpeg_zip(zip_path, bin_dir)
        try:
            os.remove(zip_path)
        except OSError:
            pass
        if ok:
            add_local_bin_to_path()
            return shutil.which("ffmpeg") is not None
    return False


def ensure_ffmpeg_windows():
    """winget first, then a static build in the app's own bin folder."""
    if winget_install("Gyan.FFmpeg"):
        add_winget_links_to_path()
        if shutil.which("ffmpeg"):
            return True
    return install_ffmpeg_windows()


def installed_version(name="yt-dlp"):
    try:
        from importlib import metadata
        importlib.invalidate_caches()
        return metadata.version(name)
    except Exception:
        return None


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

def find_js_runtimes():
    """Every JavaScript runtime yt-dlp knows, in yt-dlp's own priority order."""
    return [name for exe, name in (("deno", "deno"), ("node", "node"), ("qjs", "quickjs"),
                                    ("bun", "bun")) if shutil.which(exe)]


def find_js_runtime():
    """Return the yt-dlp runtime name (deno/node/bun/quickjs) that is installed, or None."""
    found = find_js_runtimes()
    return found[0] if found else None


def js_flags(cmd, settings):
    """--js-runtimes / --remote-components flags; the slow 'yt-dlp --help' probe is cached
    per yt-dlp version. deno is yt-dlp's default runtime, so only the others need saying."""
    runtimes = find_js_runtimes()
    key = f"{installed_version() or shutil.which('yt-dlp')}|{','.join(runtimes)}"
    cache = settings.get("js_probe")
    if (not isinstance(cache, dict) or cache.get("key") != key
            or not isinstance(cache.get("flags"), dict)):
        ok, out = run_quiet(list(cmd) + ["--help"], timeout=60)
        cache = {"key": key, "flags": {"--js-runtimes": bool(ok and "--js-runtimes" in out),
                                        "--remote-components": bool(ok and "--remote-components" in out)}}
        settings["js_probe"] = cache
    flags = []
    if cache["flags"].get("--js-runtimes"):
        for name in runtimes:
            if name != "deno":
                flags += ["--js-runtimes", name]
    if cache["flags"].get("--remote-components") and runtimes:
        flags += ["--remote-components", "ejs:github"]
    return flags

def wake_lock(on):
    exe = shutil.which("termux-wake-lock" if on else "termux-wake-unlock")
    if not exe:
        return False
    try:
        return subprocess.run([exe], timeout=10, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False



def probe_codecs(path):
    """(video codec, audio codec) of a finished file; '' when absent or unknown."""
    def one(selector):
        try:
            r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", selector,
                                 "-show_entries", "stream=codec_name", "-of", "csv=p=0", path],
                                capture_output=True, text=True, timeout=60)
            lines = [line.strip() for line in r.stdout.splitlines() if line.strip()]
            return lines[0] if lines else ""
        except (OSError, subprocess.SubprocessError):
            return ""
    return one("v:0"), one("a:0")


def open_path(path):
    """Open a finished file with the system's handler. False when there is none."""
    if hasattr(os, "startfile"):                       # Windows
        os.startfile(path)
        return True
    opener = shutil.which("termux-open") or shutil.which("xdg-open") or shutil.which("open")
    if not opener:
        return False
    subprocess.Popen([opener, path], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                      stderr=subprocess.DEVNULL, start_new_session=True)
    return True


def read_clipboard():
    """Whatever this platform offers to read the clipboard. None when nothing can."""
    for cmd in (("termux-clipboard-get",), ("wl-paste", "-n"),
                ("xclip", "-selection", "clipboard", "-o"), ("xsel", "--clipboard", "--output"),
                ("powershell", "-NoProfile", "-Command", "Get-Clipboard"),
                ("pwsh", "-NoProfile", "-Command", "Get-Clipboard"), ("pbpaste",)):
        if not shutil.which(cmd[0]):
            continue
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=5,
                               stdin=subprocess.DEVNULL)
        except (OSError, subprocess.SubprocessError):
            continue
        if r.returncode == 0 and r.stdout.strip():
            return r.stdout.strip()
    return None


def is_youtube_url(url):
    host = (urlparse(url or "").hostname or "").lower()
    return any(host == h or host.endswith("." + h) for h in YOUTUBE_HOSTS)


def youtube_client_arg(url, attempt):
    """--extractor-args for a YouTube link, rotated across automatic retries."""
    if not is_youtube_url(url) or attempt >= len(YOUTUBE_CLIENTS):
        return []
    return ["--extractor-args", f"youtube:player_client={YOUTUBE_CLIENTS[attempt]}"]


def is_pure_playlist(url):
    """A link that is *only* a list of videos - safe to open the picker without asking."""
    p = urlparse(url.lower())
    path, query = p.path, parse_qs(p.query)
    if re.search(r"/(video|photo|shorts|reel)/[\w-]+", path):   # tiktok.com/@name/video/123
        return False
    if any(h in path for h in PLAYLIST_PATHS):
        return True
    return "list" in query and "v" not in query and p.hostname != "youtu.be"


def safe_name(title):
    """A playlist title that can be a folder name on any platform."""
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", str(title or ""))
    name = re.sub(r"\s+", " ", name).strip(" .")
    return name[:60] or "Playlist"


def is_unavailable(entry):
    return (entry.get("title") or "").strip().lower() in UNAVAILABLE_TITLES


def parse_playlist_json(data, url):
    """(kind, title, [{url, title, id, duration}]) out of yt-dlp's --flat-playlist JSON."""
    if not isinstance(data, dict):
        return "video", "", []
    if data.get("_type") != "playlist":
        single = data.get("webpage_url") or data.get("original_url") or url
        return "video", data.get("title") or "", [{"url": single, "title": data.get("title") or single,
                                                    "id": data.get("id") or "",
                                                    "duration": data.get("duration")}]
    entries = []
    for e in data.get("entries") or []:
        if isinstance(e, str):                      # a bare URL is a valid entry in some dumps
            e = {"url": e}
        if not isinstance(e, dict):
            continue
        link = e.get("url") or e.get("webpage_url")
        if link:
            entries.append({"url": link, "title": e.get("title") or link, "id": e.get("id") or "",
                            "duration": e.get("duration")})
    return "playlist", data.get("title") or data.get("playlist_title") or "", entries


def format_args(res, audio):
    if audio:       # best audio stream, m4a preferred so "keep" gives a file every player opens
        return ["-f", "ba[ext=m4a]/ba/b"]
    # highest resolution up to the chosen one, then higher fps, h264 + aac up to 1080p where they exist
    sort = ["res" if res == BEST else f"res:{res}", "fps",
            *([] if res == BEST or res > 1080 else ["vcodec:h264"]), "acodec:aac"]
    return ["-f", FORMAT, "-S", ",".join(sort)]


def probe_video(url, res, audio, extra=()):
    """(title, seconds, bytes) of what would be downloaded, or None."""
    cmd = ytdlp_cmd()
    if not cmd:
        return None
    ok, out = run_quiet(list(cmd) + format_args(res, audio) + youtube_client_arg(url, 0) + list(extra) + [
        "-J", "--flat-playlist", "--no-playlist", "--no-warnings", "--socket-timeout", "15", "--", url], timeout=45)
    try:
        d = json.JSONDecoder().raw_decode(out[max(0, out.find("{")):])[0]
        if not ok or d.get("_type") == "playlist":
            return None
        sizes = [f.get("filesize") or f.get("filesize_approx") for f in d.get("requested_formats") or [d]]
        return d.get("title") or url, d.get("duration"), sum(sizes) if all(sizes) else None
    except (ValueError, AttributeError, TypeError):
        return None


def probe_playlist(url):
    """(json, error). One flat listing: no formats, no downloads, fast enough to wait for."""
    cmd = ytdlp_cmd()
    if not cmd:
        return None, "yt-dlp isn't ready yet"
    ok, out = run_quiet(list(cmd) + ["--flat-playlist", "--dump-single-json", "--no-warnings",
                                     "--socket-timeout", "20", "--", url], timeout=120)
    if not ok and "{" not in out:
        last = [line for line in out.splitlines() if line.strip()][-1:] or ["failed"]
        return None, clean(last[0].replace("ERROR:", "").strip())[:120]
    start, end = out.find("{"), out.rfind("}")
    try:
        return json.loads(out[start:end + 1]), None
    except ValueError:
        return None, "Couldn't read the playlist listing"


def latest_release(pkg):
    import gzip
    from urllib.request import Request, urlopen
    req = Request(f"https://pypi.org/pypi/{pkg}/json",
                  headers={"Accept-Encoding": "gzip", "User-Agent": f"AVD/{VERSION}"})
    with urlopen(req, timeout=15) as r:
        data = r.read()
        if r.headers.get("Content-Encoding") == "gzip":
            data = gzip.decompress(data)
    return json.loads(data)["info"]["version"]


def ensure_storage(out_dir):
    shared = os.path.join(HOME, "storage", "shared")
    if IS_TERMUX and out_dir.startswith(os.path.join(HOME, "storage")) and not os.path.isdir(shared):
        say("Storage access is needed - tap ALLOW on the popup...")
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
        return out_dir, None
    except OSError as e:
        fallback = os.path.join(HOME, "downloads" if IS_TERMUX else "Downloads")
        os.makedirs(fallback, exist_ok=True)
        return fallback, f"Can't write to {out_dir} ({e.strerror}). Saving to {fallback}"


UPDATE_HINT = " (try updating in settings)"
RATE_LIMIT_RE = re.compile(r"http error 429|too many requests|rate.?limit", re.I)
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
    (r"premieres in|live event will begin", "Not available yet", False),
    (r"copyright", "Blocked for copyright", False),
    (r"ffmpeg not found|ffmpeg is not installed|ffprobe and ffmpeg", "ffmpeg is missing", False),
    (r"http error 404|http error 410", "Not found (HTTP 404)", False),
]
# "the site gave us nothing usable" - on YouTube another player client often fixes it,
# so these are retried with the next client first (see youtube_client_arg).
CLIENT_ERRORS = [
    (r"requested format is not available|no video formats found", "No downloadable format found", True),
    (r"unable to extract|nsig|signature extraction|challenge", "Site changed; extractor failed", True),
    (r"failed to extract any player response|all player responses are invalid", "Site changed; extractor failed", True),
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
    for pat, msg, hint in CLIENT_ERRORS:
        if re.search(pat, text):
            if is_youtube_url(job.url) and job.attempt < len(YOUTUBE_CLIENTS):
                return "Trying another YouTube client", raw, True
            return msg + (UPDATE_HINT if hint else ""), raw, False
    if rc is not None and rc < 0:
        why = "; Android may have stopped it" if IS_TERMUX else ""
        return f"yt-dlp was killed (signal {-rc}){why}", raw, True
    if RATE_LIMIT_RE.search(text):
        return "Rate-limited by the site (lower downloads at once, retry in a few minutes)", raw, True
    if re.search(r"http error 403|forbidden", text):
        # a refused stream link is often stale - a retry gets a fresh extraction
        hint = " (retry later or update yt-dlp in settings)" if job.attempt >= AUTO_RETRIES else ""
        return "Stream link refused (HTTP 403)" + hint, raw, True
    if TRANSIENT_RE.search(text):
        return "Network problem", raw, True
    if is_youtube_url(job.url) and job.attempt < len(YOUTUBE_CLIENTS):
        return "Trying another YouTube client", raw, True          # unknown failure: next client may work
    return raw[:80], raw, False



class Job:
    _ids = itertools.count(1)

    def __init__(self, url, title=None, res=DEFAULT_QUALITY, audio=False, fmt=None, playlist=None):
        self.res = res
        self.audio, self.fmt = audio, fmt
        self.playlist = playlist          # folder name for a playlist batch
        self.pl_index = self.pl_total = None
        self.duration = None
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
    def __init__(self, out_dir, parallel, res):
        self.out_dir, self.parallel, self.res = out_dir, parallel, res
        self.audio_format, self.audio_bitrate = DEFAULT_AUDIO, DEFAULT_BITRATE
        self.compat = False         # re-encode finished videos to H.264/AAC when needed
        self.embed_meta = False    # embed title/metadata/chapters into the file
        self.embed_thumb = False   # embed the thumbnail as cover art
        self.ytcmd, self.extra_flags = None, []
        self.ready, self.hold, self.blocker = False, False, None
        self.status, self.installing = "", False
        self.parked = []            # last session's downloads, not restored yet
        self.jobs = []
        self.lock = threading.RLock()
        self.dirty = False
        self._last_start = 0.0
        self.free_bytes = None
        self.low_space = False
        self._space_t = 0.0
        self.events = collections.deque(maxlen=20)

    @property
    def tmp_dir(self):
        """Hidden working folder beside the download folder: partials live here until a job finishes."""
        return os.environ.get("AVD_TMP_DIR") or os.path.join(
            os.path.dirname(os.path.abspath(self.out_dir)), ".avd-temp")

    def event(self, text, kind="info"):
        self.events.append((text, kind))

    # ---- queue management -------------------------------------------------
    def add(self, urls, res=None, audio=False, fmt=None, playlist=None):
        added, dups = [], 0
        with self.lock:
            live = {(j.url, j.audio) for j in self.jobs if j.state in UNFINISHED_STATES}
            for u in urls:
                if (u, audio) in live:
                    dups += 1
                    continue
                j = Job(u, res=res or self.res, audio=audio,
                        fmt=(fmt or self.audio_format) if audio else None, playlist=playlist)
                self.jobs.append(j)
                added.append(j)
                live.add((u, audio))
            if playlist:
                for n, j in enumerate(added, 1):
                    j.pl_index, j.pl_total = n, len(added)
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
            items = [{"url": j.url, "title": j.title, "res": j.res, "audio": j.audio, "fmt": j.fmt,
                      "playlist": j.playlist}
                     for j in self.jobs if j.state in UNFINISHED_STATES]
            items += self.parked
            self.dirty = False
        save_json(QUEUE_PATH, items)

    def running(self):
        return sum(1 for j in self.jobs if j.state in RUNNING_STATES)

    def restore(self):
        items, self.parked, n = self.parked, [], 0
        for it in items:
            added, _ = self.add([it["url"]], res=it.get("res", LEGACY_QUALITY),
                                audio=bool(it.get("audio")), fmt=it.get("fmt"),
                                playlist=it.get("playlist"))
            if added:
                added[0].title, n = it.get("title"), n + 1
        self.dirty = True
        return n

    # ---- user actions ---------------------------------------------------------
    def pause(self, j):
        with self.lock:
            if j.state in ("starting", "downloading"):
                j.intent, j.state = "pause", "stopping"
                self._kill(j)
            elif j.state in ("queued", "retrying"):
                j.state, self.dirty = "paused", True
            elif j.state == "processing":
                return "Can't pause while finishing. It only takes a moment"

    def resume(self, j):
        with self.lock:
            if j.state == "paused":
                j.state, j.attempt, self.dirty = "queued", 0, True

    def toggle(self, j):
        return self.resume(j) if j.state == "paused" else self.pause(j)

    def cancel(self, j):
        with self.lock:
            if j.state == "processing" and not j.proc:
                return "Converting the finished file, it can't be cancelled now"
            if j.state in ("starting", "downloading", "processing"):
                j.intent, j.state = "cancel", "stopping"
                self._kill(j)
            elif j.state in ("queued", "paused", "retrying"):
                j.state, self.dirty = "cancelled", True
            elif j.state == "failed":
                self.jobs.remove(j)
                self.dirty = True

    def retry(self, j):
        with self.lock:
            if j.state in ("failed", "cancelled"):
                j.state, j.attempt, j.error, j.error_raw = "queued", 0, None, None
                j.tail.clear()
                self.dirty = True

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
            if not self.ready or self.hold or self.low_space:
                return
            for j in self.jobs:
                if running >= self.parallel or now - self._last_start < START_STAGGER:
                    break
                if j.state == "queued":
                    self._start(j)
                    self._last_start = now
                    running += 1

    # ---- process handling ---------------------------------------------------------------
    def job_dir(self, j):
        if j.playlist:
            return os.path.join(self.out_dir, PLAYLISTS_DIR, j.playlist)
        return os.path.join(self.out_dir, "Audio" if j.audio else "Video")

    def build_cmd(self, j):
        # the quality/format is part of the name, so a second one is not mistaken for "already downloaded"
        fmt = j.fmt or DEFAULT_AUDIO
        if j.audio:
            suffix = ""                 # the extension already says what it is
        else:
            suffix = " best" if j.res == BEST else "" if j.res == LEGACY_QUALITY else f" {j.res}p"
        tmpl = ("download:AVD|%(progress.status)s|%(progress.downloaded_bytes)s|%(progress.total_bytes)s"
                "|%(progress.total_bytes_estimate)s|%(progress.speed)s|%(progress.eta)s"
                "|%(progress.fragment_index)s|%(progress.fragment_count)s|%(info.vcodec)s|%(info.acodec)s"
                "|%(info.width)s|%(info.height)s|%(info.fps)s|%(info.duration)s|%(info.title)s")
        cmd = list(self.ytcmd)
        if j.audio:
            cmd += format_args(j.res, True)
            if fmt != "keep":
                cmd += ["-x", "--audio-format", fmt]
                if fmt == "mp3":
                    cmd += ["--audio-quality", f"{self.audio_bitrate}K"]
        else:
            cmd += format_args(j.res, False)
        frags = max(2, min(4, 16 // max(1, self.parallel)))
        extras = []
        if self.embed_meta:
            extras += ["--embed-metadata", "--embed-chapters"]
        if self.embed_thumb:
            extras += ["--convert-thumbnails", "jpg", "--embed-thumbnail"]
        return (cmd + youtube_client_arg(j.url, j.attempt) + [
            "--merge-output-format", "mp4",
            "--no-playlist", "--newline", "--windows-filenames",
            "--retries", "15", "--fragment-retries", "15", "--socket-timeout", "60",
            "--http-chunk-size", "10M", "--buffer-size", "64K",
            "-N", str(frags),
            "-P", f"temp:{self.tmp_dir}", "-P", f"home:{self.job_dir(j)}",
            "-o", f"%(title).150B [%(id)s]{suffix}.%(ext)s",
            "--progress-template", tmpl,
            "--progress-template", "postprocess:AVD|PP|%(progress.status)s|%(progress.postprocessor)s",
        ] + extras + self.extra_flags + ["--", j.url])

    def _start(self, j):
        j.reset_progress()
        j.intent = None
        j.note = None
        j.tail.clear()
        env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
        try:
            os.makedirs(self.job_dir(j), exist_ok=True)
            os.makedirs(self.tmp_dir, exist_ok=True)
            proc = subprocess.Popen(self.build_cmd(j), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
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
            if IS_WINDOWS:          # no killpg/SIGKILL there: taskkill takes the whole tree
                try:
                    subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
                except (OSError, subprocess.SubprocessError):
                    pass
                if proc.poll() is None:
                    try:
                        proc.terminate()
                    except OSError:
                        pass
                return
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
        for raw in proc.stdout:
            line = raw.rstrip("\r\n")
            if line:
                j.last_activity = time.time()
                try:
                    self._parse(j, line)
                except Exception as e:  # keep draining, or the pipe fills and yt-dlp hangs
                    log(f"#{j.id} reader error: {e!r}")
        rc = proc.wait()
        self._finish(j, rc)

    def _parse(self, j, line):
        if line.startswith("AVD|"):
            p = line.split("|", 15)
            if p[1] == "PP":
                if len(p) > 3 and p[2] == "started" and j.downloaded:
                    j.state = "processing"
                    name = p[3]
                    j.phase = ("Merging video + audio" if name == "Merger" else
                               "Fixing container" if name.startswith("Fixup") else "Finalizing file")
                return
            if len(p) < 16:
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
                title = clean(p[15])
                if title and title != "NA":
                    j.title = title
                w, h, fps = num(p[11]), num(p[12]), num(p[13])
                j.duration = num(p[14]) or j.duration
                if h and not j.quality and kind in ("video", "both"):
                    codec = codec_name(vc)
                    side = int(min(x for x in (w, h) if x))     # a 1080x1920 Short is 1080p
                    j.quality = f"{side}p{int(fps) if fps and fps > 30 else ''}" + (f" {codec}" if codec else "")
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
        m = re.match(r"\[ExtractAudio\] Destination: (.+)", line)
        if m:                       # audio-only: the converted file is the one that stays
            j.final_path = m.group(1)
        m = re.match(r"\[download\] (.+) has already been downloaded", line)
        if m:
            j.already = True
            if not re.search(r"\.f[\w-]+\.\w+$", m.group(1)):
                j.final_path = m.group(1)
        m = re.search(r"Resuming download at byte (\d+)", line)
        if m:
            j.note, j.note_t = f"resumed from {fmt_bytes(int(m.group(1)))}", time.time()
        if "Unable to resume" in line or "unable to resume" in line:
            j.note, j.note_t = "server can't resume: restarting this stream", time.time()
            self.event("The server can't resume, so this one restarts from 0", "warn")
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
                j.error = None
                self._settle_output(j)
                if (self.compat and not j.audio and j.final_path and j.final_path.lower().endswith(".mp4")
                        and os.path.isfile(j.final_path)):
                    j.state, j.phase = "processing", "Checking compatibility"
                    self.dirty = True
                    threading.Thread(target=self._compat_then_done, args=(j,), daemon=True).start()
                    return
                self._mark_done(j)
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
                    backoff = (RATE_LIMIT_BACKOFF if RATE_LIMIT_RE.search((raw or "").lower())
                               else RETRY_BACKOFF)
                    self._schedule_retry(j, friendly, backoff)
                else:
                    j.state, j.error = "failed", friendly
                    log(f"#{j.id} FAILED rc={rc}: {friendly} | {raw}")
                    self.event(f"Failed: {friendly}", "bad")
            self.dirty = True

    def _schedule_retry(self, j, why, backoff=None):
        j.attempt += 1
        if j.attempt > AUTO_RETRIES:
            j.state, j.error = "failed", why + " (gave up after retries)"
            return
        waits = backoff or RETRY_BACKOFF
        wait = waits[min(j.attempt - 1, len(waits) - 1)]
        j.state, j.retry_at, j.error = "retrying", time.time() + wait, why
        log(f"#{j.id} retry {j.attempt}/{AUTO_RETRIES} in {wait}s ({why})")

    def _settle_output(self, j):
        """Make j.final_path point at the finished file inside the job's own folder.

        yt-dlp downloads into the temp folder and moves the result to the home path itself;
        if that move did not happen the temp file is moved here instead.
        """
        if not j.final_path:
            return
        dest_dir = self.job_dir(j)
        dest = os.path.join(dest_dir, os.path.basename(j.final_path))
        if os.path.abspath(j.final_path) == os.path.abspath(dest):
            return
        if os.path.isfile(dest):
            j.final_path = dest
        elif os.path.isfile(j.final_path):
            try:
                os.makedirs(dest_dir, exist_ok=True)
                shutil.move(j.final_path, dest)
                j.final_path = dest
                log(f"#{j.id} moved out of temp: {dest}")
            except OSError as e:
                log(f"#{j.id} move from temp failed, keeping temp file: {e}")
        else:
            j.final_path = dest

    def _mark_done(self, j):
        if j.final_path and os.path.isfile(j.final_path):
            j.final_size = os.path.getsize(j.final_path)
            j.title = j.title or os.path.basename(j.final_path)
        log(f"#{j.id} done: {j.final_path}")
        self.event(f"Saved {(j.title or 'video')[:40]}", "good")
        j.state = "done"            # last: anyone who sees 'done' also sees the event

    def _compat_then_done(self, j):
        try:
            self._make_compatible(j)
        except Exception as e:                 # never lose a finished download to this
            log(f"#{j.id} compatibility re-encode error: {e!r}")
        with self.lock:
            self._mark_done(j)
            self.dirty = True

    def _make_compatible(self, j):
        """Re-encode a finished mp4 to H.264/AAC if it isn't (setting)."""
        path = j.final_path
        video, audio = probe_codecs(path)
        video_ok = video in ("", "h264")
        audio_ok = audio in ("", "aac")
        if video_ok and audio_ok:
            return False
        j.phase = "Re-encoding to H.264/AAC"
        tmp = path + ".compat.mp4"
        cmd = ["ffmpeg", "-y", "-i", path,
               "-c:v", "copy" if video_ok else "libx264",
               *([] if video_ok else ["-preset", "fast", "-crf", "20"]),
               "-c:a", "copy" if audio_ok else "aac",
               *([] if audio_ok else ["-b:a", "192k"]),
               "-movflags", "+faststart", tmp]
        ok, out = run_quiet(cmd, timeout=7200)
        if not ok or not os.path.isfile(tmp) or os.path.getsize(tmp) == 0:
            log(f"#{j.id} compat re-encode failed: " + out[-400:])
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except OSError:
                pass
            return False
        os.replace(tmp, path)
        log(f"#{j.id} re-encoded for compatibility (video={video or '?'} audio={audio or '?'})")
        return True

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



# ---------------------------------------------------------------- updates and setup
class Updater:
    """yt-dlp check + install. Installs only while nothing is downloading."""

    def __init__(self, engine, settings):
        self.engine, self.settings = engine, settings
        self.state, self.latest, self.thread = "idle", None, None
        self.current = installed_version()

    def _spawn(self, fn, *args):
        self.thread = threading.Thread(target=fn, args=args, daemon=True)
        self.thread.start()

    def check(self, install=False):
        if self.state not in ("checking", "waiting", "installing"):
            self.state = "checking"
            self._spawn(self._check, install)

    def _check(self, install):
        try:
            self.current = self.current or ytdlp_version(ytdlp_cmd())
            self.latest = latest_release("yt-dlp")
        except Exception as ex:
            log(f"update check failed: {ex!r}")
            self.state = "offline"
            return
        if vtuple(self.latest) > vtuple(self.current):
            self.state = "available"
            if install:
                self.install()
        else:
            self.state = "current"
            self.settings["last_update"] = time.time()
            save_json(SETTINGS_PATH, self.settings)

    def install(self):
        if self.state != "installing":
            self.state = "waiting"
            self.engine.hold = True

    def pump(self):
        if self.state == "waiting" and self.engine.ready and not self.engine.running():
            self.state = "installing"
            self._spawn(self._install)

    def _install(self):
        ok = False
        try:
            ok = install_ytdlp()
            if ok:
                self.engine.ytcmd = ytdlp_cmd() or self.engine.ytcmd
                self.current = installed_version() or ytdlp_version(self.engine.ytcmd)
                self.engine.extra_flags = js_flags(self.engine.ytcmd, self.settings)
                self.settings["last_update"] = time.time()
                save_json(SETTINGS_PATH, self.settings)
        finally:
            self.state = "updated" if ok else "failed"
            self.engine.hold = False
            self.engine.event(f"yt-dlp updated to {self.current}" if ok else
                              "yt-dlp update failed. Using the installed version", "good" if ok else "warn")


def prepare(engine, updater, settings, mode):
    """First-run installs and the daily update, with the dashboard already on screen."""
    def step(text):
        engine.status, engine.installing = text, True
    try:
        if not shutil.which("ffmpeg"):
            if IS_TERMUX:
                step("Installing ffmpeg (first run)…")
                pkg_install("ffmpeg")
            elif IS_WINDOWS:
                step("Installing ffmpeg (first run)…")
                ensure_ffmpeg_windows()
            if not shutil.which("ffmpeg"):
                engine.blocker = f"ffmpeg is missing. Run: {ffmpeg_hint()}"
                return
        if not find_js_runtime():
            if IS_TERMUX:
                step("Installing nodejs for YouTube…")
                pkg_install("nodejs")
            if not find_js_runtime():
                engine.event(f"No JavaScript runtime: YouTube may fail. {js_runtime_hint()}", "warn")
        if ytdlp_cmd() is None:
            step("Installing yt-dlp (first run)…")
            if importlib.util.find_spec("pip") is None:
                pkg_install("python-pip")
            if not install_ytdlp() or ytdlp_cmd() is None:
                engine.blocker = ("Couldn't install yt-dlp. Check your internet and restart" if IS_TERMUX else
                                  "Couldn't install yt-dlp. Run: pip install yt-dlp, then restart")
                return
            updater.current = installed_version()
            settings["last_update"] = time.time()
        engine.ytcmd = ytdlp_cmd()
        engine.extra_flags = js_flags(engine.ytcmd, settings)
        save_json(SETTINGS_PATH, settings)
        engine.ready = True
        stale = time.time() - float(settings.get("last_update", 0)) > UPDATE_EVERY_HOURS * 3600
        if mode == "force":
            updater.install()
        elif mode == "auto" and stale and settings.get("auto_update", True):
            updater.check(install=True)
    except Exception as ex:
        log(f"setup failed: {ex!r}")
        engine.blocker = "Setup failed. Details are in avd.log"
    finally:
        engine.status, engine.installing = "", False


# ---------------------------------------------------------------- instant splash
def splash():
    if not (sys.stdout.isatty() and UTF):
        return
    cols, rows = shutil.get_terminal_size((40, 24))
    art = [[(line, TEXT)] for line in LOGO] + [[]] + [[("▀" * w, c) for w, c in zip((5, 4, 5, 4, 5, 4, 4), BARS)]]
    out = ["\x1b[2J\x1b[H", "\n" * max(0, rows // 2 - 7)]
    for row in art:
        line = "".join(f"\x1b[38;2;{int(c[1:3], 16)};{int(c[3:5], 16)};{int(c[5:], 16)}m{t}" for t, c in row)
        out.append(" " * max(0, (cols - 31) // 2) + line + "\x1b[0m\n")
    sys.stdout.write("".join(out))
    sys.stdout.flush()


def ensure_textual():
    if vtuple(installed_version("textual")) >= (8, 2):
        return
    say("\n  Setting up the interface (first run only)...")
    if importlib.util.find_spec("pip") is None:
        pkg_install("python-pip")
    if not pip_install(TEXTUAL_SPEC):
        sys.exit(f"Could not install Textual. Check your internet, or run: pip install \"{TEXTUAL_SPEC}\"")
    importlib.invalidate_caches()
    if importlib.util.find_spec("textual") is None and not os.environ.get("AVD_REEXEC"):
        os.environ["AVD_REEXEC"] = "1"
        os.execv(sys.executable, [sys.executable] + sys.argv)


def parse_quality(text):
    text = str(text).strip().lower()
    if text in ("best", "max"):
        return BEST
    if text.isdigit() and int(text) in QUALITIES:
        return int(text)
    raise argparse.ArgumentTypeError(f"quality must be one of {', '.join(map(str, QUALITIES))}, or best")


def parse_args():
    ap = argparse.ArgumentParser(prog="app.py", description=f"{APP_NAME} v{VERSION}")
    ap.add_argument("links", nargs="*")
    ap.add_argument("-q", "--quality", type=parse_quality, metavar="{360,480,720,1080,1440,2160,best}")
    ap.add_argument("-n", "--parallel", type=int)
    ap.add_argument("-o", "--out", default=OUT_DIR)
    ap.add_argument("--update", action="store_true")
    ap.add_argument("--no-update", action="store_true")
    ap.add_argument("--version", action="version", version=f"{APP_NAME} {VERSION}")
    return ap.parse_args()


ARGS = None
if __name__ == "__main__":
    ARGS = parse_args()
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        sys.exit(f"{APP_NAME} needs an interactive terminal.")
    if IS_TERMUX:
        os.environ.setdefault("COLORTERM", "truecolor")
    splash()          # something on screen at once, while the interface loads
    ensure_textual()

# ---------------------------------------------------------------- interface
import asyncio                                                              # noqa: E402
from rich.table import Table                                                # noqa: E402
from rich.text import Text                                                  # noqa: E402
from textual.app import App                                                 # noqa: E402
from textual.binding import Binding                                         # noqa: E402
from textual.containers import Horizontal, Vertical, VerticalScroll        # noqa: E402
from textual.screen import ModalScreen, Screen                              # noqa: E402
from textual.theme import Theme                                             # noqa: E402
from textual.widgets import Button, Input, Select, SelectionList, Static          # noqa: E402


def lr(left, right, width):
    """One line: left text (truncated) and right text flush to the edge."""
    left.truncate(max(0, width - right.cell_len - (1 if right.cell_len else 0)), overflow="ellipsis", pad=True)
    if right.cell_len:
        left.append(" ")
        left.append_text(right)
    return left


def bar(frac, width, color):
    width = max(6, width)
    if frac >= 1:
        return Text("━" * width, style=color)
    pos = int(max(0.0, frac) * width)
    t = Text("━" * pos, style=color)
    t.append("●", style=TEXT)
    t.append("─" * (width - pos - 1), style=TRACK)
    return t


def sweep(width, now):
    span = max(5, width - 1)
    k = int(now * 14) % (2 * span)
    pos = k if k < span else 2 * span - k
    t = Text("─" * pos, style=TRACK)
    t.append("━●", style=BLUE)
    t.append("─" * max(0, width - pos - 2), style=TRACK)
    return t


def card_text(j, e, width, now):
    s = j.state
    frac, est = None, False
    if j.total:
        frac, est = min(1.0, j.downloaded / j.total), j.total_est
    elif j.frag_n and j.frag_i is not None:
        frac, est = min(1.0, j.frag_i / j.frag_n), True
    if j.audio:
        quality = "audio" if (j.fmt or DEFAULT_AUDIO) == "keep" else f"audio {j.fmt or DEFAULT_AUDIO}"
    else:
        quality = j.quality or res_label(j.res)
    meta = ([fmt_eta(j.duration)] if j.duration else []) + [quality if width > 50 else quality.split()[0]]
    if j.playlist:
        meta.append(f"▸{j.playlist[:14]}" + (f" {j.pl_index}/{j.pl_total}" if j.pl_total and j.pl_total > 1 else ""))
    top = lr(Text(clean(j.title or short_url(j.url)), style=MUTED if s == "cancelled" else f"bold {TEXT}"),
             Text("  ".join(meta), style=MUTED), width)
    barw = width - 5
    pct = Text("" if frac is None else f"{'~' if est else ''}{int(frac * 100)}%".rjust(4), style=TEXT)

    def progress(color):
        return lr(bar(frac or 0, barw, color), pct, width)

    if s in ("downloading", "starting"):
        mid = progress(BLUE) if frac is not None else sweep(width, now)
        idle = now - j.last_activity
        if s == "starting" and not j.downloaded:
            what = "audio" if j.audio else "stream" if j.res == BEST else f"{j.res}p stream"
            low = Text(f"Finding the best {what}…", style=MUTED)
        elif idle > 10:
            low = Text(f"No data for {int(idle)}s, restarts at {STALL_TIMEOUT}s", style=AMBER)
        elif j.note and now - j.note_t < 8:
            low = Text(j.note[0].upper() + j.note[1:], style=AMBER)
        else:
            spd = j.live_speed(now)
            size = fmt_bytes(j.downloaded)
            if j.total:
                total = ("~" if est else "") + fmt_bytes(j.total)
                size = (size.split()[0] if size[-2:] == total[-2:] else size) + " / " + total
            stage = f"{j.kind.title()}  " if j.stream_count > 1 and j.kind in ("video", "audio") else ""
            speed = f"  {fmt_speed(spd)}" if spd else ""
            for prefix, suffix in ((stage, " left"), ("", " left"), ("", "")):
                left = prefix + size + speed
                right = fmt_eta(j.eta) + suffix if spd and j.eta is not None else ""
                if len(left) + len(right) + 2 <= width:
                    break
            low = lr(Text(left, style=MUTED), Text(right, style=TEXT), width)
    elif s == "processing":
        mid, low = sweep(width, now), Text(f"{j.phase or 'Finishing'}…", style=MUTED)
    elif s == "stopping":
        mid = progress(AMBER)
        low = Text("Cancelling…" if j.intent == "cancel" else "Pausing…", style=AMBER)
    elif s == "paused":
        mid, low = progress(AMBER), Text("Paused. Press → to resume", style=AMBER)
    elif s == "queued":
        mid = Text("─" * width, style=TRACK)
        why = (e.blocker or ("Waiting for setup" if not e.ready else "Waiting for the yt-dlp update" if e.hold
               else "Held: storage is almost full" if e.low_space else "Waiting for a free slot"))
        low = Text(why, style=RED if e.blocker or e.low_space else MUTED)
    elif s == "retrying":
        mid = progress(AMBER)
        low = Text(f"Retry in {max(0, int(j.retry_at - now))}s ({j.attempt}/{AUTO_RETRIES}). {j.error}", style=AMBER)
    elif s == "done":
        mid = lr(bar(1, barw, GREEN), Text("100%", style=GREEN), width)
        size = fmt_bytes(j.final_size) if j.final_size else ""
        low = Text.assemble(("✓ ", GREEN), f"{'Already saved' if j.already else 'Saved'}  {size}")
    elif s == "failed":
        mid = Text(f"✕ {j.error or 'Failed'}", style=RED)
        low = Text("Enter shows details, t tries again", style=MUTED)
    else:
        mid = Text("─" * width, style=TRACK)
        low = Text("Cancelled. t downloads it again", style=MUTED)
    mid.truncate(width, overflow="ellipsis")
    low.truncate(width, overflow="ellipsis")
    return Text("\n").join([top, mid, low])


class JobCard(Static):
    def __init__(self, job):
        super().__init__("", classes="card")
        self.job, self._key = job, None

    def paint(self, engine, now, selected):
        content = card_text(self.job, engine, self.content_size.width or max(20, self.app.size.width - 5), now)
        key = (content.plain, tuple(content.spans))
        if key != self._key:
            self._key = key
            self.update(content)
        for state in ALL_STATES:
            self.set_class(self.job.state == state, f"-{state}")
        self.set_class(selected, "-selected")

    def on_click(self):
        if self.screen.selected is self.job:
            self.screen.action_open()
        else:
            self.screen.select(self.job)


class Hint(Static):
    """A footer key hint that can also be tapped."""

    def __init__(self, action, key="", label=""):
        super().__init__("", classes="hint")
        self.action = action
        self.show_key(action, key, label)

    def show_key(self, action, key, label):
        self.action = action
        self.width_hint = len(key) + len(label) + 3
        self.update(Text.assemble((key, f"bold {BLUE}"), " ", (label, MUTED)))

    async def on_click(self):
        await self.screen.run_action(self.action)


class Welcome(Static):
    def on_click(self):
        self.screen.action_add()


class Restore(Static):
    def on_click(self):
        self.screen.action_restore()


def background(app, work, done):
    """Run slow work on a daemon thread, so quitting never waits for it."""
    def run():
        result = work()
        try:
            if app.is_running:
                app.call_from_thread(done, result)
        except Exception:        # the app closed meanwhile
            pass
    threading.Thread(target=run, daemon=True).start()


class LinkInput(Input):
    def _on_paste(self, event):
        """Keep every line of a multi-line paste (Input keeps only the first)."""
        text = " ".join((event.text or "").split())
        if text:
            start, end = sorted(self.selection)
            if start == end and self.value[:start].strip() and not self.value[:start].endswith(" "):
                text = " " + text
            self.replace(text + " ", start, end)
        event.prevent_default()
        event.stop()


class Modal(ModalScreen):
    def on_click(self, event):
        if event.widget is self:          # tap outside the panel
            self.dismiss(None)


class AddScreen(Modal):
    BINDINGS = [("escape", "dismiss")]

    def __init__(self):
        super().__init__()
        self.audio = False
        self.res, self._timer, self._want, self._cache = None, None, (), {}

    def compose(self):
        self.res = self.app.engine.res
        with VerticalScroll(classes="panel", can_focus=False):
            yield Static("New download", classes="title")
            with Horizontal(id="linkrow"):
                yield LinkInput(placeholder="Video or playlist link")
                yield Button("Paste", id="paste")
            yield Segmented([(False, "  Video  "), (True, "  Audio  ")], False, self._pick)
            yield Select([(f"{q}p", q) for q in QUALITIES] + [("Best available", BEST)],
                         value=self.res, allow_blank=False, id="pickres")
            yield Static("", id="preview")
            yield Static("", id="detected", classes="muted")
            yield Button("Download", id="enter", disabled=True)
            yield Button("", id="playlist")

    def on_mount(self):
        self._refresh()
        self._paste(auto=True)

    def _paste(self, auto=False):
        background(self.app, read_clipboard, lambda text: self._pasted(text, auto))

    def _pasted(self, text, auto):
        if not self.is_mounted:
            return
        field = self.query_one(LinkInput)
        links = parse_links(text)[0]
        if auto and (field.value or not links):
            return
        if not links:
            self.notify("No link in the clipboard" if text else "Clipboard is empty or can't be read",
                        severity="warning")
            return
        have = field.value.split()
        field.value = " ".join(have + [u for u in links if u not in have])
        field.focus()
        if auto:
            field.action_select_all()     # typing or pasting replaces the guess

    def on_paste(self, event):            # paste while a button has focus
        self.query_one(LinkInput)._on_paste(event)

    def _pick(self, value):
        self.audio = value
        self._refresh()

    def on_select_changed(self, event):
        self.res = event.value
        self._refresh()

    def _preview(self, key):
        """Look a single video up once typing has settled."""
        if key == self._want:
            return
        self._want = key
        if self._timer:
            self._timer.stop()
        box = self.query_one("#preview", Static)
        box.display = key is not None
        if key is None:
            return
        if key in self._cache:
            return self._show(key, self._cache[key])
        box.update(Text("Looking up the video…", style=MUTED))
        extra = list(self.app.engine.extra_flags)
        self._timer = self.set_timer(0.8, lambda: background(
            self.app, lambda: probe_video(*key, extra), lambda info: self._show(key, info)))

    def _show(self, key, info):
        if info:
            self._cache[key] = info
        if not self.is_mounted or key != self._want:     # the link or choice changed meanwhile
            return
        box = self.query_one("#preview", Static)
        if not info:
            box.update(Text("No preview. You can still download it", style=MUTED))
            return
        title, secs, size = info
        if key[2] and self.app.engine.audio_format != "keep":    # converted: size differs from the source
            mp3 = self.app.engine.audio_format == "mp3"
            size = secs * self.app.engine.audio_bitrate * 125 if mp3 and secs else None
        facts = ([fmt_eta(secs)] if secs else []) + ([f"about {fmt_bytes(size)}"] if size else [])
        box.update(Text.assemble((clean(title)[:80], f"bold {TEXT}"), ("\n" if facts else "") + "  ".join(facts), style=MUTED))

    def _refresh(self):
        value = self.query_one(LinkInput).value
        links, bad = parse_links(value)
        e = self.app.engine
        main, extra = self.query_one("#enter", Button), self.query_one("#playlist", Button)
        main.disabled = not links
        extra.display = len(links) == 1 and not is_pure_playlist(links[0])
        extra.label = "Choose from its playlist" if links and "list" in parse_qs(urlparse(links[0]).query) else "Open as a list"
        quality = f"audio, {e.audio_format}" if self.audio else res_label(self.res)
        if any(is_pure_playlist(u) for u in links):
            main.label, note = "Choose videos", "Playlist found"
        else:
            main.label = f"Download {len(links)}" if len(links) > 1 else "Download"
            note = (f"{len(links)} link{'s' * (len(links) > 1)}, {quality}" if links
                    else "That doesn't look like a link" if value.strip() else f"Saves as {quality}")
        self.query_one("#detected", Static).update(note)
        self.query_one("#pickres").display = not self.audio
        single = len(links) == 1 and not is_pure_playlist(links[0])
        self._preview((links[0], self.res, self.audio) if single else None)

    def on_input_changed(self, event):
        self._refresh()

    def on_button_pressed(self, event):
        if event.button.id == "paste":
            self._paste()
        else:
            mode = "playlist" if event.button.id == "playlist" else "links"
            self.dismiss((mode, self.query_one(LinkInput).value, self.audio, self.res))

    def on_input_submitted(self, event):
        if parse_links(event.value)[0]:
            self.dismiss(("links", event.value, self.audio, self.res))


class PlaylistScreen(Modal):
    """Pick what to download out of a playlist. One --flat-playlist call fills the list."""
    BINDINGS = [("escape", "dismiss"), Binding("a", "all"), Binding("n", "none")]

    def __init__(self, url, audio=False):
        super().__init__()
        self.url, self.audio = url, audio
        self.kind, self.pl_title, self.entries = "playlist", "", []
        self.checked, self.have, self.shown = set(), set(), []

    def compose(self):
        with Vertical(classes="panel wide"):
            yield Static("Playlist", classes="title")
            yield Static("Reading the list…", id="plstatus", classes="muted")
            yield Input(placeholder="Filter", id="plfilter")
            yield SelectionList(id="pllist")
            with Horizontal(classes="buttons"):
                yield Button("All", id="all")
                yield Button("None", id="none")
                yield Button("Download", id="go", disabled=True)

    def on_click(self, event):
        if self.checked:
            event.prevent_default()       # a stray tap must not throw away the ticks

    def on_mount(self):
        self.query_one("#plfilter").display = False
        self.query_one("#pllist").display = False
        background(self.app, lambda: probe_playlist(self.url), lambda r: self._loaded(*r))

    # ---- loading -----------------------------------------------------------
    def _loaded(self, data, error):
        if not self.is_mounted:                      # dismissed while we were fetching
            return
        status = self.query_one("#plstatus", Static)
        if data is None:
            status.update(Text(error or "Couldn't read that link", style=RED))
            return
        kind, title, entries = parse_playlist_json(data, self.url)
        skipped = 0
        if kind == "playlist":
            usable = [e for e in entries if not is_unavailable(e)]
            skipped = len(entries) - len(usable)
            entries = usable
        if not entries:
            status.update(Text("Every video in here is private or deleted" if skipped
                               else "Nothing to list here", style=RED))
            return
        self.kind, self.entries = kind, entries
        self.pl_title = safe_name(title) if kind == "playlist" else ""
        self.have = self._already_here()
        dropped = max(0, len(self.entries) - MAX_PLAYLIST)
        self.entries = self.entries[:MAX_PLAYLIST]
        self.query_one("#plfilter").display = True
        self.query_one("#pllist").display = True
        self.query_one("#pllist").focus()          # picking first; the filter is one Tab away
        self._build()
        what = f"{self.pl_title} · " if self.pl_title else ""
        more = f" (showing the first {MAX_PLAYLIST} of {MAX_PLAYLIST + dropped})" if dropped else ""
        note = f" · {len(self.have)} already here" if self.have else ""
        gone = f" · {skipped} private/deleted skipped" if skipped else ""
        status.update(Text(f"{what}{len(self.entries)} to choose from{more}{note}{gone}. "
                           "Space picks, a all, n none", style=MUTED))

    def _already_here(self):
        """Ids whose file already sits in the folder this batch will use."""
        if self.kind != "playlist" or not self.pl_title:
            return set()
        try:
            names = os.listdir(os.path.join(self.app.engine.out_dir, PLAYLISTS_DIR, self.pl_title))
        except OSError:
            return set()
        return {found[-1] for found in (re.findall(r"\[([^\]]+)\]", name) for name in names) if found}

    def _build(self):
        query = self.query_one("#plfilter", Input).value.strip().lower()
        rows = []
        for i, e in enumerate(self.entries):
            if query and query not in e["title"].lower():
                continue
            mark = "✓ " if e["id"] in self.have else ""
            dur = f"  {fmt_eta(e['duration'])}" if e.get("duration") else ""
            rows.append((Text(f"{mark}{i + 1}. {clean(e['title'])[:60]}{dur}"), i, i in self.checked))
        self.shown = [i for i in range(len(self.entries))
                        if not query or query in self.entries[i]["title"].lower()]
        lst = self.query_one("#pllist", SelectionList)
        lst.clear_options()
        lst.add_options(rows)
        if rows:
            lst.highlighted = 0          # so space works straight away
        self._count()

    def _count(self):
        button = self.query_one("#go", Button)
        button.disabled = not self.checked
        button.label = f"Download {len(self.checked)}" if self.checked else "Download"

    # ---- picking -----------------------------------------------------------
    def on_selection_list_selected_changed(self, event):
        visible = {int(v) for v in event.selection_list.selected}
        self.checked = (self.checked - set(self.shown)) | visible
        self._count()

    def on_input_changed(self, event):
        if self.entries:
            self._build()

    def action_all(self):
        self.checked |= set(self.shown)
        self._build()

    def action_none(self):
        self.checked -= set(self.shown)
        self._build()

    def on_button_pressed(self, event):
        if event.button.id == "all":
            self.action_all()
        elif event.button.id == "none":
            self.action_none()
        elif event.button.id == "go" and self.checked:
            picked = [(self.entries[i]["url"], self.entries[i]["title"]) for i in sorted(self.checked)]
            self.dismiss((self.kind, self.pl_title, picked, self.audio))


class ConfirmScreen(Modal):
    BINDINGS = [Binding("y", "answer(True)"), Binding("n,escape", "answer(False)"),
                Binding("left,right", "app.focus_next")]

    def __init__(self, question, detail, yes="Yes", quitting=False):
        super().__init__()
        self.question, self.detail, self.yes, self.quitting = question, detail, yes, quitting

    def compose(self):
        with Vertical(classes="panel"):
            yield Static(self.question, classes="title")
            yield Static(Text(self.detail), classes="muted")
            with Horizontal(classes="buttons"):
                yield Button(f"{self.yes}  y", id="yes")
                yield Button("Keep  n", id="no")

    def on_mount(self):
        self.query_one("#no").focus()

    def on_button_pressed(self, event):
        self.dismiss(event.button.id == "yes")

    def action_answer(self, value):
        self.dismiss(value)


class HelpScreen(ModalScreen):
    BINDINGS = [("escape,question_mark,q,enter", "dismiss")]
    KEYS = (("a", "add links, or just paste"), ("↑ ↓", "select"), ("← →", "pause / resume"),
            ("space", "toggle pause"), ("enter", "open, or see why it failed"), ("x", "cancel or remove"),
            ("t", "retry"), ("c", "clear finished"), ("p r", "pause all / resume all"),
            ("u", "restore last session"), ("+ -", "downloads at once"), ("s", "settings"), ("q", "quit"))

    def compose(self):
        table = Table.grid(padding=(0, 2))
        for key, what in self.KEYS:
            table.add_row(Text(key, style=f"bold {BLUE}"), what)
        with VerticalScroll(classes="panel"):
            yield Static("Keys", classes="title")
            yield Static(table)

    def on_click(self):
        self.dismiss()


class Segmented(Static, can_focus=True):
    """A row of choices: left/right or tap."""
    BINDINGS = [Binding("left", "step(-1)"), Binding("right", "step(1)"), Binding("space,enter", "step(1, True)")]

    def __init__(self, choices, value, changed):
        super().__init__("")
        self.choices, self.value, self.changed = choices, value, changed

    def on_mount(self):
        self.paint()

    def paint(self):
        t = Text()
        for value, label in self.choices:
            on = value == self.value
            style = (f"bold {INK} on {BLUE}" if self.has_focus else f"bold {TEXT} on {RAISED}") if on else MUTED
            t.append(f" {label} ", style=style)
        self.update(t)

    on_focus = on_blur = lambda self: self.paint()

    def choose(self, value):
        self.value = value
        self.changed(value)
        self.paint()

    def action_step(self, step, wrap=False):
        values = [v for v, _ in self.choices]
        i = values.index(self.value) + step
        self.choose(values[i % len(values) if wrap else max(0, min(len(values) - 1, i))])

    def on_click(self, event):
        offset = event.get_content_offset(self)
        x = 0
        for value, label in self.choices:
            x += len(label) + 2
            if offset is not None and offset.x < x:
                self.choose(value)
                break


class SettingsScreen(Modal):
    BINDINGS = [Binding("escape,s,q", "dismiss"), Binding("up,k", "app.focus_previous", priority=True),
                Binding("down,j", "app.focus_next", priority=True)]

    def compose(self):
        e, app = self.app.engine, self.app
        with VerticalScroll(classes="panel", can_focus=False):
            yield Static("Settings", classes="title")
            yield Static("Quality for new downloads", classes="label")
            yield Select([(f"{q}p", q) for q in QUALITIES] + [("Best", BEST)],
                         value=e.res, allow_blank=False, id="quality")
            yield Static("Downloads at once", classes="label")
            yield Segmented([(n, str(n)) for n in range(1, MAX_PARALLEL + 1)], e.parallel, app.set_parallel)
            yield Static("Audio-only downloads", classes="label")
            yield Segmented([(f, "original" if f == "keep" else f) for f in AUDIO_FORMATS],
                            e.audio_format, app.set_audio_format)
            yield Segmented([(b, f"{b}k") for b in AUDIO_BITRATES], e.audio_bitrate, app.set_audio_bitrate)
            yield Static("Update yt-dlp automatically", classes="label")
            yield Segmented([(True, "Daily"), (False, "Off")], bool(app.settings.get("auto_update", True)), app.set_auto)
            yield Static("Max compatibility (re-encode to H.264/AAC when needed)", classes="label")
            yield Segmented([(False, "Off"), (True, "On")], e.compat, app.set_compat)
            yield Static("Embed title, metadata and chapters", classes="label")
            yield Segmented([(False, "Off"), (True, "On")], e.embed_meta, app.set_embed_meta)
            yield Static("Embed cover art (thumbnail)", classes="label")
            yield Segmented([(False, "Off"), (True, "On")], e.embed_thumb, app.set_embed_thumb)
            yield Static("", id="version", classes="label")
            yield Button("Check for updates", id="update")
            yield Static(Text(f"Saves to {e.out_dir.replace(HOME, '~', 1)}"), classes="muted")

    def on_select_changed(self, event):
        if event.select.id == "quality":
            self.app.set_quality(event.value)

    def on_mount(self):
        self.bitrate = self.query(Segmented)[2]
        self.refresh_update()
        self.set_interval(0.3, self.refresh_update)

    def refresh_update(self):
        self.bitrate.display = self.app.engine.audio_format == "mp3"
        u = self.app.updater
        text, color, button = {
            "idle": ("", MUTED, "Check for updates"),
            "checking": ("checking…", MUTED, "Checking…"),
            "current": ("up to date", GREEN, "Check again"),
            "available": (f"{u.latest} available", AMBER, "Install update"),
            "waiting": ("installs after current downloads", AMBER, "Waiting…"),
            "installing": ("installing…", AMBER, "Installing…"),
            "updated": ("updated", GREEN, "Check again"),
            "failed": ("update failed", RED, "Try again"),
            "offline": ("couldn't reach PyPI", RED, "Try again"),
        }[u.state]
        self.query_one("#version", Static).update(
            Text.assemble(f"yt-dlp {u.current or 'not installed'}\n", (text, color)))
        b = self.query_one("#update", Button)
        b.label = button
        b.disabled = u.state in ("checking", "waiting", "installing") or not self.app.engine.ready

    def on_button_pressed(self):
        u = self.app.updater
        u.install() if u.state == "available" else u.check()


class DetailScreen(Modal):
    BINDINGS = [("escape,q", "dismiss")]

    def __init__(self, job):
        super().__init__()
        self.job = job

    def compose(self):
        j = self.job
        with VerticalScroll(classes="panel wide"):
            yield Static(Text(j.error or "Download failed", style=f"bold {RED}"))
            yield Static(Text(clean(j.title or "")), classes="muted")
            yield Static(Text(j.url), classes="muted")
            yield Static(Text("\n".join(clean(x) for x in j.tail) or j.error_raw or "No output"), classes="muted")
            yield Button("Try again", id="again")

    def on_button_pressed(self):
        self.dismiss(True)


class Dashboard(Screen):
    BINDINGS = [
        Binding("a,A", "add"), Binding("s,S", "settings"), Binding("question_mark", "help"),
        Binding("up,k", "move(-1)"), Binding("down,j", "move(1)"), Binding("left", "do('pause')"),
        Binding("right", "do('resume')"), Binding("space", "do('toggle')"), Binding("t,T", "do('retry')"),
        Binding("x,X,delete", "remove"), Binding("c,C", "clear"), Binding("p,P", "all(True)"),
        Binding("r,R", "all(False)"), Binding("u,U", "restore"), Binding("plus,equals_sign", "slots(1)"),
        Binding("minus", "slots(-1)"), Binding("enter", "open"), Binding("q,Q", "app.request_quit"),
    ]

    def __init__(self):
        super().__init__()
        self.selected, self.cards, self._seen = None, {}, {}

    def compose(self):
        yield Static("", id="top")
        yield Static("", id="section")
        yield Welcome("", id="welcome")
        yield VerticalScroll(id="jobs", can_focus=False)
        yield Restore("", id="restore")
        with Horizontal(id="footer"):
            yield Hint("do('pause')")
            yield Hint("remove", "x", "remove")
            yield Hint("add", "a", "add")
            yield Hint("settings", "s", "settings")
            yield Hint("help", "?", "keys")

    def _set(self, selector, content):
        if self._seen.get(selector) != content:
            self._seen[selector] = content
            self.query_one(selector, Static).update(content)

    def sync(self):
        if not self.query("#welcome"):
            return                      # compose() has not finished yet (startup and shutdown)
        e, u, now = self.app.engine, self.app.updater, time.time()
        jobs, width = list(e.jobs), self.app.size.width
        ids = {j.id for j in jobs}
        for jid in [i for i in self.cards if i not in ids]:
            self.cards.pop(jid).remove()
        for j in jobs:
            if j.id not in self.cards:
                self.cards[j.id] = JobCard(j)
                self.query_one("#jobs").mount(self.cards[j.id])
        if self.selected not in jobs:
            self.selected = jobs[-1] if jobs else None
        for j in jobs:
            self.cards[j.id].paint(e, now, j is self.selected)
        for selector, shown in (("#welcome", not jobs), ("#jobs", bool(jobs)), ("#section", bool(jobs)),
                                ("#restore", bool(e.parked))):
            self.query_one(selector).display = shown

        left = Text.assemble((SHORT_NAME, f"bold {TEXT}"), " ")
        for color in BARS:
            left.append("▂", style=color)
        right = Text()
        speed = e.total_speed()
        if u.state == "installing":
            right.append("updating yt-dlp   ", style=AMBER)
        elif speed:
            right.append(f"↓ {fmt_speed(speed)}   ", style=f"bold {BLUE}")
        right.append(f"{res_label(e.res)}  ×{e.parallel}", style=MUTED)
        self._set("#top", lr(left, right, width - 4))

        c = e.counts()
        parts = [f"{n} {word}" for n, word in ((c["running"], "downloading"), (c["queued"] + c["retrying"], "waiting"),
                 (c["paused"], "paused"), (c["done"], "saved"), (c["failed"], "failed")) if n]
        self._set("#section", Text("Storage is almost full", style=RED) if e.low_space
                  else Text(", ".join(parts) or "Downloads", style=MUTED))

        note = e.blocker or e.status
        if self.app.size.height >= 18 and width >= 33:
            art = Text("\n".join(LOGO), style=TEXT)
        else:
            art = Text(SHORT_NAME, style=f"bold {TEXT}")
        art.append("\n\n" if self.app.size.height >= 18 else "\n")
        for w, color in zip((5, 4, 5, 4, 5, 4, 4) if self.app.size.height >= 18 else (1,) * 7, BARS):
            art.append("▀" * w, style=color)
        art.append(f"\n\n{APP_NAME}\n\n", style=MUTED)
        art.append("Paste a link to start\n", style=f"bold {TEXT}")
        art.append("or press a to type one", style=MUTED)
        if note:
            art.append(f"\n\n{note}", style=RED if e.blocker else AMBER)
        self._set("#welcome", art)
        if e.parked:
            self._set("#restore", Text(f"{len(e.parked)} unfinished from last time. u restores", style=AMBER))

        hints = list(self.query(Hint))
        j = self.selected
        act = None
        if j:
            act = {"downloading": ("do('pause')", "←", "pause"), "starting": ("do('pause')", "←", "pause"),
                   "queued": ("do('pause')", "←", "pause"), "retrying": ("do('pause')", "←", "pause"),
                   "paused": ("do('resume')", "→", "resume"), "done": ("open", "enter", "open"),
                   "failed": ("open", "enter", "details"), "cancelled": ("do('retry')", "t", "retry")}.get(j.state)
        if act and self._seen.get("act") != act:
            self._seen["act"] = act
            hints[0].show_key(*act)
        shown = [bool(act), bool(j), True, True, True]
        for drop in (4, 1):        # narrow screens lose "keys" first, then "remove"
            if sum(h.width_hint for h, s in zip(hints, shown) if s) > width:
                shown[drop] = False
        for hint, visible in zip(hints, shown):
            hint.display = visible

    def select(self, job):
        self.selected = job
        self.sync()
        if job.id in self.cards:
            self.cards[job.id].scroll_visible()

    def on_paste(self, event):
        self.app.add_links(event.text)
        event.stop()

    def action_add(self):
        def added(picked):
            if not picked or not picked[1]:
                return
            mode, text, audio, res = picked
            if mode == "playlist":
                links = parse_links(text)[0]
                if links:
                    self.app.open_playlist(links[0], audio, res)
                else:
                    self.notify("That isn't a link", severity="warning", timeout=3)
            else:
                self.app.add_links(text, audio, res)
        self.app.push_screen(AddScreen(), added)

    def action_settings(self):
        self.app.push_screen(SettingsScreen())

    def action_help(self):
        self.app.push_screen(HelpScreen())

    def action_move(self, step):
        jobs = self.app.engine.jobs
        if jobs:
            i = jobs.index(self.selected) if self.selected in jobs else 0
            self.select(jobs[max(0, min(len(jobs) - 1, i + step))])

    def action_do(self, name):
        if self.selected:
            message = getattr(self.app.engine, name)(self.selected)
            if message:
                self.notify(message, timeout=3, markup=False)
            self.sync()

    def action_remove(self):
        j, e = self.selected, self.app.engine
        if not j:
            return
        if j.state in ("done", "cancelled"):     # only leaves the list; files stay
            e.jobs.remove(j)
            return self.sync()

        def answer(yes):
            if yes and j in e.jobs:
                message = e.cancel(j)
                if message:
                    self.notify(message, timeout=3)
                self.sync()
        question = "Remove this failed download?" if j.state == "failed" else "Cancel this download?"
        detail = f"{(j.title or short_url(j.url))[:60]}\nFiles on disk are not deleted."
        self.app.push_screen(ConfirmScreen(question, detail), answer)

    def action_clear(self):
        if not self.app.engine.clear_finished():
            self.notify("Nothing finished to clear", timeout=3)
        self.sync()

    def action_all(self, pause):
        e = self.app.engine
        e.pause_all() if pause else e.resume_all()
        self.sync()

    def action_restore(self):
        n = self.app.engine.restore()
        if n:
            self.notify(f"Restored {n}", timeout=3)
            self.sync()

    def action_slots(self, step):
        self.app.set_parallel(max(1, min(MAX_PARALLEL, self.app.engine.parallel + step)))

    def action_open(self):
        j = self.selected
        if j and j.state == "failed":
            def again(yes):
                if yes:
                    self.app.engine.retry(j)
                    self.sync()
            return self.app.push_screen(DetailScreen(j), again)
        if not (j and j.state == "done"):
            return
        if not (j.final_path and os.path.isfile(j.final_path)):
            self.notify("That file was moved or deleted", severity="warning")
            return
        try:
            if not open_path(j.final_path):
                self.notify("No app found to open it", severity="warning")
        except OSError as e:
            self.notify(f"Couldn't open it: {e.strerror}", severity="warning")


CSS = """
Screen { background: $background; }
#top { height: 1; margin: 1 2 0 2; }
#section { height: 1; margin: 1 2 0 2; }
#jobs { height: 1fr; margin-top: 1; padding: 0 1; scrollbar-size-vertical: 1; }
#welcome { height: 1fr; content-align: center middle; text-align: center; }
#restore { height: auto; text-align: center; margin-bottom: 1; }
#footer { height: 1; align-horizontal: center; background: $surface; }
.hint { width: auto; margin: 0 1; }
JobCard { height: 3; margin-bottom: 1; padding: 0 1; background: $surface; border-left: outer #3b3f4a;
          text-wrap: nowrap; text-overflow: ellipsis; }
JobCard.-selected { background: $panel; }
JobCard.-downloading, JobCard.-starting, JobCard.-processing { border-left: outer $primary; }
JobCard.-paused, JobCard.-retrying, JobCard.-stopping { border-left: outer $warning; }
JobCard.-done { border-left: outer $success; }
JobCard.-failed { border-left: outer $error; }
ModalScreen { align: center middle; background: $background 75%; }
.panel { width: 46; max-width: 100%; height: auto; max-height: 100%; padding: 1 2; background: $surface;
         border: round #3b3f4a; scrollbar-size-vertical: 1; }
.title { text-style: bold; margin-bottom: 1; }
.label { color: #8a8d98; margin-top: 1; }
.muted { color: #8a8d98; margin-top: 1; }
Button { height: 1; min-width: 12; border: none; background: $panel; color: $foreground; margin-top: 1; }
Button:hover { border: none; }
Button:focus { background: $primary; color: $background; text-style: bold; }
Input { border: tall #3b3f4a; background: $panel; }
.buttons { height: auto; align-horizontal: right; }
.buttons Button { margin-left: 2; }
Segmented { width: auto; height: 1; }
#linkrow { height: 3; margin-bottom: 1; }
#linkrow Input { width: 1fr; }
#linkrow Button { height: 3; min-width: 9; margin: 0 0 0 1; }
#detected { margin: 1 0 0 0; }
#enter { width: 100%; height: 3; text-style: bold; background: $primary; color: $background; }
#enter:focus { text-style: bold reverse; }
#enter:disabled { background: $panel; color: #8a8d98; }
#playlist { width: 100%; background: transparent; color: $primary; }
#playlist:focus { background: $panel; }
#pickres { width: 100%; margin-top: 1; }
#preview { margin-top: 1; }
#quality { width: 100%; }
.panel.wide { width: 76; height: 80%; }
#plfilter { margin-top: 1; }
#pllist { height: 1fr; margin-top: 1; }
SelectionList > .selection-list--button { color: #8a8d98; background: #1d1f25; }
SelectionList > .selection-list--button-highlighted { color: #8a8d98; background: #1d1f25; }
SelectionList > .selection-list--button-selected { color: #15161a; background: $primary; text-style: bold; }
SelectionList > .selection-list--button-selected-highlighted { color: #15161a; background: $primary; text-style: bold; }
"""


class AVD(App):
    CSS = CSS
    ENABLE_COMMAND_PALETTE = False
    BINDINGS = [Binding("ctrl+c,ctrl+q", "request_quit", priority=True)]

    def __init__(self, engine, updater, settings, mode, warning=None, pending=""):
        super().__init__()
        self.engine, self.updater, self.settings = engine, updater, settings
        self.mode, self.warning = mode, warning
        self.pending = pending               # links passed on the command line
        self.dash, self.setup_thread = Dashboard(), None
        self.locked, self.busy_at, self.saved_at = False, 0.0, 0.0

    def get_default_screen(self):
        return self.dash

    def on_mount(self):
        self.register_theme(Theme(name="avd", primary=BLUE, accent=BLUE, foreground=TEXT, background=INK,
                                  surface=PANEL, panel=RAISED, success=GREEN, warning=AMBER, error=RED))
        self.theme = "avd"
        loop = asyncio.get_running_loop()
        for name in ("SIGTERM", "SIGHUP"):
            sig = getattr(signal, name, None)            # SIGHUP is POSIX only
            if sig is None:
                continue
            try:
                loop.add_signal_handler(sig, self.exit)
            except (NotImplementedError, RuntimeError):   # asyncio can't do signals on Windows
                pass
        if self.warning:
            self.notify(self.warning, severity="warning", markup=False)
        self.setup_thread = threading.Thread(
            target=prepare, args=(self.engine, self.updater, self.settings, self.mode), daemon=True)
        self.setup_thread.start()
        self.set_interval(0.2, self.tick)
        if self.pending:                     # after the first refresh, so screens exist
            self.call_after_refresh(self._add_pending)

    def _add_pending(self):
        text, self.pending = self.pending, ""
        if text:
            self.add_links(text)

    def tick(self):
        e, now = self.engine, time.time()
        e.tick()
        self.updater.pump()
        while e.events:
            text, kind = e.events.popleft()
            self.notify(text, severity={"warn": "warning", "bad": "error"}.get(kind, "information"),
                        timeout=4, markup=False)
        if self.dash.is_mounted:
            self.dash.sync()
        if e.dirty and now - self.saved_at > 1.5:
            self.saved_at = now
            e.save_queue()
        busy = any(j.state in RUNNING_STATES or j.state == "retrying" for j in e.jobs)
        if busy:
            self.busy_at = now
        want = busy or (self.locked and now - self.busy_at < 15)
        if want != self.locked:
            self.locked = want
            threading.Thread(target=wake_lock, args=(want,), daemon=True).start()

    def add_links(self, text, audio=False, res=None):
        good, bad = parse_links(text)
        lists = [u for u in good if is_pure_playlist(u)]
        added, dups = self.engine.add([u for u in good if u not in lists], res=res, audio=audio)
        if added:
            what = f"as {self.engine.audio_format}" if audio else f"at {res_label(res or self.engine.res)}"
            self.notify(f"Added {len(added)} {what}", timeout=3)
            self.dash.sync()
            self.dash.select(added[0])
        if dups:
            self.notify("Already in the list", severity="warning", timeout=3)
        if bad and (added or lists):
            self.notify(f"Skipped {len(bad)} that weren't links", severity="warning", timeout=3)
        if lists:
            if len(lists) > 1:
                self.notify("One playlist at a time - opening the first", severity="warning", timeout=4)
            self.open_playlist(lists[0], audio, res)
        elif bad and not added:
            self.notify(f"That isn't a link: {bad[0][:30]}", severity="warning", markup=False)

    def open_playlist(self, url, audio=False, res=None):
        """Read a playlist in the background, then ask what to take from it."""
        def picked(result):
            if not result:
                return
            kind, title, items, want_audio = result
            urls = [u for u, _ in items]
            if kind == "video":
                jobs, _ = self.engine.add(urls, res=res, audio=want_audio)
                if jobs:
                    self.notify("That link is one video, not a playlist", timeout=4)
            else:
                jobs, _ = self.engine.add(urls, res=res, audio=want_audio, playlist=title)
                if jobs:
                    self.notify(f"Added {len(jobs)} from {title}", timeout=4, markup=False)
            if jobs:
                self.dash.sync()
                self.dash.select(jobs[0])
        self.push_screen(PlaylistScreen(url, audio), picked)

    def _store(self, key, value):
        self.settings[key] = value
        save_json(SETTINGS_PATH, self.settings)

    def set_quality(self, value):
        self.engine.res = value
        self._store("quality", value)

    def set_audio_format(self, value):
        self.engine.audio_format = value
        self._store("audio_format", value)

    def set_audio_bitrate(self, value):
        self.engine.audio_bitrate = value
        self._store("audio_bitrate", value)

    def set_parallel(self, value):
        self.engine.parallel = value
        self._store("parallel", value)

    def set_auto(self, value):
        self._store("auto_update", value)

    def set_compat(self, value):
        self.engine.compat = value
        self._store("compat", value)

    def set_embed_meta(self, value):
        self.engine.embed_meta = value
        self._store("embed_meta", value)

    def set_embed_thumb(self, value):
        self.engine.embed_thumb = value
        self._store("embed_thumb", value)

    def action_request_quit(self):
        if isinstance(self.screen, ConfirmScreen) and self.screen.quitting:
            return self.exit()
        if not self.engine.unfinished():
            return self.exit()
        self.push_screen(ConfirmScreen("Quit AVD?", "Unfinished downloads are saved for next time.",
                                       yes="Quit", quitting=True), lambda yes: yes and self.exit())


def main(args):
    try:
        locale.setlocale(locale.LC_ALL, "")
    except locale.Error:
        pass
    rotate_log()
    log(f"--- AVD {VERSION} started ---")
    settings = load_json(SETTINGS_PATH, {})
    settings = settings if isinstance(settings, dict) else {}
    out_dir, warning = ensure_storage(args.out)
    res = args.quality or settings.get("quality")
    if res not in QUALITIES and res != BEST:
        res = DEFAULT_QUALITY
    parallel = args.parallel or settings.get("parallel") or DEFAULT_PARALLEL
    engine = Engine(out_dir, max(1, min(MAX_PARALLEL, int(num(parallel) or DEFAULT_PARALLEL))), res)
    if settings.get("audio_format") in AUDIO_FORMATS:
        engine.audio_format = settings["audio_format"]
    if settings.get("audio_bitrate") in AUDIO_BITRATES:
        engine.audio_bitrate = settings["audio_bitrate"]
    engine.compat = bool(settings.get("compat", False))
    engine.embed_meta = bool(settings.get("embed_meta", False))
    engine.embed_thumb = bool(settings.get("embed_thumb", False))
    saved = load_json(QUEUE_PATH, [])
    engine.parked = [it for it in saved if isinstance(it, dict) and it.get("url")] if isinstance(saved, list) else []
    updater = Updater(engine, settings)
    app = AVD(engine, updater, settings, "force" if args.update else "skip" if args.no_update else "auto", warning,
               pending=" ".join(args.links))
    try:
        app.run()
    finally:
        engine.shutdown()           # stops yt-dlp and saves the queue
        for thread, installing in ((app.setup_thread, engine.installing), (updater.thread, updater.state == "installing")):
            if installing and thread and thread.is_alive():
                say("Finishing an install, please wait...")
                thread.join()       # killing pip halfway can break yt-dlp
        if app.locked:
            wake_lock(False)
    saved_jobs = [j for j in engine.jobs if j.state == "done"]
    failed = [j for j in engine.jobs if j.state == "failed"]
    if saved_jobs or failed:
        say(f"\n  AVD: {len(saved_jobs)} saved, {len(failed)} failed")
        for j in saved_jobs:
            say(f"  ✓ {os.path.basename(j.final_path) if j.final_path else j.title or j.url}")
        for j in failed:
            say(f"  ✕ {j.url}\n    {j.error}")
        say(f"  Folder: {engine.out_dir}\n")


if __name__ == "__main__":
    main(ARGS)