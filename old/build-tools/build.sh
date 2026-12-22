#!/bin/sh
# Rebuild the v1.0 app.py from this pair (interface t.py + curses engine) and check it.
# Writes app.py in this folder; compare with ../../app.py.
set -e
cd "$(dirname "$0")"
python3 asm.py
python3 -m py_compile app.py
python3 -m pyflakes app.py
echo "rebuilt ./app.py — diff it against ../../app.py"
