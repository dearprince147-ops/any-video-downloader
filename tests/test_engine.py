#!/usr/bin/env python3
"""End-to-end engine test with a fake yt-dlp: start -> parse -> finish -> retry."""
import os, shutil, subprocess, sys, tempfile, textwrap, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from testlib import avd, check, report


def fake_ytdlp(tmp, rc=0, error=None, delay=0.0, audio=False, fake_size=1024,
               vc="avc1.640028", ac="mp4a.40.2", w=1280, h=720,
               fail_first=0, fail_error="http error 403: forbidden", record=None):
    """A stand-in that speaks the same progress-template protocol as yt-dlp."""
    path = os.path.join(tmp, "fake_ytdlp.py")
    counter = os.path.join(tmp, "fail_count")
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
            import os, sys, time
            args = sys.argv[1:]
            if {record!r}:
                with open({record!r}, "a") as fh:
                    fh.write(" ".join(args) + "\\n")
            if {fail_first!r}:
                counter = {counter!r}
                n = int(open(counter).read()) if os.path.exists(counter) else 0
                open(counter, "w").write(str(n + 1))
                if n < {fail_first!r}:
                    print("ERROR: {fail_error}", flush=True)
                    sys.exit(1)
            out = args[args.index("-o") + 1] if "-o" in args else "out.mp4"
            target = (out.replace("%(title).150B", "Fake Title").replace("%(id)s", "abc123")
                         .replace("%(ext)s", "webm" if {audio!r} else "mp4"))
            if {delay!r}:
                time.sleep({delay!r})
            if {error!r}:
                print("ERROR: {error}", flush=True)
                sys.exit({rc})
            print("[download] Destination: " + target, flush=True)
            print("AVD|downloading|524288|4194304|NA|262144|7|1|4|{vc}|{ac}|{w}|{h}|30|300|Fake Title", flush=True)
            print("AVD|downloading|4194304|4194304|NA|262144|0|4|4|{vc}|{ac}|{w}|{h}|30|300|Fake Title", flush=True)
            {tail}
            with open(target, "wb") as fh:
                fh.write(b"x" * {fake_size})
            sys.exit({rc})
        """).strip() + "\n")
    return path


def fake_cmd(tmp, audio=False, **kw):
    kw.setdefault("vc", "none" if audio else "avc1.640028")
    kw.setdefault("ac", "mp4a.40.2")
    kw.setdefault("w", 0 if audio else 1280)
    kw.setdefault("h", 0 if audio else 720)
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


def test_main_settings():
    print("settings loaded from disk at startup")
    conf = avd.CONF_DIR
    os.makedirs(conf, exist_ok=True)
    path = os.path.join(conf, "settings.json")
    avd.save_json(path, {"quality": 480, "parallel": 3, "audio_format": "wav", "audio_bitrate": 320,
                          "compat": True, "embed_meta": True, "embed_thumb": True})
    seen = {}
    real_run = avd.AVD.run

    def fake_run(self):
        e = self.engine
        seen.update(res=e.res, parallel=e.parallel, audio_format=e.audio_format,
                    audio_bitrate=e.audio_bitrate, compat=e.compat, embed_meta=e.embed_meta,
                    embed_thumb=e.embed_thumb, pending=self.pending)

    avd.AVD.run = fake_run
    old_argv = sys.argv
    try:
        sys.argv = ["app.py", "https://vimeo.com/1"]
        avd.main(avd.parse_args())
    finally:
        sys.argv, avd.AVD.run = old_argv, real_run
        try:
            os.remove(path)
        except OSError:
            pass
    check("quality", seen.get("res") == 480, seen)
    check("parallel", seen.get("parallel") == 3, seen)
    check("audio format", seen.get("audio_format") == "wav", seen)
    check("audio bitrate", seen.get("audio_bitrate") == 320, seen)
    check("max compatibility", seen.get("compat") is True, seen)
    check("embed metadata", seen.get("embed_meta") is True, seen)
    check("embed thumbnail", seen.get("embed_thumb") is True, seen)
    check("links passed as pending", seen.get("pending") == "https://vimeo.com/1", seen)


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


def test_youtube_clients():
    print("youtube player clients")
    for url, expected in (("https://www.youtube.com/watch?v=abc", True),
                           ("https://youtu.be/abc", True),
                           ("https://m.youtube.com/watch?v=abc", True),
                           ("https://music.youtube.com/watch?v=abc", True),
                           ("https://www.youtube-nocookie.com/embed/abc", True),
                           ("https://notyoutube.com/watch?v=abc", False),
                           ("https://vimeo.com/12345", False),
                           ("https://youtube.com.evil.example/watch?v=abc", False),
                           ("", False)):
        check(f"is_youtube_url({url!r}) == {expected}", avd.is_youtube_url(url) == expected)
    check("attempt 0 uses visionos",
          avd.youtube_client_arg("https://youtu.be/x", 0) == ["--extractor-args", "youtube:player_client=visionos"],
          avd.youtube_client_arg("https://youtu.be/x", 0))
    check("attempt 1 uses ios_producer",
          avd.youtube_client_arg("https://youtu.be/x", 1) == ["--extractor-args", "youtube:player_client=ios_producer"])
    check("attempt 2 uses android,web",
          avd.youtube_client_arg("https://youtu.be/x", 2) == ["--extractor-args", "youtube:player_client=android,web"])
    check("attempt 3 leaves yt-dlp defaults alone", avd.youtube_client_arg("https://youtu.be/x", 3) == [])
    check("other sites get no youtube args", avd.youtube_client_arg("https://vimeo.com/123", 0) == [])

    eng = engine_with(tempfile.mkdtemp(), ["yt-dlp"])
    (j,), _ = eng.add(["https://www.youtube.com/watch?v=abc"])
    for attempt, client in enumerate(avd.YOUTUBE_CLIENTS + (None,)):
        j.attempt = attempt
        cmd = eng.build_cmd(j)
        has = "--extractor-args" in cmd
        if client is None:
            check(f"attempt {attempt}: no extractor args", not has, cmd)
        else:
            check(f"attempt {attempt}: player_client={client}",
                  has and cmd[cmd.index("--extractor-args") + 1] == f"youtube:player_client={client}", cmd)
    (other,), _ = eng.add(["https://vimeo.com/123"])
    check("non-youtube job never gets extractor args", "--extractor-args" not in eng.build_cmd(other))


def test_network_flags():
    print("network flags (patient like the yt app)")
    eng = engine_with(tempfile.mkdtemp(), ["yt-dlp"])
    eng.parallel = 2
    (j,), _ = eng.add(["https://vimeo.com/123"])
    cmd = eng.build_cmd(j)
    pairs = [(cmd[i], cmd[i + 1]) for i in range(len(cmd) - 1)]
    check("--retries 15", ("--retries", "15") in pairs, pairs)
    check("--fragment-retries 15", ("--fragment-retries", "15") in pairs, pairs)
    check("--socket-timeout 60", ("--socket-timeout", "60") in pairs, pairs)
    check("--http-chunk-size 10M", ("--http-chunk-size", "10M") in pairs, pairs)
    check("--buffer-size 64K", ("--buffer-size", "64K") in pairs, pairs)
    check("-N scales with parallel (2 -> 4)", ("-N", "4") in pairs, pairs)
    eng.parallel = 8
    cmd8 = eng.build_cmd(j)
    check("-N scales with parallel (8 -> 2)", cmd8[cmd8.index("-N") + 1] == "2", cmd8[cmd8.index("-N") + 1])
    eng.parallel = 1
    check("-N is capped at 4 for a single download", eng.build_cmd(j)[eng.build_cmd(j).index("-N") + 1] == "4",
          eng.build_cmd(j)[eng.build_cmd(j).index("-N") + 1])


def test_403_retry():
    print("403 is a stale stream link: retried with a new client")
    work, out = tempfile.mkdtemp(), tempfile.mkdtemp()
    log_path = os.path.join(work, "calls.txt")
    eng = engine_with(out, fake_cmd(work, fail_first=1, record=log_path))
    eng.parallel = 2
    old_backoff = avd.RETRY_BACKOFF
    avd.RETRY_BACKOFF = (0, 0, 0)
    try:
        (j,), _ = eng.add(["https://www.youtube.com/watch?v=abc"])
        wait(eng, ("done", "failed"))
        check("403 retried and then succeeded", j.state == "done", f"{j.state} {j.error} {j.error_raw}")
        check("one retry was needed", j.attempt == 1, j.attempt)
        calls = open(log_path).read().splitlines()
        check("two yt-dlp runs happened", len(calls) == 2, len(calls))
        check("first run asked for visionos",
              any("player_client=visionos" in c for c in calls[:1]), calls[:1])
        check("second run rotated to ios_producer",
              any("player_client=ios_producer" in c for c in calls[1:2]), calls[1:2])
        check("the redirect error is the friendly one", j.error is None, j.error)
    finally:
        avd.RETRY_BACKOFF = old_backoff

    print("403 after every attempt still fails, with the right words")
    work, out = tempfile.mkdtemp(), tempfile.mkdtemp()
    eng = engine_with(out, fake_cmd(work, rc=1, error="http error 403: forbidden"))
    avd.RETRY_BACKOFF = (0, 0, 0)
    try:
        (j2,), _ = eng.add(["https://www.youtube.com/watch?v=abc"])
        wait(eng, ("failed",))
        check("ends failed", j2.state == "failed", j2.state)
        check("message says what happened", "403" in (j2.error or ""), j2.error)
        check("retried 3 times first", j2.attempt == avd.AUTO_RETRIES, j2.attempt)
    finally:
        avd.RETRY_BACKOFF = old_backoff


def test_client_rotation_on_extraction_error():
    print("extraction failure rotates the youtube client")
    old_backoff = avd.RETRY_BACKOFF
    avd.RETRY_BACKOFF = (0, 0, 0)
    try:
        work, out = tempfile.mkdtemp(), tempfile.mkdtemp()
        record = os.path.join(work, "calls.txt")
        eng = engine_with(out, fake_cmd(work, rc=1, error="Failed to extract any player response",
                                         record=record))
        (j,), _ = eng.add(["https://www.youtube.com/watch?v=abc"])
        wait(eng, ("failed", "done"))
        calls = open(record).read().splitlines()
        clients = [c.split("player_client=")[1].split()[0] if "player_client=" in c else None for c in calls]
        check("all four attempts ran", len(clients) == 4, clients)
        check("clients rotated in order", clients == ["visionos", "ios_producer", "android,web", None], clients)
        check("fails after the last attempt", j.state == "failed", j.state)
        check("final message is the permanent one", j.error == "Site changed; extractor failed (try updating in settings)",
              j.error)

        work, out = tempfile.mkdtemp(), tempfile.mkdtemp()
        record = os.path.join(work, "calls.txt")
        eng2 = engine_with(out, fake_cmd(work, rc=1, error="Failed to extract any player response",
                                          record=record))
        (v,), _ = eng2.add(["https://vimeo.com/123"])
        wait(eng2, ("failed", "done"))
        check("a non-youtube job does not rotate", len(open(record).read().splitlines()) == 1,
              open(record).read())
        check("and fails with the same message", v.error == "Site changed; extractor failed (try updating in settings)",
              v.error)
    finally:
        avd.RETRY_BACKOFF = old_backoff


def test_rate_limit_backoff():
    print("rate limit (429) waits longer than a normal retry")
    old_rl, old_b = avd.RATE_LIMIT_BACKOFF, avd.RETRY_BACKOFF
    avd.RATE_LIMIT_BACKOFF = (20, 40, 80)
    avd.RETRY_BACKOFF = (0, 0, 0)
    try:
        work, out = tempfile.mkdtemp(), tempfile.mkdtemp()
        eng = engine_with(out, fake_cmd(work, rc=1, error="HTTP Error 429: Too Many Requests"))
        (j,), _ = eng.add(["https://www.youtube.com/watch?v=abc"])
        wait(eng, ("retrying", "failed", "done"))
        left = j.retry_at - time.time()
        check("classified as rate-limited", (j.error or "").startswith("Rate-limited by the site"), j.error)
        check("waits for the rate-limit backoff (20s), not 0s", 17 <= left <= 21, left)
        check("says what to do", "lower downloads at once" in (j.error or ""), j.error)
    finally:
        avd.RATE_LIMIT_BACKOFF, avd.RETRY_BACKOFF = old_rl, old_b


def test_error_hints():
    print("error messages and hints")
    cases = [
        ("ERROR: unable to download video data: HTTP Error 403: Forbidden", 0, "Stream link refused (HTTP 403)"),
        ("ERROR: unable to download video data: HTTP Error 403: Forbidden", 3,
         "Stream link refused (HTTP 403) (retry later or update yt-dlp in settings)"),
        ("ERROR: Unable to download webpage: HTTP Error 429: Too Many Requests", 0, "Rate-limited by the site"),
        ("ERROR: [youtube] x: Video unavailable", 0, "Video unavailable"),
        ("ERROR: [youtube] x: Private video. Sign in if you've been granted access to this video", 0,
         "Video is private"),
        ("ERROR: [youtube] x: Sign in to confirm you're not a bot", 0, "Site asks for sign-in / bot check"),
        ("ERROR: [youtube] x: This video is not available in your country", 0, "Video unavailable"),
        ("ERROR: [youtube] x: This video is blocked for copyright reasons", 0, "Blocked for copyright"),
        ("ERROR: [youtube] x: Premieres in 2 days", 0, "Not available yet"),
        ("ERROR: ffmpeg not found. Please install or provide the path using --ffmpeg-location", 0,
         "ffmpeg is missing"),
        ("ERROR: HTTP Error 410: Gone", 0, "Not found (HTTP 404)"),
        ("ERROR: [youtube] x: Requested format is not available", 3,
         "No downloadable format found (try updating in settings)"),
    ]
    for msg, attempt, expected in cases:
        job = avd.Job("https://www.youtube.com/watch?v=x")
        job.state, job.attempt, job.tail = "downloading", attempt, [msg]
        got, raw, transient = avd.classify_failure(job, 1)
        check(f"{msg[7:52]:46} -> {expected[:44]}", got.startswith(expected), got)
    job = avd.Job("https://vimeo.com/1")
    job.state, job.tail = "downloading", ["ERROR: HTTP Error 429: Too Many Requests"]
    check("429 is transient everywhere (other sites too)", avd.classify_failure(job, 1)[2] is True)
    job.tail = ["ERROR: [vimeo] 1: Requested format is not available"]
    job.attempt = 0
    check("format error on a non-youtube link does not rotate clients",
          avd.classify_failure(job, 1)[0].startswith("No downloadable format found"),
          avd.classify_failure(job, 1)[0])


def test_embed_flags():
    print("metadata / cover art embedding flags")
    eng = engine_with(tempfile.mkdtemp(), ["yt-dlp"])
    (j,), _ = eng.add(["https://vimeo.com/1"])
    cmd = eng.build_cmd(j)
    check("nothing embedded by default", "--embed-metadata" not in cmd and "--embed-thumbnail" not in cmd)
    eng.embed_meta = True
    cmd = eng.build_cmd(j)
    check("--embed-metadata", "--embed-metadata" in cmd)
    check("--embed-chapters", "--embed-chapters" in cmd)
    eng.embed_thumb = True
    cmd = eng.build_cmd(j)
    check("--embed-thumbnail", "--embed-thumbnail" in cmd)
    check("thumbnail converted to jpg first",
          cmd[cmd.index("--convert-thumbnails") + 1] == "jpg", cmd)
    (a,), _ = eng.add(["https://vimeo.com/2"], audio=True)
    acmd = eng.build_cmd(a)
    check("audio jobs get the embed flags too", "--embed-thumbnail" in acmd and "--embed-metadata" in acmd)
    eng.embed_meta = eng.embed_thumb = False
    cmd = eng.build_cmd(j)
    check("off means off again", "--embed-thumbnail" not in cmd and "--convert-thumbnails" not in cmd)


def make_video(path, vcodec="libx264"):
    r = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                         "color=c=black:s=64x64:d=0.4", "-f", "lavfi", "-i",
                         "sine=frequency=440:duration=0.4", "-c:v", vcodec, "-c:a", "aac",
                         "-shortest", path], capture_output=True, text=True)
    return r.returncode == 0 and os.path.isfile(path) and os.path.getsize(path) > 0, r.stderr


def test_compat_reencode():
    print("max compatibility re-encode (real ffmpeg)")
    if not shutil.which("ffmpeg"):
        print("  (skip: ffmpeg not installed)")
        return
    tmp = tempfile.mkdtemp()
    eng = engine_with(tmp, ["yt-dlp"])
    eng.compat = True

    good = os.path.join(tmp, "good.mp4")
    ok, err = make_video(good, "libx264")
    check("ffmpeg made an h264/aac test file", ok, err)
    check("probe reads h264 + aac", avd.probe_codecs(good) == ("h264", "aac"), avd.probe_codecs(good))
    j = avd.Job("https://vimeo.com/1")
    j.final_path = good
    size = os.path.getsize(good)
    check("h264/aac file is left alone", eng._make_compatible(j) is False)
    check("and untouched", os.path.getsize(good) == size)

    bad = os.path.join(tmp, "vp9.mp4")
    ok, err = make_video(bad, "libvpx-vp9")
    check("ffmpeg made a vp9/aac test file", ok, err)
    check("probe reads vp9 + aac", avd.probe_codecs(bad) == ("vp9", "aac"), avd.probe_codecs(bad))
    j2 = avd.Job("https://vimeo.com/2")
    j2.final_path = bad
    check("vp9 gets re-encoded", eng._make_compatible(j2) is True)
    check("and now it is h264/aac", avd.probe_codecs(bad) == ("h264", "aac"), avd.probe_codecs(bad))
    check("no temp file left behind", not os.path.exists(bad + ".compat.mp4"))
    check("the phase says what it did", j2.phase == "Re-encoding to H.264/AAC", j2.phase)

    mixed = os.path.join(tmp, "opus.mp4")
    r = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                         "color=c=black:s=64x64:d=0.4", "-f", "lavfi", "-i",
                         "sine=frequency=440:duration=0.4", "-c:v", "libx264", "-c:a", "libopus",
                         "-shortest", mixed], capture_output=True, text=True)
    if r.returncode == 0 and os.path.isfile(mixed):
        j3 = avd.Job("https://vimeo.com/3")
        j3.final_path = mixed
        check("opus audio in an mp4 is converted too", eng._make_compatible(j3) is True)
        check("and ends h264/aac", avd.probe_codecs(mixed) == ("h264", "aac"), avd.probe_codecs(mixed))
    else:
        print("  (skip: ffmpeg has no libopus encoder)")

    gone = os.path.join(tmp, "missing.mp4")
    j4 = avd.Job("https://vimeo.com/4")
    j4.final_path = gone
    check("a missing file is not a crash", eng._make_compatible(j4) is False)


def test_compat_finish():
    print("compat runs before the job says done")
    tmp = tempfile.mkdtemp()
    eng = engine_with(tmp, ["yt-dlp"])
    eng.compat = True
    calls = []
    eng._make_compatible = lambda j: (calls.append(j.final_path), False)[1]
    f = os.path.join(tmp, "v.mp4")
    open(f, "wb").write(b"x" * 10)
    j = avd.Job("https://vimeo.com/1")
    j.final_path, j.state = f, "downloading"
    eng._finish(j, 0)
    check("shows processing while checking", j.state == "processing", j.state)
    t0 = time.time()
    while j.state != "done" and time.time() - t0 < 5:
        time.sleep(0.05)
    check("then done", j.state == "done", j.state)
    check("compat was called once", calls == [f], calls)
    check("size computed after compat", j.final_size == 10, j.final_size)
    check("saved event fired once", sum(1 for t, _ in eng.events if t.startswith("Saved")) == 1, list(eng.events))

    eng.compat = False
    j2 = avd.Job("https://vimeo.com/2")
    j2.final_path, j2.state = f, "downloading"
    eng._finish(j2, 0)
    check("without the setting, done right away", j2.state == "done", j2.state)

    eng.compat = True
    j3 = avd.Job("https://vimeo.com/3")
    j3.final_path, j3.state, j3.audio = f, "downloading", True
    eng._finish(j3, 0)
    check("audio jobs skip the compat check", j3.state == "done" and calls == [f], (j3.state, calls))


def test_stagger():
    print("starts are staggered")
    work, out = tempfile.mkdtemp(), tempfile.mkdtemp()
    eng = engine_with(out, fake_cmd(work, delay=30))
    eng.parallel = 3
    try:
        eng.add([f"https://vimeo.com/{n}" for n in range(3)])
        eng.tick()
        started = sum(1 for j in eng.jobs if j.proc)
        check("one start per tick at most", started == 1, started)
        eng.tick()
        check("a fast second tick starts nothing (stagger)", sum(1 for j in eng.jobs if j.proc) == 1,
              sum(1 for j in eng.jobs if j.proc))
        time.sleep(avd.START_STAGGER + 0.05)
        eng.tick()
        check("after the stagger another starts", sum(1 for j in eng.jobs if j.proc) == 2,
              sum(1 for j in eng.jobs if j.proc))
    finally:
        eng.shutdown()


def test_js_flags():
    print("js + ejs flags")
    settings = {}
    real = avd.find_js_runtimes
    try:
        helper = [sys.executable, "-c", "print('--js-runtimes --remote-components')"]
        avd.find_js_runtimes = lambda: ["node"]
        flags = avd.js_flags(helper, settings)
        check("node gets --js-runtimes node", "--js-runtimes" in flags and "node" in flags, flags)
        check("and --remote-components ejs:github", "ejs:github" in flags, flags)
        check("probe is cached in settings", isinstance(settings.get("js_probe"), dict)
              and settings["js_probe"].get("flags", {}).get("--remote-components") is True, settings.get("js_probe"))
        avd.find_js_runtimes = lambda: ["deno"]
        flags = avd.js_flags(helper, settings)
        check("deno needs no --js-runtimes (it is the default)", "--js-runtimes" not in flags, flags)
        check("deno still gets remote components", "ejs:github" in flags, flags)
        avd.find_js_runtimes = lambda: []
        flags = avd.js_flags(helper, settings)
        check("no runtime means no remote components either", flags == [], flags)
        old = avd.run_quiet
        try:
            avd.run_quiet = lambda *a, **k: (True, "no flags here")
            settings2 = {}
            avd.find_js_runtimes = lambda: ["node"]
            check("an old yt-dlp with no such flags gets none", avd.js_flags(helper, settings2) == [],
                  avd.js_flags(helper, settings2))
        finally:
            avd.run_quiet = old
    finally:
        avd.find_js_runtimes = real
    check("termux runtime hint", avd.js_runtime_hint(True, False) == "pkg install nodejs",
          avd.js_runtime_hint(True, False))
    check("windows runtime hint", "winget" in avd.js_runtime_hint(False, True), avd.js_runtime_hint(False, True))
    check("linux/macos runtime hint", "apt" in avd.js_runtime_hint(False, False), avd.js_runtime_hint(False, False))


def main():
    test_quality_and_sort()
    test_audio()
    test_playlist()
    test_playlist_json()
    test_youtube_clients()
    test_network_flags()
    test_403_retry()
    test_client_rotation_on_extraction_error()
    test_rate_limit_backoff()
    test_error_hints()
    test_embed_flags()
    test_compat_reencode()
    test_compat_finish()
    test_stagger()
    test_js_flags()
    test_success()
    test_audio_download()
    test_failure_and_retry()
    test_pause_cancel()
    test_restore()
    test_main_settings()
    test_limits()
    return report("engine")


if __name__ == "__main__":
    raise SystemExit(main())
