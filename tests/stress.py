"""Hammer the startup/shutdown windows where Textual may still be composing."""
import asyncio, os, sys, tempfile, traceback
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from testlib import avd
avd.prepare = lambda *a, **k: None

def app_new():
    eng = avd.Engine(tempfile.mkdtemp(), 2, 720)
    eng.ytcmd = ["yt-dlp"]
    return avd.AVD(eng, avd.Updater(eng, {}), {}, "skip"), eng

async def once(i):
    app, eng = app_new()
    async with app.run_test(size=(32, 18) if i % 2 else (90, 26)) as pilot:
        app.dash.sync()                     # before any pause: the risky window
        app.add_links("https://youtu.be/one")
        app.dash.sync()
        await pilot.pause()
        await pilot.press("q")
        await pilot.pause()
    return True

async def main():
    bad = 0
    for i in range(60):
        try:
            await once(i)
        except Exception:
            bad += 1
            print(f"--- iteration {i} ---")
            traceback.print_exc()
            if bad > 2:
                break
    print("failures:", bad)

asyncio.run(main())
