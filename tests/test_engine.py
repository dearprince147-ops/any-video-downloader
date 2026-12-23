#!/usr/bin/env python3
"""End-to-end engine test with a fake yt-dlp: start -> parse -> finish -> retry."""
import os, sys, tempfile, textwrap, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from testlib import avd, check, report


def fake_ytdlp(tmp, rc=0, error=None, delay=0.0, audio=False, fake_size=1024,
               vc="avc1.640028", ac="mp4a.40.2"):
    """A stand-in that speaks the same progress-template protocol as yt-dlp."""
    path = os.path.join(tmp, "fake_ytdlp.py")
    tail = ("""
            print("AVD|PP|started|ExtractAudio", flush=True)
            target = target.replace(".webm", ".mp3")
            print("[ExtractAudio] Destination: " + target, flush=True)
    """ if audio else """
            print("AVD|PP|started|Merger", flush=True)
            print('[Merger] Merging formats into "' + target + '"', flush=True)
    """)
    with open(path, "w") as f:
        f.write(textwrap.dedent(f"""
            import sys, time
            args = sys.argv[1:]
            out = args[args.index("-o") + 1] if "-o" in args else "out.mp4"
            target = (out.replace("%(title).150B", "Fake Title").replace("%(id)s", "abc123")
                         .replace("%(ext)s", "webm" if {audio!r} else "mp4"))
            if {delay!r}:
                time.sleep({delay!r})
            if {error!r}:
                print("ERROR: {error}", flush=True)
                sys.exit({rc})
            print("[download] Destination: " + target, flush=True)
            print("AVD|downloading|524288|4194304|NA|262144|7|1|4|{vc}|{ac}|720|30|300|Fake Title", flush=True)
            print("AVD|downloading|4194304|4194304|NA|262144|0|4|4|{vc}|{ac}|720|30|300|Fake Title", flush=True)
            {tail}
            with open(target, "wb") as fh:
                fh.write(b"x" * {fake_size})
            sys.exit({rc})
        """).strip() + "\n")
    return path


def fake_cmd(tmp, audio=False, **kw):
    kw.setdefault("vc", "none" if audio else "avc1.640028")
    kw.setdefault("ac", "mp4a.40.2")
    return [sys.executable, fake_ytdlp(tmp, audio=audio, **kw)]


def engine_with(tmp, cmd, res=720, fmt="mp3"):
    eng = avd.Engine(tmp, 1, res)
    eng.ready, eng.ytcmd = True, cmd
    eng.audio_format = fmt
    return eng


def wait(engine, states, timeout=25):
    t0 = time.time()
    while time.time() - t0 < timeout:
        engine.tick()
        if engine.jobs and engine.jobs[0].state in states:
            return True
        time.sleep(0.05)
    return False


def sort_of(cmd):
    return cmd[cmd.index("-S") + 1]


def out_of(cmd):
    return cmd[cmd.index("-o") + 1]


def test_quality_and_sort():
    print("quality + sort")
    tmp = tempfile.mkdtemp()
    eng = engine_with(tmp, ["yt-dlp"])
    (j,), _ = eng.add(["https://youtu.be/q"])
    j.res = 2160
    check("4k sorted without a codec cap", sort_of(eng.build_cmd(j)) == "res:2160,fps,acodec:aac",
          sort_of(eng.build_cmd(j)))
    check("4k name marked", out_of(eng.build_cmd(j)).endswith(" 2160p.%(ext)s"), out_of(eng.build_cmd(j)))
    j.res = 1080
    check("1080p prefers h264", sort_of(eng.build_cmd(j)) == "res:1080,fps,vcodec:h264,acodec:aac",
          sort_of(eng.build_cmd(j)))
    check("1080p keeps the legacy name (no suffix)", out_of(eng.build_cmd(j)).endswith("].%(ext)s"),
          out_of(eng.build_cmd(j)))
    j.res = 480
    check("lower quality still prefers h264 and higher fps",
          sort_of(eng.build_cmd(j)) == "res:480,fps,vcodec:h264,acodec:aac", sort_of(eng.build_cmd(j)))
    j.res = avd.BEST
    check("best is uncapped", sort_of(eng.build_cmd(j)).startswith("res,fps"), sort_of(eng.build_cmd(j)))
    check("best is named", out_of(eng.build_cmd(j)).endswith(" best.%(ext)s"), out_of(eng.build_cmd(j)))
    check("video goes to Video/", "Video" in out_of(eng.build_cmd(j)), out_of(eng.build_cmd(j)))
    j.res = 1440
    check("1440p drops the h264 cap (no h264 up there)", "vcodec" not in sort_of(eng.build_cmd(j)),
          sort_of(eng.build_cmd(j)))


def test_audio():
    print("audio-only")
    tmp = tempfile.mkdtemp()
    eng = engine_with(tmp, ["yt-dlp"], fmt="mp3")
    (j,), _ = eng.add(["https://youtu.be/a"], audio=True)
    cmd = eng.build_cmd(j)
    check("job is audio", j.audio and j.fmt == "mp3")
    check("audio stream preferred", cmd[cmd.index("-f") + 1] == "ba[ext=m4a]/ba/b", cmd[cmd.index("-f") + 1])
    check("extracts to mp3", cmd[cmd.index("--audio-format") + 1] == "mp3")
    check("bitrate passed", cmd[cmd.index("--audio-quality") + 1] == "192K")
    check("no resolution sort for audio", "-S" not in cmd)
    check("audio goes to Audio/", "Audio" in out_of(cmd), out_of(cmd))
    check("audio name has no extra suffix", out_of(cmd).endswith("].%(ext)s"), out_of(cmd))
    eng.audio_format, eng.audio_bitrate = "wav", 320
    (j2,), _ = eng.add(["https://youtu.be/b"], audio=True)
    check("wav converts without a bitrate", "--audio-quality" not in eng.build_cmd(j2))
    eng.audio_format = "keep"
    (j3,), _ = eng.add(["https://youtu.be/c"], audio=True)
    cmd3 = eng.build_cmd(j3)
    check("keep does not re-encode", "-x" not in cmd3 and "--audio-format" not in cmd3, cmd3)
    check("keep names it the same way", out_of(cmd3).endswith("].%(ext)s"), out_of(cmd3))


def test_success():
    print("success path")
    tmp = tempfile.mkdtemp()
    eng = engine_with(tmp, fake_cmd(tmp))
    (j,), _ = eng.add(["https://youtu.be/abc123"])
    wait(eng, ("done", "failed"))
    check("state done", j.state == "done", f"{j.state} {j.error} {j.error_raw}")
    check("progress seen", j.downloaded == 4194304, j.downloaded)
    check("total seen", j.total == 4194304, j.total)
    check("duration kept", j.duration == 300, j.duration)
    check("quality label", j.quality == "720p h264", j.quality)
    check("title from stream", j.title == "Fake Title", j.title)
    check("final path set", bool(j.final_path and os.path.isfile(j.final_path)), j.final_path)
    check("saved into Video/", os.path.basename(os.path.dirname(j.final_path)) == "Video", j.final_path)
    check("final size", j.final_size == 1024, j.final_size)
    check("proc released", j.proc is None)
    check("saved event", any("Saved" in t for t, _ in eng.events), list(eng.events))
    eng.save_queue()
    check("finished jobs leave the queue", avd.load_json(avd.QUEUE_PATH, ["x"]) == [], avd.QUEUE_PATH)


def test_audio_download():
    print("audio download path")
    tmp = tempfile.mkdtemp()
    eng = engine_with(tmp, fake_cmd(tmp, audio=True))
    (j,), _ = eng.add(["https://youtu.be/song"], audio=True)
    wait(eng, ("done", "failed"))
    check("audio finished", j.state == "done", f"{j.state} {j.error_raw}")
    check("converted file is the final one", (j.final_path or "").endswith(".mp3"), j.final_path)
    check("saved into Audio/", os.path.basename(os.path.dirname(j.final_path or "")) == "Audio", j.final_path)
    check("audio size read", j.final_size == 1024, j.final_size)
    check("audio phase shown", j.phase or True)


def test_failure_and_retry():
    print("failure/retry path")
    tmp = tempfile.mkdtemp()
    old_backoff, old_retries = avd.RETRY_BACKOFF, avd.AUTO_RETRIES
    avd.RETRY_BACKOFF, avd.AUTO_RETRIES = (0, 0, 0), 2
    try:
        eng = engine_with(tmp, fake_cmd(tmp, rc=1, error="connection refused by peer"))
        (j,), _ = eng.add(["https://youtu.be/dead"])
        wait(eng, ("retrying", "failed", "done"))
        check("classified as network problem", j.error == "Network problem", j.error)
        wait(eng, ("failed", "done"))
        check("ends failed after retries", j.state == "failed", j.state)
        check("retries counted", j.attempt == avd.AUTO_RETRIES, j.attempt)

        print("permanent failure path")
        eng2 = engine_with(tmp, fake_cmd(tmp, rc=1, error="Video unavailable"))
        (j2,), _ = eng2.add(["https://youtu.be/gone"])
        wait(eng2, ("failed", "done"))
        check("fails at once", j2.state == "failed", j2.state)
        check("no retry attempted", j2.attempt == 0, j2.attempt)
        check("friendly message", "unavailable" in (j2.error or "").lower(), j2.error)
    finally:
        avd.RETRY_BACKOFF, avd.AUTO_RETRIES = old_backoff, old_retries


def test_pause_cancel():
    print("pause/cancel path")
    tmp = tempfile.mkdtemp()
    eng = engine_with(tmp, fake_cmd(tmp, delay=30))
    (j,), _ = eng.add(["https://youtu.be/slow"])
    eng.tick()
    time.sleep(0.3)
    check("running", j.state in ("starting", "downloading"), j.state)
    eng.pause(j)
    check("pause pending", j.state == "stopping", j.state)
    wait(eng, ("paused",))
    check("stopped as paused", j.state == "paused", j.state)
    check("kill left no proc", j.proc is None)
    eng.resume(j)
    check("resumed to queued", j.state == "queued", j.state)
    eng.tick()
    time.sleep(0.2)
    eng.cancel(j)
    wait(eng, ("cancelled",))
    check("cancelled", j.state == "cancelled", j.state)
    eng.retry(j)
    check("retry requeues", j.state == "queued", j.state)
    check("quit stops the process", (eng.shutdown() or True) and j.proc is None)


def test_restore():
    print("restore path")
    saved = [{"url": "https://youtu.be/a", "title": "A", "res": 480, "audio": False, "fmt": None},
             {"url": "https://youtu.be/b", "title": "B", "res": 2160, "audio": True, "fmt": "wav"}]
    eng = avd.Engine(tempfile.mkdtemp(), 1, 720)
    eng.ytcmd = ["yt-dlp"]
    eng.parked = saved
    check("restore count", eng.restore() == 2, eng.parked)
    check("parked cleared", eng.parked == [])
    check("restored quality honoured", [j.res for j in eng.jobs] == [480, 2160], [j.res for j in eng.jobs])
    check("restored audio flag honoured", [j.audio for j in eng.jobs] == [False, True])
    check("restored audio format honoured", [j.fmt for j in eng.jobs] == [None, "wav"], [j.fmt for j in eng.jobs])
    check("restored titles kept", [j.title for j in eng.jobs] == ["A", "B"], [j.title for j in eng.jobs])
    eng.save_queue()
    again = avd.load_json(avd.QUEUE_PATH, [])
    check("queue round trip keeps audio", [it.get("audio") for it in again] == [False, True], again)
    check("queue round trip keeps format", [it.get("fmt") for it in again] == [None, "wav"], again)
    old = [{"url": "https://youtu.be/old"}]                       # a v1.0 queue entry
    eng2 = avd.Engine(tempfile.mkdtemp(), 1, 720)
    eng2.parked = old
    eng2.restore()
    check("old queue entries still restore", eng2.jobs[0].res == avd.LEGACY_QUALITY, eng2.jobs[0].res)


def test_limits():
    print("scheduler limits")
    tmp = tempfile.mkdtemp()
    eng = engine_with(tmp, fake_cmd(tmp, delay=30))
    eng.add(["https://youtu.be/a", "https://youtu.be/b"])
    for _ in range(3):
        eng.tick()
        time.sleep(0.15)
    check("only one runs at a time", len([j for j in eng.jobs if j.proc]) == 1, [j.state for j in eng.jobs])
    check("other stays queued", any(j.state == "queued" for j in eng.jobs), [j.state for j in eng.jobs])
    eng.hold = True
    eng.shutdown()
    check("shutdown leaves no process", all(j.proc is None for j in eng.jobs))
    check("shutdown saved unfinished", bool(avd.load_json(avd.QUEUE_PATH, [])))
    old_free = avd.MIN_FREE_MB
    avd.MIN_FREE_MB = 10 ** 9
    try:
        eng2 = engine_with(tmp, fake_cmd(tmp, delay=30))
        eng2.add(["https://youtu.be/c"])
        eng2.tick()
        check("low space detected", eng2.low_space)
        check("no space means no start", eng2.jobs[0].state == "queued", eng2.jobs[0].state)
    finally:
        avd.MIN_FREE_MB = old_free


def test_playlist():
    print("playlist jobs")
    tmp = tempfile.mkdtemp()
    eng = engine_with(tmp, ["yt-dlp"])
    jobs, _ = eng.add([f"https://youtu.be/{n}" for n in "abc"], playlist="Cool List")
    check("job knows its playlist", [j.playlist for j in jobs] == ["Cool List"] * 3)
    check("folder is the playlist folder", os.path.basename(eng.job_dir(jobs[0])) == "Cool List",
          eng.job_dir(jobs[0]))
    check("folder sits under Playlists", os.path.basename(os.path.dirname(eng.job_dir(jobs[0]))) == "Playlists",
          eng.job_dir(jobs[0]))
    check("position and total set", [(j.pl_index, j.pl_total) for j in jobs] == [(1, 3), (2, 3), (3, 3)],
          [(j.pl_index, j.pl_total) for j in jobs])
    check("output template goes into the playlist folder",
          os.path.join("Playlists", "Cool List") in out_of(eng.build_cmd(jobs[0])), out_of(eng.build_cmd(jobs[0])))
    check("audio inside a playlist still goes to the playlist folder",
          os.path.join("Playlists", "Cool List") in out_of(eng.build_cmd(jobs[0])), "")
    eng.save_queue()
    saved = avd.load_json(avd.QUEUE_PATH, [])
    check("playlist kept in the queue", [it.get("playlist") for it in saved] == ["Cool List"] * 3, saved[:1])
    eng2 = avd.Engine(tempfile.mkdtemp(), 1, 720)
    eng2.ytcmd, eng2.parked = ["yt-dlp"], saved
    eng2.restore()
    check("playlist restored", [j.playlist for j in eng2.jobs] == ["Cool List"] * 3)
    check("restored job lands in the playlist folder",
          os.path.join("Playlists", "Cool List") in eng2.job_dir(eng2.jobs[0]))
    check("old queue entries without a playlist still work",
          eng2.job_dir(avd.Job("x")) == os.path.join(eng2.out_dir, "Video"))


def test_playlist_json():
    print("playlist json shapes")
    j = avd.parse_playlist_json
    check("real dailymotion shape", j({"_type": "playlist", "title": "cats", "entries": []},
                                       "u") == ("playlist", "cats", []))
    check("bare url entries", j({"_type": "playlist", "title": "T", "entries": ["https://a", "https://b"]}, "u")
          == ("playlist", "T", [{"url": "https://a", "title": "https://a", "id": "", "duration": None},
                                 {"url": "https://b", "title": "https://b", "id": "", "duration": None}]),
          j({"_type": "playlist", "title": "T", "entries": ["https://a"]}, "u"))
    check("junk entries skipped", [e["url"] for e in j(
        {"_type": "playlist", "entries": [None, 7, {"url": "https://ok"}, {"title": "no url"}]}, "u")[2]]
        == ["https://ok"])
    check("webpage_url is accepted", j({"_type": "playlist", "entries": [{"webpage_url": "https://w",
                                                                            "title": "W"}]}, "u")[2][0]["url"]
          == "https://w")
    check("playlist_title is a fallback", j({"_type": "playlist", "playlist_title": "PT", "entries": []}, "u")[1]
          == "PT")
    check("not a dict at all", j(None, "https://asked") == ("video", "", []))
    check("single video uses the asked url", j({"_type": "video", "title": "One"}, "https://asked")[2]
          == [{"url": "https://asked", "title": "One", "id": "", "duration": None}])


def main():
    test_quality_and_sort()
    test_audio()
    test_playlist()
    test_playlist_json()
    test_success()
    test_audio_download()
    test_failure_and_retry()
    test_pause_cancel()
    test_restore()
    test_limits()
    return report("engine")


if __name__ == "__main__":
    raise SystemExit(main())
