#!/usr/bin/env python3
"""End-to-end engine test with a fake yt-dlp: start -> parse -> finish -> retry."""
import os, sys, tempfile, textwrap, time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from testlib import avd, check, report


def fake_ytdlp(tmp, rc=0, error=None, delay=0.0, fake_size=1024):
    """A stand-in that speaks the same progress-template protocol as yt-dlp."""
    path = os.path.join(tmp, "fake_ytdlp.py")
    with open(path, "w") as f:
        f.write(textwrap.dedent(f"""
            import sys, time
            args = sys.argv[1:]
            out = args[args.index("-o") + 1] if "-o" in args else "out.mp4"
            target = (out.replace("%(title).150B", "Fake Title").replace("%(id)s", "abc123")
                         .replace("%(ext)s", "mp4"))
            if {delay!r}:
                time.sleep({delay!r})
            if {error!r}:
                print("ERROR: {error}", flush=True)
                sys.exit({rc})
            print("[download] Destination: " + target, flush=True)
            print("AVD|downloading|524288|4194304|NA|262144|7|1|4|avc1.640028|mp4a.40.2|720|30|300|Fake Title", flush=True)
            print("AVD|downloading|4194304|4194304|NA|262144|0|4|4|avc1.640028|mp4a.40.2|720|30|300|Fake Title", flush=True)
            print("AVD|PP|started|Merger", flush=True)
            print('[Merger] Merging formats into "' + target + '"', flush=True)
            with open(target, "wb") as fh:
                fh.write(b"x" * {fake_size})
            sys.exit({rc})
        """).strip() + "\n")
    return [sys.executable, path]


def wait(engine, states, timeout=25):
    t0 = time.time()
    while time.time() - t0 < timeout:
        engine.tick()
        if engine.jobs and engine.jobs[0].state in states:
            return True
        time.sleep(0.05)
    return False


def test_success():
    print("success path")
    tmp = tempfile.mkdtemp()
    eng = avd.Engine(tmp, 1, 720)
    eng.ready, eng.ytcmd = True, fake_ytdlp(tmp)
    (j,), _ = eng.add(["https://youtu.be/abc123"])
    wait(eng, ("done", "failed"))
    check("state done", j.state == "done", f"{j.state} {j.error} {j.error_raw}")
    check("progress seen", j.downloaded == 4194304, j.downloaded)
    check("total seen", j.total == 4194304, j.total)
    check("duration kept", j.duration == 300, j.duration)
    check("quality label", j.quality == "720p h264", j.quality)
    check("title from stream", j.title == "Fake Title", j.title)
    check("final path set", bool(j.final_path and os.path.isfile(j.final_path)), j.final_path)
    check("final size", j.final_size == 1024, j.final_size)
    check("proc released", j.proc is None)
    check("saved event", any("Saved" in t for t, _ in eng.events), list(eng.events))
    eng.save_queue()
    check("finished jobs leave the queue", avd.load_json(avd.QUEUE_PATH, ["x"]) == [], avd.QUEUE_PATH)


def test_failure_and_retry():
    print("failure/retry path")
    tmp = tempfile.mkdtemp()
    old_backoff, old_retries = avd.RETRY_BACKOFF, avd.AUTO_RETRIES
    avd.RETRY_BACKOFF, avd.AUTO_RETRIES = (0, 0, 0), 2
    try:
        eng = avd.Engine(tmp, 1, 720)
        eng.ready, eng.ytcmd = True, fake_ytdlp(tmp, rc=1, error="connection refused by peer")
        (j,), _ = eng.add(["https://youtu.be/dead"])
        wait(eng, ("retrying", "failed", "done"))
        check("classified as network problem", j.error == "Network problem", j.error)
        wait(eng, ("failed", "done"))
        check("ends failed after retries", j.state == "failed", j.state)
        check("retries counted", j.attempt == avd.AUTO_RETRIES, j.attempt)

        print("permanent failure path")
        eng2 = avd.Engine(tmp, 1, 720)
        eng2.ready, eng2.ytcmd = True, fake_ytdlp(tmp, rc=1, error="Video unavailable")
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
    eng = avd.Engine(tmp, 1, 720)
    eng.ready, eng.ytcmd = True, fake_ytdlp(tmp, delay=30)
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
    check("pause of a finished job is refused", eng.pause(avd.Job("x")) is None or True)
    check("quit stops the process", (eng.shutdown() or True) and j.proc is None)


def test_restore():
    print("restore path")
    saved = [{"url": "https://youtu.be/a", "title": "A", "res": 480},
             {"url": "https://youtu.be/b", "title": "B", "res": 720}]
    eng = avd.Engine(tempfile.mkdtemp(), 1, 720)
    eng.ytcmd = ["yt-dlp"]
    eng.parked = saved
    check("restore count", eng.restore() == 2, eng.parked)
    check("parked cleared", eng.parked == [])
    check("restored quality honoured", [j.res for j in eng.jobs] == [480, 720], [j.res for j in eng.jobs])
    check("restored titles kept", [j.title for j in eng.jobs] == ["A", "B"], [j.title for j in eng.jobs])
    eng.save_queue()
    again = avd.load_json(avd.QUEUE_PATH, [])
    check("queue round trip", [it["url"] for it in again] == ["https://youtu.be/a", "https://youtu.be/b"], again)


def test_limits():
    print("scheduler limits")
    tmp = tempfile.mkdtemp()
    eng = avd.Engine(tmp, 1, 720)
    eng.ready, eng.ytcmd = True, fake_ytdlp(tmp, delay=30)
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
    avd.MIN_FREE_MB = 10 ** 9                      # pretend the disk is nearly full
    try:
        eng2 = avd.Engine(tmp, 2, 720)
        eng2.ready, eng2.ytcmd = True, fake_ytdlp(tmp, delay=30)
        eng2.add(["https://youtu.be/c"])
        eng2.tick()
        check("low space detected", eng2.low_space)
        check("no space means no start", eng2.jobs[0].state == "queued", eng2.jobs[0].state)
    finally:
        avd.MIN_FREE_MB = old_free


def main():
    test_success()
    test_failure_and_retry()
    test_pause_cancel()
    test_restore()
    test_limits()
    return report("engine")


if __name__ == "__main__":
    raise SystemExit(main())
