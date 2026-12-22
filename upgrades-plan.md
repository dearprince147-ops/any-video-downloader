# Upgrades report — for approval (nothing below is built yet)

Prepared against `app.py` v1.0 / `app.dev.py` v1.1-dev. Facts about yt-dlp behaviour
were read out of the installed **yt-dlp 2026.12.12** (`FormatSorter` in
`yt_dlp/utils/_utils.py`), not from memory.

```
./app.py          v1.0      <- release, frozen while we work
./app.dev.py      v1.1-dev  <- features land here
./tests/          engine + UI pilot tests, `./check.sh` runs them all
./old/            curses v1.1 + v1.2, the build-tools that produced v1.0, code.txt
```

---

## 1. Quality up to 4K, fps, and "best available" fallback

**What the current code actually does** — `build_cmd()` passes
`-S res:{res},fps:60,vcodec:h264,acodec:aac`:

| Sort key | Real meaning (verified) | Verdict |
|---|---|---|
| `res:720` | all formats **≤ 720**, highest first; if nothing ≤ 720 exists, the demoted bucket is still ordered highest-first → 2160 beats 1080 | already does what you want |
| `fps:60` | prefers **≤ 60** and **demotes anything above 60** | **wrong for you — a 120 fps version loses to the 60 fps one** |
| `vcodec:h264` | prefers h264-and-below in yt-dlp's codec order (av1 > vp9.2 > vp9 > hevc > h264 > vp8…) | intentional compatibility choice |
| `acodec:aac` | prefers aac-and-below (flac > wav > opus > vorbis > aac > mp4a > mp3…) | intentional |

So: your "if the link doesn't provide the selected quality, get the best it has" is
already handled by `res:X`. Your fps assumption is the opposite of the truth.

**Proposed**
- Quality list: `360, 480, 720, 1080, 1440 (2K), 2160 (4K)` + **`Best`** (no `res:`
  limit at all → whatever the site's highest is).
- Sort string becomes `res:{res},fps,vcodec:h264,acodec:aac` — plain `fps` = higher
  wins, and it stays *after* `res`, so resolution still dominates.
- Settings row: 8 options will not fit the current `Segmented` strip (panel is 46
  cols, narrower on a phone). Switch that one row to a `Select` dropdown.

**The 4K catch you should decide on.** No site serves h264 above 1080p. At 1440/2160
you will get AV1 or VP9, and usually Opus audio, wrapped by `--merge-output-format mp4`.
Result: a 4K `.mp4` whose audio is Opus — plays on Android/modern players, fails in
older ones (Windows Media Player, some TVs, some editors). Options:
`(a)` accept it, `(b)` prefer h264 and only go higher when nothing at 1080p exists,
`(c)` above 1080p prefer `.mkv` (fully legal for AV1+Opus, less player support on
Android). My pick: `(a)` + a settings row "4K container: mp4 / mkv / auto".

Also: `LEGACY_QUALITY = 1080` currently means 1080p files get **no** " 1080p" suffix in
the name. With 4K in the mix that scheme is confusing — I'd suffix every quality from
now on (old files keep working via the LEGACY rule).

---

## 2. Paste button in the add-link field — yes

Already works: Ctrl+V, and on Termux the field's own long-press paste menu.
Adding a real button is easy with a tool chain per platform:
`termux-clipboard-get` → `wl-paste`/`xclip` → `powershell -c Get-Clipboard` → `pbpaste`.
Notes: on Termux this needs the **termux-api** package *plus* the Termux:API app; if
it's missing the button must say so instead of failing silently. I'd also auto-focus
the field when the screen opens. No blockers.

---

## 3. Playlist picker

Feasible and clean:
- `yt-dlp --flat-playlist -J <url>` returns playlist `title` + `entries[]`
  (`title/id/url/duration`) with **no downloading** — that single call both detects
  playlists and fills the picker.
- New modal: Textual `SelectionList` (keyboard + tap), buttons for
  `All / None / Invert`, a live count, and `Download N selected`. Add a filter box —
  it makes a 300-item playlist usable for the same effort as a list without one.
- Selected entries become **individual jobs** (so pause/retry/progress stay per
  video), tagged with the playlist name; the card shows `Playlist ▸ Name  3/20`.
  The parallel limit still governs how many run at once.
- Folder: `…/Playlists/<playlist title>/` (see §5).

**Gap in the spec you should decide on.** For `watch?v=X&list=Y`, today's
`--no-playlist` correctly downloads just X. But for a **pure playlist URL**
(`playlist?list=Y`, `/sets/…`, a channel) there is no single video: yt-dlp will
download the whole playlist even with `--no-playlist`. Proposal: a playlist-only URL
that isn't sent through the picker **auto-opens the picker** (with the "only first
video" option one tap away) instead of quietly queueing 200 files. Say yes and I'll
implement that; say no and I'll keep it literal to your wording.

**Performance decision.** Probing every pasted link costs a network round-trip and
delays the current instant-add. Proposal: probe only when the URL looks
playlist-ish (`list=`, `/playlist`, `/sets/`, `/channel/`, `/user/`) or when the user
taps the playlist button; otherwise it stays instant.

Extras worth having: "skip already downloaded" per playlist, remembering the last
selection, and per-batch quality/audio (see §6).

---

## 4. Audio-only + format (mp3 / wav)

- `-x --audio-format mp3|wav` — both supported by the installed ffmpeg pipeline
  (also available: aac, flac, m4a, opus, vorbis, best, alac).
- Toggle in the add panel: **Audio only**. Setting: **Audio format**
  (mp3 / wav / keep original).
- Audio jobs use `-f ba/b` and skip the `res:` sort entirely; the name suffix becomes
  `audio` instead of ` 480p`.
- If you want mp3 quality control, defaults matter: yt-dlp's default is ~130 kbps VBR.
  I'd add `mp3 bitrate: 128 / 192 / 320` (default 192).
- Honest note: **wav from YouTube/opener sources is a 10× bigger file with zero extra
  quality** (source is already lossy opus/aac). It only makes sense for extracting from
  a lossless source. That's why I'd also offer **keep original** — lossless-from-source,
  instant (no re-encode), keeps m4a/opus.

---

## 5. Folder layout

New default root, auto-created on start:

```
<Downloads>/Any Video Downloader/
    Video/<title> [id].mp4
    Audio/<title> [id].mp3
    Playlists/<playlist title>/<title> [id].mp4
```

| Platform | Root |
|---|---|
| Termux / Android | `~/storage/shared/download/Any Video Downloader/` |
| Windows | `%USERPROFILE%\Downloads\Any Video Downloader\` |
| Linux / macOS | `~/Downloads/Any Video Downloader/` |

- Existing files stay where they are; only new downloads use the new layout.
- `-o/--out` still overrides for one run; I'd also make the settings line editable
  (today it only displays the folder).
- Playlist titles get sanitised and length-capped before becoming a folder name
  (they can contain `/`, emoji, or 300 characters).

---

## What you didn't ask for — and GitHub needs

I audited for Windows/Linux because that's the publishing goal. Real blockers found:

1. **`signal.SIGHUP` does not exist on Windows** → `AttributeError` during startup,
   and `loop.add_signal_handler()` is unsupported there too. Must be guarded.
2. Default folders and config dir are Termux-only (`~/storage/shared`,
   `~/.config/anyvideodownloader`) → Windows needs `%USERPROFILE%\Downloads` and
   `%APPDATA%`.
3. "Open" a finished file uses `termux-open`/`xdg-open` → Windows needs `os.startfile`.
4. ffmpeg + yt-dlp install is `pkg install` (Termux-only, guarded) → Windows/Linux
   users get nothing; needs a clear message and README instructions.
5. `python3` is not a command on Windows → ship `AVD.bat` and document `py app.py`.
   A `pyproject.toml` with a console script would let `pipx install .` work on all
   three platforms — the nicest option for a community release.
6. Publishing basics: README, LICENSE (MIT), screenshots, and an explicit
   "no cookies yet" note. yt-dlp is invoked as an external program (never bundled),
   so no licence conflict.
7. Cookies stay out of scope as you said — but the README should warn that YouTube
   increasingly demands sign-in ("confirm you're not a bot"), which the app already
   classifies correctly.

---

## Suggested staging

| Version | Contents |
|---|---|
| **v1.1** | quality list to 4K + `Best`, fps fix, audio-only (mp3/wav/keep), new folder layout, paste button, batch quality/audio in the add panel |
| **v1.2** | playlist picker + playlist folders + skip-already-downloaded |
| **v1.3** | cross-platform fixes + packaging + README/LICENSE → publish, Windows marked experimental until this lands |

Each stage gets the same treatment as v1.0: engine tests with a fake yt-dlp, UI pilot
tests, `./check.sh` green before I say it's done.

## Decisions I need from you

1. 4K container/audio: accept AV1/VP9 + Opus in `.mp4`, prefer `.mkv` above 1080p, or
   prefer h264 and only go higher when there is no 1080p offer?
2. Pure playlist URL with playlist unchecked: auto-open the picker (my proposal) or
   download the whole playlist literally?
3. Audio: keep `wav`, and add `keep original` + mp3 bitrate choice? (I recommend yes.)
4. Staging order above OK, and is `Best` (unbounded) a quality option you want?
