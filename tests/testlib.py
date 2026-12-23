"""Sandboxed import of the assembled app: never touches the real config folder."""
import importlib.util, os, tempfile

SANDBOX = tempfile.mkdtemp(prefix="avd-sandbox-")
CONF = os.path.join(SANDBOX, "conf")
OUT = os.path.join(SANDBOX, "out")
os.environ["AVD_HOME"] = CONF
os.environ["AVD_OUT_DIR"] = OUT
os.makedirs(OUT, exist_ok=True)


def load():
    here = os.path.dirname(os.path.abspath(__file__))
    dev = os.path.join(here, "..", "app.dev.py")
    app = os.environ.get("AVD_APP") or (dev if os.path.exists(dev) else os.path.join(here, "..", "app.py"))
    spec = importlib.util.spec_from_file_location("avd", app)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


avd = load()
assert avd.CONF_DIR == CONF, avd.CONF_DIR
assert avd.OUT_DIR == OUT, avd.OUT_DIR

# Tests must never launch an external app (termux-open / xdg-open / startfile):
# on a phone that pops the system "Open with" dialog. Record instead.
OPENED = []
REAL_OPEN_PATH = avd.open_path


def _record_open(path):
    OPENED.append(path)
    return True


avd.open_path = _record_open

# nor should tests take an Android wake lock
avd.wake_lock = lambda on: False

FAILED = []


def check(name, cond, extra=""):
    print(("  ok   " if cond else "  FAIL ") + name + (f"  <- {extra}" if not cond and extra else ""))
    if not cond:
        FAILED.append(name)


def report(title):
    print(f"\n{title}: " + ("ALL PASS" if not FAILED else f"{len(FAILED)} FAILED: {FAILED}"))
    return 1 if FAILED else 0
