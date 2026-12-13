"""Clean-clone guard, written by scripts/verify_m3_clean_clone.py and loaded through PYTHONPATH."""
import atexit, json, os, sys

_SOURCE = os.path.normcase(os.path.abspath(os.environ["M3_GUARD_SOURCE"]))
_SRC = os.path.join(_SOURCE, "src")
_LOG = os.environ.get("M3_GUARD_LOG")
sys.path[:] = [p for p in sys.path if os.path.normcase(os.path.abspath(p or ".")) != _SRC]
_viol = []


def _inside(p):
    if p is None or isinstance(p, (int, bytes)):
        return False
    try:
        p = os.path.normcase(os.path.abspath(os.fspath(p)))
    except Exception:
        return False
    return isinstance(p, str) and (p == _SOURCE or p.startswith(_SOURCE + os.sep))


def _hook(event, args):
    if event in ("open", "os.listdir", "os.scandir", "sqlite3.connect", "os.chdir", "subprocess.Popen") and args:
        target = args[0]
        if event == "subprocess.Popen":
            target = args[1][0] if len(args) > 1 and args[1] else args[0]
        if _inside(target) and len(_viol) < 50:
            _viol.append(event + ":" + str(target))


sys.addaudithook(_hook)


def _report():
    if not _LOG:
        return
    cap = sys.modules.get("capstone")
    mods = sorted(n for n, m in list(sys.modules.items()) if _inside(getattr(m, "__file__", None)))
    rec = {"pid": os.getpid(), "argv": " ".join(sys.argv[:3])[:200], "executable": sys.executable,
           "capstone": getattr(cap, "__file__", None), "modules_from_original": mods[:10],
           "n_modules_from_original": len(mods), "violations": _viol[:20], "n_violations": len(_viol)}
    with open(_LOG, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec) + "\n")


atexit.register(_report)
