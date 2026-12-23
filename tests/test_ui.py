#!/usr/bin/env python3
"""Pilot tests: the Textual interface mounts, every card state renders, keys work."""
import asyncio, os, sys, tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from testlib import OPENED, avd, check, report

avd.prepare = lambda *a, **k: None          # no first-run installs during the test


def make_app(tmp, res=720, parallel=2):
    eng = avd.Engine(tmp, parallel, res)
    eng.ytcmd = ["yt-dlp"]                  # never ready: nothing is spawned
    upd = avd.Updater(eng, {})
    return avd.AVD(eng, upd, {}, "skip"), eng, upd


def test_parse():
    print("progress parsing")
    eng = avd.Engine(tempfile.mkdtemp(), 2, 720)
    eng.ytcmd = ["yt-dlp"]
    (job,), _ = eng.add(["https://youtu.be/abc123"])
    job.state = "downloading"
    eng._parse(job, 'AVD|downloading|1048576|10485760|NA|500000|19|NA|NA|avc1.640028|mp4a.40.2|1920|1080|30|612|'
                     'Some | Video: "Title"')
    check("downloaded bytes", job.downloaded == 1048576, job.downloaded)
    check("total bytes", job.total == 10485760, job.total)
    check("duration parsed", job.duration == 612, job.duration)
    check("quality label", job.quality == "1080p h264", job.quality)
    check("kind from codecs", job.kind == "both", job.kind)
    check("title cleaned", job.title == 'Some | Video: "Title"', job.title)
    job.res = 480
    cmd = eng.build_cmd(job)
    check("quality in command", "res:480," in " ".join(cmd), " ".join(cmd))
    check("format flag", cmd[cmd.index("-f") + 1] == avd.FORMAT, cmd[cmd.index("-f") + 1])
    check("size suffix in output name", "%(id)s] 480p." in " ".join(cmd), " ".join(cmd))
    check("h264 preferred below 1080p", "vcodec:h264" in cmd[cmd.index("-S") + 1], cmd[cmd.index("-S") + 1])
    eng._parse(job, "[download] Destination: /x/Title [abc].f137.mp4")
    check("fragment path not treated as final", job.final_path.endswith(".f137.mp4"))
    eng._parse(job, '[Merger] Merging formats into "/x/Title [abc].mp4"')
    check("merge sets processing", job.state == "processing" and job.phase == "Merging video + audio", job.phase)
    eng._parse(job, "AVD|PP|started|MoveFiles")
    check("postprocessor phase", job.phase == "Finalizing file", job.phase)
    eng._parse(job, "ERROR: unable to download webpage: timed out")
    check("error kept in tail", any(l.startswith("ERROR") for l in job.tail), list(job.tail))
    eng._parse(job, "Resuming download at byte 4096")
    check("resume note", "4.0 KB" in (job.note or ""), job.note)

    print("portrait / Shorts labels")

    def label_for(w, h, vc="avc1.640028", ac="mp4a.40.2", fps=30):
        eng2 = avd.Engine(tempfile.mkdtemp(), 2, 720)
        eng2.ytcmd = ["yt-dlp"]
        (j,), _ = eng2.add(["https://youtu.be/abc"])
        j.state = "downloading"
        eng2._parse(j, f"AVD|downloading|100|200|NA|10|1|1|1|{vc}|{ac}|{w}|{h}|{fps}|60|Title")
        return j.quality

    check("portrait Short 1080x1920 is 1080p, not 1920p", label_for(1080, 1920) == "1080p h264",
          label_for(1080, 1920))
    check("landscape 1920x1080 is 1080p", label_for(1920, 1080) == "1080p h264", label_for(1920, 1080))
    check("720p60 stays 60", label_for(1280, 720, fps=60) == "720p60 h264", label_for(1280, 720, fps=60))
    check("4K is 2160p", label_for(3840, 2160) == "2160p h264", label_for(3840, 2160))
    check("audio has no resolution label", label_for(0, 0, vc="none") is None, label_for(0, 0, vc="none"))


async def test_ui():
    print("ui")
    app, eng, upd = make_app(tempfile.mkdtemp())
    async with app.run_test(size=(90, 26)) as pilot:
        await pilot.pause()
        check("dashboard mounted", app.dash.is_mounted)
        app.add_links("https://youtu.be/one https://youtu.be/two")
        await pilot.pause()
        check("two jobs added", len(eng.jobs) == 2, len(eng.jobs))
        check("cards mounted", len(app.dash.cards) == 2, len(app.dash.cards))
        check("nothing spawned while not ready", all(j.proc is None for j in eng.jobs))
        app.add_links("https://youtu.be/one")
        await pilot.pause()
        check("duplicate rejected", len(eng.jobs) == 2, len(eng.jobs))
        for state in avd.ALL_STATES:                     # every card state must render
            eng.jobs[0].state = state
            app.dash.sync()
        for fmt in ("mp3", "wav", "keep"):                 # audio labels too
            eng.jobs[0].audio, eng.jobs[0].fmt = True, fmt
            app.dash.sync()
        eng.jobs[0].audio, eng.jobs[0].fmt = False, None
        eng.jobs[0].playlist, eng.jobs[0].pl_index, eng.jobs[0].pl_total = "Cool List", 2, 7
        app.dash.sync()                                       # playlist label on a card
        eng.jobs[0].playlist = None
        await pilot.pause()
        check("no error screen", app.is_running and not app.screen.__class__.__name__.endswith("ErrorScreen"))
        check("every state painted", len(app.dash.cards) == 2)

        eng.jobs[0].state, eng.jobs[0].final_size = "done", 12345
        eng.jobs[0].final_path = __file__
        eng.jobs[1].state, eng.jobs[1].error_raw = "failed", "boom"
        app.dash.sync()
        await pilot.pause()
        await pilot.press("down", "up", "left", "right", "space")
        await pilot.press("plus", "minus", "t", "p", "r")
        await pilot.pause()
        check("slots change saved", app.settings.get("parallel") in range(1, avd.MAX_PARALLEL + 1), app.settings)

        app.dash.select(eng.jobs[1])                     # a failed job: removing asks first
        await pilot.press("x")
        await pilot.pause()
        check("confirm screen", isinstance(app.screen, avd.ConfirmScreen), type(app.screen).__name__)
        await pilot.press("n")
        await pilot.pause()
        check("confirm dismissed", not isinstance(app.screen, avd.ConfirmScreen))

        await pilot.press("a")
        await pilot.pause()
        check("add screen", isinstance(app.screen, avd.AddScreen))
        field = app.screen.query_one(avd.LinkInput)
        field.value = "https://first"
        event = type("E", (), {"text": "https://a\nhttps://b\nhttps://c", "prevent_default": lambda s: None,
                               "stop": lambda s: None})()
        field._on_paste(event)
        check("multi-line paste flattened onto one line", "\n" not in field.value and field.value.count("http") == 4,
              field.value)
        field.value = ""
        app.screen.query_one(avd.Segmented).choose(True)   # the audio toggle
        check("add screen has an audio toggle", app.screen.audio is True, app.screen.audio)
        real_clipboard, avd.read_clipboard = avd.read_clipboard, lambda: "https://youtu.be/fromclip\nhttps://x"
        try:
            await pilot.click("#paste")
            await pilot.pause()
            check("paste button fills the field", field.value.count("http") == 2 and "\n" not in field.value,
                  field.value)
        finally:
            avd.read_clipboard = real_clipboard
        await pilot.press("enter")
        await pilot.pause()
        check("audio job queued from the add screen",
              any(j.audio and j.fmt == eng.audio_format for j in eng.jobs),
              [(j.url, j.audio, j.fmt) for j in eng.jobs])
        await pilot.pause()

        await pilot.press("s")
        await pilot.pause()
        check("settings screen", isinstance(app.screen, avd.SettingsScreen))
        for state in ("idle", "checking", "current", "available", "waiting", "installing", "updated",
                      "failed", "offline"):
            upd.state = state
            upd.latest = "9.9.9"
            app.screen.refresh_update()                  # every updater state must render
        await pilot.pause()
        select = app.screen.query_one("#quality", avd.Select)
        values = [value for _prompt, value in select._options]
        check("quality dropdown offers 4K and Best", 2160 in values and avd.BEST in values, values)
        select.value = 2160
        await pilot.pause()
        check("quality changed and saved", app.engine.res == 2160 and app.settings.get("quality") == 2160,
              app.settings)
        select.value = avd.BEST
        await pilot.pause()
        check("Best selectable and saved", app.engine.res == avd.BEST and app.settings.get("quality") == avd.BEST,
              app.settings)
        app.dash.sync()                                   # the top bar must render "Best"
        select.value = 720
        await pilot.pause()
        await pilot.press("down", "right")                # next row down is parallel
        await pilot.pause()
        check("parallel changed and saved", app.settings.get("parallel") == app.engine.parallel, app.settings)
        await pilot.press("down", "right")                # then audio format
        await pilot.pause()
        check("audio format changed and saved",
              app.engine.audio_format in avd.AUDIO_FORMATS
              and app.settings.get("audio_format") == app.engine.audio_format, app.settings)
        await pilot.press("down", "right")                # then mp3 bitrate
        await pilot.pause()
        check("audio bitrate changed and saved",
              app.engine.audio_bitrate in avd.AUDIO_BITRATES
              and app.settings.get("audio_bitrate") == app.engine.audio_bitrate, app.settings)
        segs = list(app.screen.query(avd.Segmented))
        check("settings shows every option row", len(segs) == 7, len(segs))
        for idx, attr in ((4, "compat"), (5, "embed_meta"), (6, "embed_thumb")):
            segs[idx].choose(True)
            await pilot.pause()
            check(f"{attr} can be turned on and saved",
                  getattr(app.engine, attr) is True and app.settings.get(attr) is True, app.settings)
            segs[idx].choose(False)
            await pilot.pause()
            check(f"{attr} can be turned off",
                  getattr(app.engine, attr) is False and app.settings.get(attr) is False, app.settings)
        await pilot.press("escape")
        await pilot.pause()
        check("settings closed", not isinstance(app.screen, avd.SettingsScreen))

        await pilot.press("?")
        await pilot.pause()
        check("help screen", isinstance(app.screen, avd.HelpScreen))
        await pilot.press("escape")
        await pilot.pause()
        check("help closed", not isinstance(app.screen, avd.HelpScreen))

        await pilot.press("u")                           # restore with nothing parked
        await pilot.pause()
        eng.parked = [{"url": "https://youtu.be/parked", "title": "P", "res": 480}]
        app.dash.sync()
        await pilot.pause()
        await pilot.press("u")
        await pilot.pause()
        check("restore added the parked job", any(j.url == "https://youtu.be/parked" for j in eng.jobs))
        check("still running", app.is_running)

        print("taps")
        welcome = app.dash.query_one(avd.Welcome)
        welcome.on_click()
        await pilot.pause()
        check("tapping the welcome panel opens add", isinstance(app.screen, avd.AddScreen),
              type(app.screen).__name__)
        await pilot.press("escape")
        await pilot.pause()
        await pilot.click(avd.JobCard)
        await pilot.pause()
        check("tapping a card selects it", app.dash.selected is not None)
        hint = list(app.dash.query(avd.Hint))[0]
        before = len(OPENED)
        await hint.on_click()
        await pilot.pause()
        check("tapping the done job's hint calls the opener (recorded, not launched)",
              len(OPENED) == before + 1 and OPENED[-1] == __file__, (before, OPENED))
        check("still running", app.is_running)


async def test_quit_confirm():
    print("quit")
    app, eng, upd = make_app(tempfile.mkdtemp())
    async with app.run_test(size=(90, 26)) as pilot:
        await pilot.pause()
        eng.ready = False                                # a queued job = unfinished
        (j,), _ = eng.add(["https://youtu.be/stuck"])
        await pilot.press("q")
        await pilot.pause()
        check("quit asks when work is pending", isinstance(app.screen, avd.ConfirmScreen), type(app.screen).__name__)
        await pilot.press("n")
        await pilot.pause()
        check("stayed open", app.is_running and not isinstance(app.screen, avd.ConfirmScreen))
        j.state = "done"
        await pilot.press("q")
        await pilot.pause()
        check("quits when nothing pending", not app.is_running)


async def test_narrow():
    print("narrow screen")
    app, eng, upd = make_app(tempfile.mkdtemp())
    async with app.run_test(size=(32, 18)) as pilot:
        await pilot.pause()
        app.add_links("https://youtu.be/one")
        for _ in range(3):
            await pilot.pause()
        check("renders at 32x18", app.dash.is_mounted and app.is_running)
        check("hints dropped to fit", sum(h.width_hint for h in app.dash.query(avd.Hint) if h.display) <= 32,
              [(h.action, h.width_hint, h.display) for h in app.dash.query(avd.Hint)])


def playlist_data(title="Cool/ List: 2024", count=5, kind="playlist"):
    entries = [{"_type": "url", "url": f"https://youtu.be/v{i}", "title": f"Video {i}", "id": f"v{i}",
                "duration": 60 + i} for i in range(1, count + 1)]
    return {"_type": kind, "title": title, "entries": entries}


async def test_playlist_picker():
    print("playlist picker")
    app, eng, upd = make_app(tempfile.mkdtemp())
    data = playlist_data()
    real, avd.probe_playlist = avd.probe_playlist, lambda url: (data, None)
    try:
        async with app.run_test(size=(90, 30)) as pilot:
            await pilot.pause()
            check("playlist link added nothing by itself", not eng.jobs, eng.jobs)
            app.add_links("https://www.youtube.com/playlist?list=PLabc")
            await pilot.pause(0.4)
            check("picker opened for a pure playlist", isinstance(app.screen, avd.PlaylistScreen),
                  type(app.screen).__name__)
            screen = app.screen
            check("title sanitised into a folder name", screen.pl_title == "Cool List 2024", screen.pl_title)
            lst = screen.query_one(avd.SelectionList)
            check("every entry listed", lst.option_count == 5, lst.option_count)
            check("nothing picked yet", screen.checked == set(), screen.checked)
            await pilot.press("space")                     # the list has focus after loading
            await pilot.pause()
            check("space picks the highlighted row", screen.checked == {0}, screen.checked)
            await pilot.press("a")
            await pilot.pause()
            check("'a' picks everything", screen.checked == {0, 1, 2, 3, 4}, screen.checked)
            await pilot.press("n")
            await pilot.pause()
            check("'n' clears everything", screen.checked == set(), screen.checked)
            screen.query_one("#plfilter", avd.Input).focus()
            await pilot.press(*"video 3")
            await pilot.pause(0.3)
            check("filter narrows the list", lst.option_count == 1, lst.option_count)
            lst.focus()
            await pilot.press("space")
            await pilot.pause()
            check("a pick made while filtered sticks", screen.checked == {2}, screen.checked)
            screen.query_one("#plfilter", avd.Input).focus()
            await pilot.press(*(["backspace"] * 7))
            await pilot.pause(0.3)
            check("clearing the filter restores the list", lst.option_count == 5, lst.option_count)
            check("and keeps the pick", 2 in screen.checked, screen.checked)
            await pilot.click("#all")
            await pilot.pause()
            check("All button picks everything", len(screen.checked) == 5, screen.checked)
            await pilot.click("#go")
            await pilot.pause(0.4)
            check("picker closed", not isinstance(app.screen, avd.PlaylistScreen), type(app.screen).__name__)
            check("five jobs queued", len(eng.jobs) == 5, len(eng.jobs))
            check("all tagged with the playlist", all(j.playlist == "Cool List 2024" for j in eng.jobs),
                  [j.playlist for j in eng.jobs])
            check("order kept", [j.url for j in eng.jobs] == [f"https://youtu.be/v{i}" for i in range(1, 6)],
                  [j.url for j in eng.jobs])
            check("each lands in the playlist folder",
                  all("Playlists" in eng.job_dir(j) for j in eng.jobs), eng.job_dir(eng.jobs[0]))
            check("cards mounted for all of them", len(app.dash.cards) == 5, len(app.dash.cards))
    finally:
        avd.probe_playlist = real


async def test_playlist_edge_cases():
    print("playlist edge cases")
    for label, data, expect in (("a single video comes back as one entry", playlist_data(kind="video", count=1),
                                 "video"),
                                ("an empty playlist", {"_type": "playlist", "title": "Empty", "entries": []},
                                 "empty")):
        app, eng, upd = make_app(tempfile.mkdtemp())
        real, avd.probe_playlist = avd.probe_playlist, lambda url, d=data: (d, None)
        try:
            async with app.run_test(size=(90, 30)) as pilot:
                await pilot.pause()
                app.add_links("https://www.youtube.com/playlist?list=PLabc")
                await pilot.pause(0.4)
                screen = app.screen
                if expect == "video":
                    check(label + ": listed as one row", screen.query_one(avd.SelectionList).option_count == 1,
                          screen.query_one(avd.SelectionList).option_count)
                    await pilot.press("space")
                    await pilot.pause()
                    await pilot.click("#go")
                    await pilot.pause(0.3)
                    check(label + ": queued as a plain video",
                          len(eng.jobs) == 1 and eng.jobs[0].playlist is None,
                          [(j.url, j.playlist) for j in eng.jobs])
                    check(label + ": lands in Video/", eng.job_dir(eng.jobs[0]).endswith("Video"),
                          eng.job_dir(eng.jobs[0]))
                else:
                    check(label + ": says so instead of crashing", isinstance(screen, avd.PlaylistScreen)
                          and "Nothing" in str(screen.query_one("#plstatus").content), label)
                    await pilot.press("escape")
                    await pilot.pause()
                    check(label + ": nothing queued", not eng.jobs, eng.jobs)
        finally:
            avd.probe_playlist = real

    print("probe failure")
    app, eng, upd = make_app(tempfile.mkdtemp())
    real, avd.probe_playlist = avd.probe_playlist, lambda url: (None, "Sign in to confirm you're not a bot")
    try:
        async with app.run_test(size=(90, 30)) as pilot:
            await pilot.pause()
            app.add_links("https://www.youtube.com/playlist?list=PLabc")
            await pilot.pause(0.4)
            status = str(app.screen.query_one("#plstatus").content)
            check("probe failure is explained", "not a bot" in status, status)
            await pilot.press("escape")
            await pilot.pause()
            check("escape closes and queues nothing", not eng.jobs, eng.jobs)
    finally:
        avd.probe_playlist = real


async def test_playlist_button():
    print("playlist button")
    app, eng, upd = make_app(tempfile.mkdtemp())
    seen = []
    real = avd.probe_playlist

    def fake_probe(url):
        seen.append(url)
        return playlist_data(), None

    avd.probe_playlist = fake_probe
    try:
        async with app.run_test(size=(90, 30)) as pilot:
            await pilot.pause()
            await pilot.press("a")
            await pilot.pause()
            check("add screen has a playlist button", app.screen.query_one("#playlist", avd.Button) is not None)
            field = app.screen.query_one(avd.LinkInput)
            field.value = "https://www.youtube.com/watch?v=X&list=PLabc"
            await pilot.click("#playlist")
            await pilot.pause(0.4)
            check("a video+list link opens the picker on demand", isinstance(app.screen, avd.PlaylistScreen),
                  type(app.screen).__name__)
            check("and it probed the link typed in", seen and "list=PLabc" in seen[0], seen)
            await pilot.press("n")
            await pilot.pause()
            await pilot.press("escape")
            await pilot.pause()
            check("back on the dashboard", not isinstance(app.screen, avd.PlaylistScreen))
    finally:
        avd.probe_playlist = real
    app2, eng2, _ = make_app(tempfile.mkdtemp())
    async with app2.run_test(size=(90, 30)) as pilot:
        await pilot.pause()
        app2.add_links("https://www.youtube.com/watch?v=X&list=PLabc")   # not a pure playlist
        await pilot.pause(0.3)
        check("video+list link downloads the video by default",
              len(eng2.jobs) == 1 and eng2.jobs[0].url.startswith("https://www.youtube.com/watch"),
              [j.url for j in eng2.jobs])


async def test_playlist_unavailable():
    print("unavailable playlist entries")
    data = playlist_data(count=5)
    data["entries"][1]["title"] = "[Private video]"
    data["entries"][3]["title"] = "[Deleted video]"
    app, eng, upd = make_app(tempfile.mkdtemp())
    real, avd.probe_playlist = avd.probe_playlist, lambda url: (data, None)
    try:
        async with app.run_test(size=(90, 30)) as pilot:
            await pilot.pause()
            app.add_links("https://www.youtube.com/playlist?list=PLabc")
            await pilot.pause(0.4)
            screen = app.screen
            lst = screen.query_one(avd.SelectionList)
            check("private/deleted entries are not listed", lst.option_count == 3, lst.option_count)
            status = str(screen.query_one("#plstatus").content)
            check("the status says how many were skipped", "2 private/deleted skipped" in status, status)
            check("the remaining ones are the right ones", screen.entries[0]["id"] == "v1"
                  and screen.entries[-1]["id"] == "v5", [e["id"] for e in screen.entries])
            await pilot.press("escape")
            await pilot.pause()

        all_gone = playlist_data(count=2)
        for e in all_gone["entries"]:
            e["title"] = "[Private video]"
        app2, eng2, _ = make_app(tempfile.mkdtemp())
        avd.probe_playlist = lambda url: (all_gone, None)
        async with app2.run_test(size=(90, 30)) as pilot:
            await pilot.pause()
            app2.add_links("https://www.youtube.com/playlist?list=PLabc")
            await pilot.pause(0.4)
            status = str(app2.screen.query_one("#plstatus").content)
            check("a playlist of only private/deleted says so", "private or deleted" in status, status)
            check("and lists nothing", app2.screen.query_one(avd.SelectionList).option_count == 0)
            check("download button stays disabled", app2.screen.query_one("#go", avd.Button).disabled)
    finally:
        avd.probe_playlist = real


async def test_cli_links():
    print("links passed on the command line")
    data = playlist_data(count=3)
    real, avd.probe_playlist = avd.probe_playlist, lambda url: (data, None)
    try:
        tmp = tempfile.mkdtemp()
        eng = avd.Engine(tmp, 2, 720)
        eng.ytcmd = ["yt-dlp"]
        app = avd.AVD(eng, avd.Updater(eng, {}), {}, "skip", pending="https://vimeo.com/12345")
        async with app.run_test(size=(90, 30)) as pilot:
            await pilot.pause(0.3)
            check("a plain link is queued", [j.url for j in eng.jobs] == ["https://vimeo.com/12345"],
                  [j.url for j in eng.jobs])
            check("and shown on the dashboard", len(app.dash.cards) == 1, len(app.dash.cards))

        tmp = tempfile.mkdtemp()
        eng = avd.Engine(tmp, 2, 720)
        eng.ytcmd = ["yt-dlp"]
        app = avd.AVD(eng, avd.Updater(eng, {}), {}, "skip",
                       pending="https://www.youtube.com/playlist?list=PLabc")
        async with app.run_test(size=(90, 30)) as pilot:
            await pilot.pause(0.3)
            check("a playlist link opens the picker (not a single video job)",
                  isinstance(app.screen, avd.PlaylistScreen), type(app.screen).__name__)
            check("and queues nothing yet", not eng.jobs, eng.jobs)
            check("the picker has the entries", app.screen.query_one(avd.SelectionList).option_count == 3)

        tmp = tempfile.mkdtemp()
        eng = avd.Engine(tmp, 2, 720)
        eng.ytcmd = ["yt-dlp"]
        app = avd.AVD(eng, avd.Updater(eng, {}), {}, "skip",
                       pending="https://vimeo.com/1 https://vimeo.com/2 notalink")
        async with app.run_test(size=(90, 30)) as pilot:
            await pilot.pause(0.3)
            check("several links and junk are handled like a paste",
                  [j.url for j in eng.jobs] == ["https://vimeo.com/1", "https://vimeo.com/2"],
                  [j.url for j in eng.jobs])
    finally:
        avd.probe_playlist = real


def main():
    test_parse()
    asyncio.run(test_ui())
    asyncio.run(test_quit_confirm())
    asyncio.run(test_narrow())
    asyncio.run(test_playlist_picker())
    asyncio.run(test_playlist_edge_cases())
    asyncio.run(test_playlist_button())
    asyncio.run(test_playlist_unavailable())
    asyncio.run(test_cli_links())
    return report("ui")


if __name__ == "__main__":
    raise SystemExit(main())
