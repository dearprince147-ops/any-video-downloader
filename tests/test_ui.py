#!/usr/bin/env python3
"""Pilot tests: the Textual interface mounts, every card state renders, keys work."""
import asyncio, os, sys, tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from testlib import avd, check, report, OUT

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
    eng._parse(job, 'AVD|downloading|1048576|10485760|NA|500000|19|NA|NA|avc1.640028|mp4a.40.2|1080|30|612|'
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
        await hint.on_click()
        await pilot.pause()
        check("tapping a hint runs its action", app.is_running)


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


def main():
    test_parse()
    asyncio.run(test_ui())
    asyncio.run(test_quit_confirm())
    asyncio.run(test_narrow())
    return report("ui")


if __name__ == "__main__":
    raise SystemExit(main())
