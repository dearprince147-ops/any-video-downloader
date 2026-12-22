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

## Features

- **Live per-download cards** — speed, ETA, downloaded/total size, which stream
  (video/audio) is running, a progress bar, and every state the download can be in.
- **Real pause/resume** — yt-dlp is stopped and the partial file is kept; when the
  server can't resume, the card says so instead of silently starting over.
- **Queue with retries** — transient failures retry automatically with backoff;
  permanent ones (private, removed, age-restricted, out of space, disk full…)
  are explained in plain words.
- **Survives a restart** — unfinished downloads are remembered and restorable.
- **Quality picker** — 360p → 4K, plus `Best`. If the link doesn't have the
  resolution you picked, the closest/best available is used.
- **Audio-only** (mp3/wav) — in the plan for v1.1.
- **Keyboard *and* touch** — every row and button is tappable, so it works with a
  thumb on a phone keyboard-free as well as from a real keyboard.
- **Keeps yt-dlp fresh** — installs it on first run (pip), checks daily, and only
  updates while nothing is downloading.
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
once. Downloads land in `~/storage/shared/download/Any Video Downloader/`.

### Linux

Same thing: `ffmpeg` from your distro (or already installed), then
`pip install "textual>=8.2,<9"` and `python3 app.py`.

### Windows — experimental

The UI works, but the install/update paths are Termux-shaped today (v1.3 fixes
that). You need Python 3.9+, [ffmpeg](https://ffmpeg.org/download.html) and
yt-dlp (`pip install yt-dlp`) on your `PATH`, then:

```bat
py app.py
```

## Where things are saved

| | |
|---|---|
| Downloads | `~/storage/shared/download/Any Video Downloader/` (Termux), `~/Downloads/Any Video Downloader/` (Linux/Windows, v1.1) |
| Settings | `~/.config/anyvideodownloader/settings.json` (`%APPDATA%` on Windows, v1.3) |
| Queue | `~/.config/anyvideodownloader/queue.json` |
| Log | `~/.config/anyvideodownloader/avd.log` |

`-o DIR` overrides the folder for a run. `AVD_HOME` / `AVD_OUT_DIR` environment
variables override the config and output folders.

## Command line

```sh
python app.py                 # dashboard
python app.py LINK1 LINK2     # dashboard with links already queued
python app.py -q 480 -n 3     # quality / simultaneous downloads for this run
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
  for maximum compatibility — verified against a real 4K source, see
  `upgrades-plan.md`.
- Live streams, subtitles, playlists-over-the-UI and browser cookies are not in yet.

## Roadmap

| Version | Contents |
|---|---|
| v1.0 | what's here now |
| v1.1 | 4K + `Best`, fps preference fix, audio-only (mp3/wav/keep), `Any Video Downloader/{Video,Audio}` folders, paste button |
| v1.2 | playlist picker: list the videos in a playlist, choose what to download |
| v1.3 | cross-platform: Windows paths/config/open-file, ffmpeg+yt-dlp guidance, packaging |

Feature detail and reasoning live in `upgrades-plan.md`.

## Development

```sh
./check.sh          # compile + lint + engine tests + UI tests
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
