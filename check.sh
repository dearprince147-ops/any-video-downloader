#!/bin/sh
# Check both versions before trusting them: syntax, lint, engine tests, UI tests.
set -e
cd "$(dirname "$0")"
LINT="app.py avd_cli.py"
[ -f app.dev.py ] && LINT="app.py app.dev.py avd_cli.py"
python3 -m py_compile $LINT
python3 -c "import pyflakes" 2>/dev/null && python3 -m pyflakes $LINT || echo "(pyflakes not installed, skipping lint)"
python3 tests/test_engine.py
python3 tests/test_ui.py
python3 tests/test_platform.py
python3 tests/stress.py
echo "all checks passed"
