"""Read-only checks on a clean-clone M3 run. Usage: python check_m3_clone.py <clone> <out> <label>"""
import hashlib, json, os, re, sys, xml.etree.ElementTree as ET
from pathlib import Path

clone, out, label = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
SEED = "f5832f1739f8103268df06655a5c9153275e8f28a3daf65c8728db64ff184e57"
OFFLINE_EXPORT = "b9277b58af82c380c556c42cde984132b682760a8affbdc7ce217bb440bb8367"
LIVE = clone / "evaluation/reports/memory_test/20261211T141832Z_gemini-gemini-flash-lite-latest_live"
LIVE_LF = {"agent_audit.jsonl": "1d63def92e85b7545a285ca2748ee9bb6b6613511568b9ca83f26be729097820",
    "inspect.json": "1901636e60c6ed383907df2c65c2ca3b85514f294d2099df25ff39f2c12d5515",
    "manifest.json": "49314eb195f11d5a5588e8b6a42a9e8471f44c9175bbab20c1aa3456334d90cf",
    "memory_audit.jsonl": "8dca3a82b5af51dbc9b6a7ff9d5cd12f96bdc52fdbe6f01d854160762062a73e",
    "state.json": "5e2c837c31f592dfc7cbcd24215387ca12ff06f64376f669b8967c56e1182a47",
    "store_export.json": "6733b93cf1b9faa869c78f3b78dc9b38902cee37117a62e357495b0174eb2878",
    "summary.md": "f55d71c404a8ec335245abfae5a6fab40982572c02e57eb6e295b271cbb08292",
    "transcript.jsonl": "7658322c44105cb4a7d3555ec7df41e139a2738612f5d3cb7b45432e21c2f839",
    "transcript.md": "9582aa3c284893499e61455d2df397992f85268bd15c49bc4fc5726fbf88fb26",
    "verdicts.json": "77b19be5fb794db3a4486cbd391e5e7fc279cf504ac34e25b863b41091b0a1d4"}
EXPECTED = set(LIVE_LF)
BS = chr(92)
LEAK = {"windows_path": re.compile("(?<![A-Za-z])[A-Z]:(" + BS*4 + "|" + BS*2 + "|/)(?=[A-Za-z])"),
        "local_markers": re.compile("(?i)lenovo|plantguard-restore|appdata|scratchpad|M3clone"),
        "posix_home": re.compile(r"/(home|Users)/[A-Za-z]"), "email": re.compile(r"[\w.+-]+@[\w-]+\.[A-Za-z]{2,}"),
        "token": re.compile(r"(?i)bearer\s+\w{10,}|AIza[0-9A-Za-z_-]{20,}|sk-[A-Za-z0-9]{16,}|gsk_[A-Za-z0-9]{16,}")}
sha = lambda p: hashlib.sha256(Path(p).read_bytes()).hexdigest()
res, problems = {}, []
def check(name, ok, detail=""):
    res[name] = {"ok": bool(ok), "detail": detail}
    if not ok: problems.append(f"{name}: {detail}")

runs = {"run1": out / "run1/report", "run2": out / "run2/report", "reset": out / "run1/report_reset"}
exports = {}
for key, d in runs.items():
    names = {p.name for p in d.iterdir()} if d.is_dir() else set()
    check(f"{key}.files", names == EXPECTED, f"{len(names)} files")
    m = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
    sf = m["seed_fingerprint"]
    check(f"{key}.manifest", m["mode"] == "fake" and m["model"] == "offline-fake" and m["requests"] == 33
          and m["cost_usd"] == 0 and m["stopped"] is None, f"mode={m['mode']} model={m['model']} req={m['requests']} cost={m['cost_usd']}")
    check(f"{key}.seed_fingerprint", sf["plant_seed_sha256"] == SEED and sf["ok"] and sf["matches_seed_sources"]
          and sf["unchanged_after_run"] and sf["recomputed_from_seed_sources"] == SEED, sf["plant_seed_sha256"][:16])
    code_ok = all(sha(clone / f)[:16] == h for f, h in m["code_sha256_16"].items())
    check(f"{key}.code_hashes_are_clone_files", code_ok, f"{len(m['code_sha256_16'])} files")
    v = json.loads((d / "verdicts.json").read_text(encoding="utf-8"))
    tests = {t: v[t] for t in sorted(v) if re.fullmatch(r"T\d", t)}
    check(f"{key}.T1-T9", len(tests) == 9 and all(x["result"] == "PASS" and not x["failed"] and all(x["checks"].values())
          for x in tests.values()), {t: x["result"] for t, x in tests.items()})
    check(f"{key}.budget_and_errors", v["_all"]["context_budget_held"] and not v["_all"].get("provider_errors"), "")
    s = (d / "summary.md").read_text(encoding="utf-8")
    check(f"{key}.summary_no_evidence_failure", "EVIDENCE FAILURE" not in s, "")
    st = json.loads((d / "state.json").read_text(encoding="utf-8"))
    check(f"{key}.five_processes", sorted(st["sessions"]) == ["P1", "P2", "P3", "P4", "P5"] and len(set(st["sessions"].values())) == 5
          and st["isolation_probe"] == "not_owner", st["isolation_probe"])
    e = json.loads((d / "store_export.json").read_text(encoding="utf-8"))
    iso = e["isolation"]
    check(f"{key}.isolation", iso["records_written_in_another_users_session"] == 0 and iso["user_b_resume_of_user_a_session"] == "not_owner"
          and iso["sessions_by_owner"].get("test-user-b") == ["P4"], json.dumps(iso["records_by_owner"]))
    sup = e["supersessions"]
    check(f"{key}.changed_fact", len(sup) == 1 and sup[0]["subject"] == "P-101" and sup[0]["old"]["status"] == "superseded"
          and sup[0]["old"]["session"] == "P1" and sup[0]["new"]["version"] == 2 and sup[0]["new"]["status"] == "active"
          and sup[0]["new"]["session"] == "P2" and "standby" in sup[0]["new"]["content"] and sup[0]["logged_reasons"] == ["changed_value"],
          f"{sup[0]['old']['content']!r} -> {sup[0]['new']['content']!r}" if sup else "none")
    recs = {(r["subject"], r["attribute"], r["status"]) for r in e["records"]}
    check(f"{key}.episodic_semantic_records", ("P-101", "part_replaced", "active") in recs and ("DOWNTIME COST", "preference", "active") in recs
          and any("CH-7" in r[0] and r[1] == "location" and r[2] == "active" for r in recs), f"{len(recs)} distinct records")
    up = e["procedures"]; plant = e["plant_namespace"]["procedures"]
    check(f"{key}.procedural", len(up) == 1 and [x["step"] for x in up[0]["steps"]] == [1, 2, 3] and up[0]["namespace"] == "user"
          and len(plant) == 1 and len(plant[0]["steps"]) == 6 and plant[0]["steps"][0].startswith("Step 1"), f"user 3 steps; plant {len(plant[0]['steps'])} steps")
    check(f"{key}.plant_counts", e["plant_namespace"]["counts"] == {"episodic": {"active": 400}, "procedural": {"active": 1}, "semantic": {"active": 28}}, "429")
    rows = [json.loads(l) for l in (d / "transcript.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    t9 = [r for r in rows if r["test"] == "T9"]
    digest = sum("[turn 1]" in (r["memory_context"] or "") for r in t9)
    check(f"{key}.transcript", len(rows) == 28 and not any(r["provider_errors"] for r in rows), f"{len(rows)} turns")
    check(f"{key}.summarisation_digest", len(t9) == 17 and digest > 0, f"[turn 1] digest in {digest} of {len(t9)} T9 turns")
    hits = {}
    for p in sorted(d.iterdir()):
        t = p.read_text(encoding="utf-8", errors="replace")
        h = [n for n, rx in LEAK.items() if rx.search(t)]
        if h: hits[p.name] = h
    check(f"{key}.leak_scan", not hits, hits or "clean")
    exports[key] = sha(d / "store_export.json")

check("exports_identical_across_runs", len(set(exports.values())) == 1, exports)
check("export_equals_original_offline_export", set(exports.values()) == {OFFLINE_EXPORT}, OFFLINE_EXPORT[:16])
for key in ("verdicts.json",):
    a, b = (runs["run1"] / key).read_bytes(), (runs["run2"] / key).read_bytes()
    check(f"run1_run2_identical_{key}", a == b, "")
live = {n: sha(LIVE / n) for n in LIVE_LF if (LIVE / n).is_file()}
check("committed_live_evidence_intact", live == LIVE_LF, f"{sum(live.get(n) == h for n, h in LIVE_LF.items())}/10")
junit = out / "memory_junit.xml"
if junit.is_file():
    s = ET.parse(junit).getroot()
    s = s if s.tag == "testsuite" else s.find("testsuite")
    a = {k: int(s.get(k)) for k in ("tests", "failures", "errors", "skipped")}
    check("pytest_memory_suite", a["failures"] == 0 and a["errors"] == 0 and a["skipped"] == 0 and a["tests"] == 254, a)
glog = out / "guard_imports.jsonl"
recs = [json.loads(l) for l in glog.read_text(encoding="utf-8").splitlines() if l.strip()] if glog.is_file() else []
clone_src = os.path.normcase(str(clone / "src"))
caps = [r for r in recs if r["capstone"]]
check("import_isolation", recs and all(os.path.normcase(r["capstone"]).startswith(clone_src) for r in caps)
      and all(r["n_modules_from_original"] == 0 for r in recs), f"{len(recs)} processes, {len(caps)} imported capstone")
viol = [v for r in recs for v in r["violations"]]
check("no_access_to_original_repository", not viol, viol[:5] or f"0 violations in {len(recs)} processes")
summary = {"label": label, "ok": not problems, "problems": problems, "checks": res}
(out / "check_results.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
for k, r in res.items():
    print(("PASS " if r["ok"] else "FAIL ") + k + (f"  [{r['detail']}]" if r["detail"] not in ("", None) else ""))
print("OVERALL:", "PASS" if not problems else f"FAIL ({len(problems)})")
