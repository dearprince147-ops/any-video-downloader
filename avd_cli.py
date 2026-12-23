"""Console-script entry point for `pip install .` / `pipx install .`.

Runs the single-file app as a script, so first-run setup (textual, yt-dlp)
happens exactly the way it does with `python app.py`.
"""

import runpy


def main():
    runpy.run_module("app", run_name="__main__")
