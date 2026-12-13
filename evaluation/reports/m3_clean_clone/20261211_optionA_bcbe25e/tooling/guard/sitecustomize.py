"""Clean-clone guard (outside every repository). Loaded at interpreter start through PYTHONPATH.
1. Removes the original repository's src/ from sys.path (the editable install adds it).
2. Audit hook: records any open / listdir / scandir / sqlite3.connect / exec of a path inside the original repository,
   except an explicitly allowed interpreter folder (Option B: the original .venv).
3. At exit, appends one JSON line per process: where `capstone` came from and any violations."""
import atexit, json, os, sys

_ORIG = os.path.normcase(r"[REDACTED_PATH]\PlantGuard-restore\applied-ai-capstone-starter")
_SRC = os.path.join(_ORIG, "src")
_ALLOW = os.path.normcase(os.environ.get("M3_GUARD_ALLOW", "")) or None
_LOG = os.environ.get("M3_GUARD_LOG")
sys.path[:] = [p for p in sys.path if os.path.normcase(os.path.abspath(p or ".")) != _SRC]
_viol = []

def _inside(p):
    if isinstance(p, (int, bytes)) or p is None:
        return False
    try:
        p = os.path.normcase(os.path.abspath(os.fspath(p)))
    except Exception:
        return False
    if not isinstance(p, str):
        return False
    hit = p == _ORIG or p.startswith(_ORIG + os.sep)
    if hit and _ALLOW and (p == _ALLOW or p.startswith(_ALLOW + os.sep)):
        return False
    return hit

def _hook(event, args):
    if event in ("open", "os.listdir", "os.scandir", "sqlite3.connect", "os.chdir", "subprocess.Popen") and args:
        target = args[0]
        if event == "subprocess.Popen":
            target = args[1][0] if len(args) > 1 and args[1] else args[0]
        if _inside(target) and len(_viol) < 50:
            _viol.append(f"{event}:{target}")

sys.addaudithook(_hook)

def _report():
    if not _LOG:
        return
    cap = sys.modules.get("capstone")
    orig_mods = sorted(n for n, m in list(sys.modules.items()) if _inside(getattr(m, "__file__", None)))
    rec = {"pid": os.getpid(), "argv": " ".join(sys.argv[:3])[:200], "executable": sys.executable,
           "capstone": getattr(cap, "__file__", None), "modules_from_original": orig_mods[:10],
           "n_modules_from_original": len(orig_mods), "violations": _viol[:20], "n_violations": len(_viol)}
    with open(_LOG, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec) + "\n")

atexit.register(_report)
