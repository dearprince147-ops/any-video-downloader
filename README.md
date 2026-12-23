# Any Video Downloader (AVD)

A full-screen video & audio downloader for the terminal — a live dashboard for
[yt-dlp](https://github.com/yt-dlp/yt-dlp), built for phones first (Termux/Android)
and at home on Linux.

Paste a link, watch it download, pause it, queue more. No browser, no ads, no page
of settings you'll never touch.

```
paste a link anywhere, or press a       a   add links / paste
↑ ↓  select                             ←   pause        →  resume
space toggle pause                      x   cancel or remove
t    retry failed                       c   clear finished
p/r  pause all / resume all             + - downloads at once
enter open a finished file              s   settings      ?  all keys
u    restore last session               q   quit
```

In the playlist picker: `space` picks a row, `a` all, `n` none, `Esc` closes.

## Screenshots

![The dashboard](docs/dashboard.png)

*A playlist batch and a normal video downloading, one saved, one paused, one waiting,
one failed with a clear reason.*

| | |
|---|---|
| ![Welcome screen](docs/welcome.png) | ![Playlist picker](docs/playlist.png) |
| First run | Picking from a playlist: filter, All / None, ✓ already downloaded |

![Settings](docs/settings.png)

## Features

- **Live per-download cards** — speed, ETA, downloaded/total size, which stream
  (video/audio) is running, a progress bar, and every state the download can be in.
- **Real pause/resume** — yt-dlp is stopped and the partial file is kept; when the
  server can't resume, the card says so instead of silently starting over.
- **Queue with retries** — transient failures retry automatically with backoff (a 403
  stale stream link or a 429 rate limit included); permanent ones (private, removed,
  age-restricted, out of space, disk full…) are explained in plain words.
- **YouTube player-client rotation** — YouTube links try the fast, challenge-free
  `visionos` client first and rotate through `ios_producer`, `android,web` and
  yt-dlp's defaults across automatic retries. Other sites are untouched.
- **Survives a restart** — unfinished downloads are remembered and restorable.
- **Quality picker** — 360p → 4K, plus `Best` (whatever the site has). Resolutions
  your link doesn't offer fall back to the best one that exists. Higher fps always
  wins; H.264 + AAC are preferred where they exist (up to 1080p) for compatibility.
- **Audio-only** — a `Video / Audio` toggle when adding, with mp3, wav or "keep the
  original" (`m4a`, no re-encode) and an mp3 bitrate choice.
- **Paste button** — one tap fills the field from the clipboard (`termux-api`,
  Wayland, X11, PowerShell and macOS all supported).
- **Tidy folders** — `Any Video Downloader/Video/`, `…/Audio/` (and a folder per
  playlist from v1.2), created for you.
- **Playlists** — a pure playlist or channel link opens a picker: one fast listing
  (no formats, no downloads), a filter box, All/None, and only what you tick gets
  queued. A `watch?v=…&list=…` link still downloads just the video unless you tap
  `Playlist`. Videos already in that playlist's folder are marked and left unticked,
  and private/deleted entries are skipped and counted. Links passed on the command
  line go through the same picker.
- **Keyboard *and* touch** — every row and button is tappable, so it works with a
  thumb on a phone keyboard-free as well as from a real keyboard.
- **Keeps yt-dlp fresh** — installs it on first run (pip), checks daily, and only
  updates while nothing is downloading. Uses every JavaScript runtime it finds and
  allows yt-dlp's remote EJS component when yt-dlp supports it.
- **Optional extras in settings** — *Max compatibility* (re-encodes a finished video
  to H.264/AAC if it isn't already — handy for 4K/1440p AV1/VP9 files), *embed
  title/metadata/chapters*, and *embed cover art* (thumbnail). All off by default.
- **Themes for a real terminal** — truecolor, works in a small screen (tested at
  32×18), read-only safe folders, wake-lock while downloading on Android.

## Install

### Termux (Android) — first class

```sh
pkg install python ffmpeg
pip install "textual>=8.2,<9"
python app.py
```

The app installs/updates yt-dlp itself on first run and asks for storage permission
once. For the **Paste** button also install `termux-api` *and* the Termux:API app
(`pkg install termux-api`).

### Linux / macOS

```sh
# Debian/Ubuntu: sudo apt install ffmpeg   •   Arch: sudo pacman -S ffmpeg
# macOS: brew install ffmpeg
pip install "textual>=8.2,<9"
python3 app.py
```

### Windows

Just double-click **`AVD.bat`**. It looks for Python (the `py` launcher, `python` on
`PATH`, or a standard install folder) and, if none is found, installs it for you on
first run: `winget` first (per-user, so no admin prompt; then normal), Chocolatey if
there is no winget, and if neither exists it downloads and runs the official installer
from python.org. The first run needs internet.

ffmpeg is installed automatically too if it is missing (`winget install Gyan.FFmpeg`,
or a static ffmpeg build downloaded into the app's own `bin` folder when winget is
unavailable). If something still can't be found, the app tells you exactly what to run.

The first run also installs an **`avd` command** in your user folder
(`%LOCALAPPDATA%\Microsoft\WindowsApps\avd.cmd`, already on PATH — no admin needed),
so after that you can type `avd` in any terminal or in Win+R to start the app.

Prefer a terminal? From PowerShell or cmd:

```bat
py app.py
```

Windows Terminal (or PowerShell 7) is recommended for truecolor and clean emoji.
Textual + yt-dlp still install themselves into your Python on first run.

### Anywhere: install as a command

`pyproject.toml` and `avd_cli.py` are included, so you can install it like a normal
Python tool (Termux, Linux, macOS, Windows):

```sh
pipx install .          # or: pip install .
```

That adds an `avd` command which runs exactly the same app (`avd`, `avd LINK`,
`avd -q best`).

## Where things are saved

| | |
|---|---|
| Downloads | `~/storage/shared/download/Any Video Downloader/{Video,Audio}/` (Termux), `~/Downloads/Any Video Downloader/{Video,Audio}/` (Linux/macOS/Windows) |
| Playlists | `…/Any Video Downloader/Playlists/<playlist title>/` |
| Settings | `~/.config/anyvideodownloader/settings.json` (`%APPDATA%\anyvideodownloader\` on Windows) |
| Queue | `~/.config/anyvideodownloader/queue.json` (same config folder) |
| Log | `~/.config/anyvideodownloader/avd.log` |

`-o DIR` overrides the folder for a run. `AVD_HOME` / `AVD_OUT_DIR` environment
variables override the config and output folders.

## Command line

```sh
python app.py                 # dashboard
python app.py LINK1 LINK2     # dashboard with links already queued
python app.py -q 480 -n 3     # quality / simultaneous downloads for this run
python app.py -q best         # highest the site has (360,480,720,1080,1440,2160,best)
python app.py --update        # force yt-dlp update now
python app.py --no-update     # skip the daily check
```

## Known limits (honest ones)

- **No cookie / sign-in support yet.** YouTube in particular increasingly asks for
  "confirm you're not a bot"; when that happens the app tells you what it saw.
  Cookies are on the roadmap once there's demand.
- **4K/1440p is AV1 or VP9 + AAC.** No streaming site serves H.264 above 1080p, so
  above that resolution the file needs a device that decodes AV1/VP9 (most phones and
  modern players do; old TVs and some editors don't). Up to 1080p you get H.264 + AAC
  for maximum compatibility (checked against a real 4K source).
- **wav from a lossy source is a big file with no extra quality.** For music, `mp3`
  or `keep original` (`m4a`) is almost always what you want; wav is for extracting
  from something that was already lossless.
- Live streams, subtitles and browser cookies are not in yet.
- **Windows is new and less battle-tested than Termux/Linux.** The Windows-only code
  paths (paths, stop process, open file, missing signal handlers) are covered by
  simulated tests, not by a real Windows machine yet — please report anything odd.

## Roadmap

| Version | Contents |
|---|---|
| v1.0 | the first Textual release |
| **v1.1** | 4K + `Best`, fps preference fix, audio-only (mp3/wav/keep), `Any Video Downloader/{Video,Audio}` folders, paste button |
| **v1.2** | playlist picker: list the videos in a playlist, choose what to download, folder per playlist |
| **v1.3** | cross-platform: Windows paths/config/open-file, ffmpeg+yt-dlp guidance, packaging (`pyproject.toml`, `avd` command, `AVD.bat`) |
| **v1.4** | YouTube player-client rotation + 403/429 retries, EJS/JS runtimes, patient network settings, staggered starts, portrait/Shorts labels, unavailable playlist entries skipped, CLI links go through the picker, richer error hints |
| **v1.5** | optional max-compatibility re-encode, embed metadata/chapters, embed cover art; Windows ffmpeg auto-install and official Python installer fallback |
| **v1.6** | Windows `avd` command shim in the user PATH (installed by `AVD.bat`, like the yt app's `yt` command) |
| **v1.7** | README screenshots; playlist checkbox styling (selected rows show a filled box) |

## Development

```sh
./check.sh          # compile + lint + engine tests + UI tests + platform tests + stress
```

The tests use a fake `yt-dlp` that speaks the same progress protocol, so the whole
engine (start → parse → merge → done, retries, pause/cancel, queue restore, folder
limits) is exercised without touching the network. The UI is driven through
Textual's pilot in a real 90×26 and 32×18 terminal.

## Credits

Standing on [yt-dlp](https://github.com/yt-dlp/yt-dlp) (Unlicense) and
[ffmpeg](https://ffmpeg.org), with a UI built on
[Textual](https://github.com/Textualize/textual). Neither is bundled — yt-dlp is
installed from PyPI on first run.

## License

MIT — see [LICENSE](LICENSE).
