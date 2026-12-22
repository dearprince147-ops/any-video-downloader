#!/bin/sh
# Check both versions before trusting them: syntax, lint, engine tests, UI tests.
set -e
cd "$(dirname "$0")"
python3 -m py_compile app.py app.dev.py
command -v python3 >/dev/null && python3 -c "import pyflakes" 2>/dev/null && python3 -m pyflakes app.py app.dev.py || echo "(pyflakes not installed, skipping lint)"
python3 tests/test_engine.py
python3 tests/test_ui.py
python3 tests/stress.py
echo "all checks passed"
