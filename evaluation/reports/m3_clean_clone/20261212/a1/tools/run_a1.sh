#!/usr/bin/env bash
# Isolated A1 verification of bcbe25e. Writes only under scratchpad/M3a1/work. Never deletes anything.
set -u
SP=[REDACTED_PATH]/AppData/Local/Temp/claude/s/658832532397/scratchpad
ORIG=[REDACTED_PATH]/PlantGuard-restore/applied-ai-capstone-starter
PREV=$SP/M3fullrun/work/repo
VENV=$SP/M3fullrun/work/venv
T=$SP/M3a1/tools; W=$SP/M3a1/${A1_WORK:-work}; C=$W/repo; O=$W/out; STEPS=$O/steps; DB=$W/db
COMMIT=bcbe25e9e17d30c91a417dcc82083da4f5cc612e
test ! -e "$W" || { echo "ABORT: $W exists"; exit 2; }
mkdir -p "$STEPS" "$DB"; N=0; FAILS=0
log() { echo "[$(date '+%F %T')] $*" >> "$O/commands.log"; }
step() { N=$((N+1)); local name=$(printf '%02d_%s' $N "$1"); shift
  log "STEP $name: $*"; local t0=$(date +%s)
  "$@" > "$STEPS/$name.out" 2> "$STEPS/$name.err"; local rc=$?
  log "STEP $name exit=$rc seconds=$(( $(date +%s)-t0 ))"; echo "$name exit=$rc"
  [ $rc -eq 0 ] || FAILS=$((FAILS+1)); return $rc; }
w() { cygpath -w "$1"; }

step clone git clone --no-local --no-hardlinks "$ORIG" "$C"
step checkout git -C "$C" checkout --detach "$COMMIT"
git -C "$C" rev-parse HEAD > "$O/clone_head.txt"
git -C "$C" status --porcelain --ignored > "$O/clone_status_initial.txt"
PY="$VENV/Scripts/python.exe"
"$PY" --version > "$O/python_version.txt" 2>&1
for v in $(env | grep -o '^[A-Za-z0-9_]*_API_KEY' ); do unset "$v"; done
unset LLM_MODEL VIRTUAL_ENV PYTHONHOME
export HTTP_PROXY=http://127.0.0.1:9 HTTPS_PROXY=http://127.0.0.1:9 http_proxy=http://127.0.0.1:9 https_proxy=http://127.0.0.1:9 NO_PROXY= no_proxy=
export PYTHONDONTWRITEBYTECODE=1 LITELLM_LOCAL_MODEL_COST_MAP=True
export C6_GUARD_PROTECT="$(w "$ORIG");$(w "$PREV")" C6_GUARD_LOG="$(w "$O/guard.jsonl")"
export PYTHONPATH="$(w "$C/src");$(w "$T/guard")"
env | grep -c '_API_KEY=' > "$O/api_key_vars_in_env.txt"
cd "$C"
step seed_runtime "$PY" -X utf8 scripts/seed_runtime.py
# the fact must not exist anywhere the agent could retrieve it from (tracked files + seeded runtime)
{ echo "P-417 matches:"; grep -rIl "P-417" --exclude-dir=.git . ; echo "cage 23 matches:"; grep -rIli "cage 23" --exclude-dir=.git . ; echo "end"; } > "$O/fact_absence_grep.txt" 2>&1
step pytest_a1 "$PY" -X utf8 -m pytest -q -p no:cacheprovider -rs --basetemp="$(w "$O/pytest_tmp")" --junitxml="$(w "$O/a1_junit.xml")" \
  tests/unit/test_memory_digest.py tests/unit/test_memory_agent.py tests/integration/test_memory_restart.py
step converse "$PY" -X utf8 "$(w "$T/a1_probe.py")" converse "$(w "$DB/a1.sqlite3")" "$(w "$O/converse")"
SID=$("$PY" -c "import json,sys;print(json.load(open(sys.argv[1]))['session_id'])" "$(w "$O/converse/a1_converse.json")")
echo "$SID" > "$O/session_id.txt"
ls -la "$DB" > "$O/db_files_after_converse.txt"
sha256sum "$DB"/a1.sqlite3* > "$O/db_sha_after_converse.txt"
for m in positive negative newsession; do mkdir -p "$DB/$m"; for f in "$DB"/a1.sqlite3*; do cp "$f" "$DB/$m/"; done; done
step recall_positive "$PY" -X utf8 "$(w "$T/a1_probe.py")" recall "$(w "$DB/positive/a1.sqlite3")" "$(w "$O/positive")" positive "$SID"
step recall_negative "$PY" -X utf8 "$(w "$T/a1_probe.py")" recall "$(w "$DB/negative/a1.sqlite3")" "$(w "$O/negative")" negative "$SID"
step recall_newsession "$PY" -X utf8 "$(w "$T/a1_probe.py")" recall "$(w "$DB/newsession/a1.sqlite3")" "$(w "$O/newsession")" newsession "$SID"
git -C "$C" status --porcelain --ignored > "$O/clone_status_after.txt"
log "end; failed steps=$FAILS"; echo "DONE failed_steps=$FAILS"
