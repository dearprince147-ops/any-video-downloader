# old/ — retired files

Nothing here is used by the running app. Kept for history and for rebuilding the
Textual rewrite if it ever needs to be reproduced from scratch.

## The versions before the Textual rewrite (curses UI)

| File | What it is |
|------|------------|
| `app-curses-v1.1.py` | The first app: curses dashboard, single quality, no queue file. |
| `app-dev-curses-v1.2.py` | The curses dev version: quality picker, pause/resume, retries, queue restore, storage check. Its whole backend (`Job`, `Engine`, `Updater`, helpers) is what the current app runs on. |

## `build-tools/` — how the Textual version (now `app.py` v1.0) was assembled

`code.txt` is the session that produced it: the rewrite was done as a *skeleton +
graft*, because a 1500-line file cannot be rewritten in one shot without coming
back truncated.

* `t.py` — the new Textual interface (constants, `Updater`, `prepare`, `splash`,
  `Dashboard`, `SettingsScreen`, `AVD` …) with `#@name` markers where backend
  code belongs.
* `asm.py` — replaces each `#@name` marker in `t.py` with the matching top-level
  function/class from the curses engine (`app-dev-curses-v1.2.py`, read from the
  parent folder), after applying a handful of patches (progress template gains a
  `duration` field, `parked`/`restore`, retry wording, dialog-ready `pause`…).
* `build.sh` — asm + compile + pyflakes + both test suites + install to `../app.py`.
  It still refers to the old flat layout, so treat it as a record, not a runner.

Reproduce by hand if needed:

```sh
cd old/build-tools
sed -i "s#'\.\.','app-dev-curses-v1.2.py'#../app-dev-curses-v1.2.py#" asm.py   # path no longer matches
python3 asm.py && python3 -m py_compile app.py
```

The generated app.py is what is now versioned as **v1.0**; from here on it is
edited directly (it is a normal single-file app — see `../app.py`).
