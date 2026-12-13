#!/usr/bin/env bash
# Usage: run_option.sh B|A   -- clean-clone M3 verification of bcbe25e; writes only under scratchpad/M3clone<OPT>
set -u
OPT=$1
SP=[REDACTED_PATH]/AppData/Local/Temp/claude/s/658832532397/scratchpad
ORIG=[REDACTED_PATH]/PlantGuard-restore/applied-ai-capstone-starter
TOOLS=$SP/M3cc_tools; PRE=$SP/M3live
W=$SP/M3clone$OPT; C=$W/repo; O=$W/out; STEPS=$O/steps
COMMIT=bcbe25e9e17d30c91a417dcc82083da4f5cc612e
BASEPY=[REDACTED_PATH]/AppData/Local/Programs/Python/Python313/python.exe
test ! -e "$W" || { echo "ABORT: $W exists"; exit 2; }
mkdir -p "$STEPS"; N=0; FAILS=0
log() { echo "[$(date '+%F %T')] $*" >> "$O/commands.log"; }
step() { # step <name> <cmd...>
  N=$((N+1)); local name=$(printf '%02d_%s' $N "$1"); shift
  log "STEP $name: $*"; local t0=$(date +%s)
  "$@" > "$STEPS/$name.out" 2> "$STEPS/$name.err"; local rc=$?
  log "STEP $name exit=$rc seconds=$(( $(date +%s)-t0 ))"; echo "$name exit=$rc"
  [ $rc -eq 0 ] || FAILS=$((FAILS+1)); return $rc; }

# 0. original: preconditions + snapshot
git -C "$ORIG" rev-parse HEAD | grep -qx "$COMMIT" || { echo "ABORT: original HEAD"; exit 2; }
git -C "$ORIG" status --porcelain > "$O/orig_status_before.txt"
git -C "$ORIG" diff | sha256sum > "$O/orig_unstaged_before.sha"
git -C "$ORIG" diff --cached --name-only > "$O/orig_staged_before.txt"
log "option=$OPT start; original HEAD $COMMIT"

# 1. clone
step clone git clone --no-local --no-hardlinks "$ORIG" "$C"
step checkout git -C "$C" checkout --detach "$COMMIT"
git -C "$C" rev-parse HEAD > "$O/clone_head.txt"
git -C "$C" status --porcelain --ignored > "$O/clone_status_initial.txt"
ls -a "$C" > "$O/clone_toplevel.txt"
for p in .env runtime/mock_api runtime/memory runtime/qdrant .venv data/processed/plantguard/chunks.jsonl; do
  [ -e "$C/$p" ] && echo "present: $p" || echo "absent: $p"; done > "$O/clone_presence.txt"
(cd "$C" && grep 'data/plantguard/mock_api/.*\.json' DATA_PACKAGE_SHA256SUMS.txt | tr -d '\r' | sed 's#\\#/#g; s# \*# #' | sha256sum -c) > "$STEPS/tables_vs_checksums.out" 2>&1; log "tables_vs_checksums exit=$?"

# 2. interpreter
mkdir -p "$W/guard"; cp "$TOOLS/guard/sitecustomize.py" "$W/guard/"
export M3_GUARD_LOG="$(cygpath -w "$O/guard_imports.jsonl")"
if [ "$OPT" = B ]; then
  PY="$ORIG/.venv/Scripts/python.exe"; export M3_GUARD_ALLOW="$(cygpath -w "$ORIG/.venv")"
  export PYTHONPATH="$(cygpath -w "$C/src");$(cygpath -w "$W/guard")"
else
  export M3_GUARD_ALLOW=""; unset PYTHONPATH
  step venv "$BASEPY" -m venv "$W/venv"
  PY="$W/venv/Scripts/python.exe"
  step pip_upgrade_none "$PY" -m pip --version
  step pip_install_requirements "$PY" -m pip install --disable-pip-version-check -r "$C/requirements.txt"
  step pip_install_project "$PY" -m pip install --disable-pip-version-check --no-deps -e "$C"
  step pip_check "$PY" -m pip check
  export PYTHONPATH="$(cygpath -w "$W/guard")"   # guard only; capstone comes from the editable install of the clone
fi
"$PY" -m pip freeze --exclude-editable 2>/dev/null | tr -d '\r' | sort > "$O/pip_freeze.txt"
grep "==" "$C/requirements.txt" | tr -d '\r' | sed 's/ *;.*//' | sort > "$O/requirement_pins.txt"
comm -3 "$O/requirement_pins.txt" "$O/pip_freeze.txt" > "$O/pins_vs_installed.diff"
"$PY" --version > "$O/python_version.txt" 2>&1
# offline from here: no keys, no model override, any HTTP goes to a closed port
unset GEMINI_API_KEY GROQ_API_KEY LLM_MODEL OPENAI_API_KEY ANTHROPIC_API_KEY
export HTTP_PROXY=http://127.0.0.1:9 HTTPS_PROXY=http://127.0.0.1:9 http_proxy=http://127.0.0.1:9 https_proxy=http://127.0.0.1:9 NO_PROXY=
export PYTHONDONTWRITEBYTECODE=1 LITELLM_LOCAL_MODEL_COST_MAP=True
cd "$C"
step import_isolation "$PY" -X utf8 -c "
import sys, os, capstone, capstone.settings as s
from capstone.settings import api_key_status
root = os.path.normcase(str(s.PROJECT_ROOT)); clone = os.path.normcase(r'$(cygpath -w "$C")')
print('capstone', capstone.__file__); print('PROJECT_ROOT', s.PROJECT_ROOT); print('keys', api_key_status()); print('model', s.get_settings().llm.model)
assert root == clone, (root, clone)
assert os.path.normcase(capstone.__file__).startswith(clone)
assert all(v != 'SET' for v in api_key_status().values())
assert not os.path.exists(os.path.join(clone, '.env'))
print('sys.path has original src:', any(os.path.normcase(p).endswith(os.path.normcase(r'PlantGuard-restore\applied-ai-capstone-starter\src')) for p in sys.path))"

# 3. rebuild runtime state from committed sources
step seed_runtime "$PY" -X utf8 scripts/seed_runtime.py
step seed_runtime_check "$PY" -X utf8 scripts/seed_runtime.py --check
step memory_init "$PY" -X utf8 scripts/memory_admin.py init
step memory_seed "$PY" -X utf8 scripts/memory_admin.py seed
step fingerprint "$PY" -X utf8 -c "
from capstone.memory.store import load_memory_config, MemoryStore
from capstone.memory.seed import sources_sha256
c = load_memory_config(); r = sources_sha256(c.mock_api_dir, c.loto_markdown)
with MemoryStore(c.database_path) as st: s = st.get_meta('plant_seed_sha256'); n = st.conn.execute('select count(*) from memory_records').fetchone()[0]
print('db', c.database_path); print('recomputed', r); print('stored', s); print('records', n)
assert r == s == 'f5832f1739f8103268df06655a5c9153275e8f28a3daf65c8728db64ff184e57' and n == 429"

# 4. memory test suite (+ the M2 clean-clone test) inside the clone
step pytest_memory "$PY" -X utf8 -m pytest -q -p no:cacheprovider -rs --junitxml="$(cygpath -w "$O/memory_junit.xml")" \
  tests/unit/test_memory*.py tests/integration/test_memory*.py tests/integration/test_agent_demo_clean_clone.py

# 5. offline T1-T9: two fresh runs and one reset run
for R in run1 run2; do
  mkdir -p "$O/$R"
  step ${R}_init "$PY" -X utf8 scripts/memory_admin.py --db "$(cygpath -w "$O/$R/memory.sqlite3")" --audit "$(cygpath -w "$O/$R/admin_audit.jsonl")" init
  step ${R}_seed "$PY" -X utf8 scripts/memory_admin.py --db "$(cygpath -w "$O/$R/memory.sqlite3")" --audit "$(cygpath -w "$O/$R/admin_audit.jsonl")" seed
  step ${R}_t1t9 "$PY" -X utf8 scripts/run_memory_test.py --fake-model --db "$(cygpath -w "$O/$R/memory.sqlite3")" --report-dir "$(cygpath -w "$O/$R/report")"
done
step reset_t1t9 "$PY" -X utf8 scripts/run_memory_test.py --fake-model --reset-test-users --db "$(cygpath -w "$O/run1/memory.sqlite3")" --report-dir "$(cygpath -w "$O/run1/report_reset")"
git -C "$C" status --porcelain > "$O/clone_status_after.txt"

# 6. checks (read-only)
cd "$W"
step checks "$PY" -X utf8 "$(cygpath -w "$TOOLS/check_m3_clone.py")" "$(cygpath -w "$C")" "$(cygpath -w "$O")" "Option $OPT"

# 7. original unchanged
unset PYTHONPATH M3_GUARD_LOG
{ git -C "$ORIG" rev-parse HEAD | grep -qx "$COMMIT" && echo "original HEAD unchanged" || echo "ORIGINAL HEAD CHANGED"
  git -C "$ORIG" status --porcelain | diff -q - "$O/orig_status_before.txt" >/dev/null && echo "original status unchanged" || echo "ORIGINAL STATUS CHANGED"
  git -C "$ORIG" diff | sha256sum | diff -q - "$O/orig_unstaged_before.sha" >/dev/null && echo "original unstaged diff unchanged" || echo "ORIGINAL UNSTAGED CHANGED"
  git -C "$ORIG" diff --cached --name-only | diff -q - "$O/orig_staged_before.txt" >/dev/null && echo "original index unchanged" || echo "ORIGINAL INDEX CHANGED"
  (cd "$ORIG" && sha256sum -c --quiet "$PRE/base/files.sha256" >/dev/null 2>&1) && echo "original 335 runtime/data/reports/presentation files unchanged" || echo "ORIGINAL FILES CHANGED"
} > "$O/original_after.txt"
log "option=$OPT end; failed steps=$FAILS"; echo "DONE option=$OPT failed_steps=$FAILS"
