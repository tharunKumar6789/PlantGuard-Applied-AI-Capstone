"""C6 clean-clone guard (outside every repository), loaded through PYTHONPATH by every Python process.

1. Removes ``<protected>/src`` of every protected folder from sys.path (the reused venv's editable install points at
   the earlier full-run clone).
2. Audit hook: records any open / listdir / scandir / sqlite3.connect / chdir / subprocess of a path inside a
   protected folder (the original repository and the earlier full-run clone), and every network attempt
   (socket.connect / socket.getaddrinfo), split into loopback and external.
3. At exit appends one JSON line per process to C6_GUARD_LOG.
"""
import atexit
import json
import os
import sys

_PROTECT = [os.path.normcase(os.path.abspath(p)) for p in os.environ.get("C6_GUARD_PROTECT", "").split(os.pathsep) if p]
_STRIP = {os.path.join(p, "src") for p in _PROTECT}
_LOG = os.environ.get("C6_GUARD_LOG")
sys.path[:] = [p for p in sys.path if os.path.normcase(os.path.abspath(p or ".")) not in _STRIP]
_viol = []
_net = {"loopback": [], "external": []}
_LOOPBACK = ("127.", "::1", "localhost", "0.0.0.0")


def _inside(p):
    if p is None or isinstance(p, (int, bytes)):
        return False
    try:
        p = os.path.normcase(os.path.abspath(os.fspath(p)))
    except Exception:
        return False
    return isinstance(p, str) and any(p == root or p.startswith(root + os.sep) for root in _PROTECT)


def _host(event, args):
    try:
        if event == "socket.connect":
            addr = args[1]
            return str(addr[0]) if isinstance(addr, tuple) else str(addr)
        return str(args[0])
    except Exception:
        return "?"


def _hook(event, args):
    if event in ("open", "os.listdir", "os.scandir", "sqlite3.connect", "os.chdir", "subprocess.Popen") and args:
        target = args[0]
        if event == "subprocess.Popen":
            target = args[1][0] if len(args) > 1 and args[1] else args[0]
        if _inside(target) and len(_viol) < 50:
            _viol.append(event + ":" + str(target))
    elif event in ("socket.connect", "socket.getaddrinfo"):
        host = _host(event, args)
        kind = "loopback" if host.startswith(_LOOPBACK) else "external"
        if len(_net[kind]) < 50:
            _net[kind].append(event + ":" + host[:80])


sys.addaudithook(_hook)


def _report():
    if not _LOG:
        return
    cap = sys.modules.get("capstone")
    mods = sorted(n for n, m in list(sys.modules.items()) if _inside(getattr(m, "__file__", None)))
    rec = {"pid": os.getpid(), "argv": " ".join(sys.argv[:3])[:200], "executable": sys.executable,
           "capstone": getattr(cap, "__file__", None), "modules_from_protected": mods[:10],
           "n_modules_from_protected": len(mods), "violations": _viol[:20], "n_violations": len(_viol),
           "network_loopback": _net["loopback"][:10], "network_external": _net["external"][:10],
           "n_network_external": len(_net["external"])}
    with open(_LOG, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec) + "\n")


atexit.register(_report)
