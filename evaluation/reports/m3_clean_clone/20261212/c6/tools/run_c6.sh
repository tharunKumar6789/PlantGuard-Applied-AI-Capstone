#!/usr/bin/env bash
# C6 offline clean-clone verification of bcbe25e. Writes only under scratchpad/M3c6/work. Never deletes anything.
set -u
SP=[REDACTED_PATH]/AppData/Local/Temp/claude/s/658832532397/scratchpad
ORIG=[REDACTED_PATH]/PlantGuard-restore/applied-ai-capstone-starter
PREV=$SP/M3fullrun/work/repo            # earlier full-run clone (its src is what the reused venv's .pth points at)
VENV=$SP/M3fullrun/work/venv            # pinned venv from the 2026-12-12 full run, reused read-only (no installs)
T=$SP/M3c6/tools; W=$SP/M3c6/work; C=$W/repo; O=$W/out; STEPS=$O/steps
COMMIT=bcbe25e9e17d30c91a417dcc82083da4f5cc612e
test ! -e "$W" || { echo "ABORT: $W exists"; exit 2; }
mkdir -p "$STEPS"; N=0; FAILS=0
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
for p in .env runtime/qdrant runtime/mock_api runtime/memory .venv data/processed/plantguard/chunks.jsonl data/processed/plantguard/ingestion_report.json data/plantguard/eval/golden_set.json; do
  [ -e "$C/$p" ] && echo "present: $p" || echo "absent: $p"; done > "$O/clone_presence.txt"
git -C "$C" ls-files data/processed data/plantguard/corpus > "$O/clone_tracked_corpus_files.txt"

PY="$VENV/Scripts/python.exe"
"$PY" --version > "$O/python_version.txt" 2>&1
"$PY" -m pip freeze --exclude-editable 2>/dev/null > "$O/pip_freeze.txt"
# offline environment: no keys, no model override, every proxy to a closed port, path guard on
for v in $(env | grep -o '^[A-Za-z0-9_]*_API_KEY' ); do unset "$v"; done
unset LLM_MODEL VIRTUAL_ENV PYTHONHOME
export HTTP_PROXY=http://127.0.0.1:9 HTTPS_PROXY=http://127.0.0.1:9 http_proxy=http://127.0.0.1:9 https_proxy=http://127.0.0.1:9 NO_PROXY= no_proxy=
export PYTHONDONTWRITEBYTECODE=1 LITELLM_LOCAL_MODEL_COST_MAP=True
export C6_GUARD_PROTECT="$(w "$ORIG");$(w "$PREV")" C6_GUARD_LOG="$(w "$O/guard.jsonl")"
export PYTHONPATH="$(w "$C/src");$(w "$T/guard")"
env | grep -c '_API_KEY=' > "$O/api_key_vars_in_env.txt"
cd "$C"
step import_isolation "$PY" -X utf8 -c "
import os, sys, capstone, capstone.settings as s
clone = os.path.normcase(os.getcwd())
print('capstone', capstone.__file__); print('PROJECT_ROOT', s.PROJECT_ROOT); print('keys', s.api_key_status())
assert os.path.normcase(str(s.PROJECT_ROOT)) == clone
assert os.path.normcase(capstone.__file__).startswith(os.path.join(clone, 'src') + os.sep)
assert all(v != 'SET' for v in s.api_key_status().values())
assert not os.path.exists(os.path.join(clone, '.env'))
bad = [p for p in sys.path if 'M3fullrun' in p and p.endswith('src') or 'PlantGuard-restore' in p]
print('protected paths on sys.path:', bad); assert not bad"
step ingest_check "$PY" -X utf8 scripts/ingest_corpus.py --check
step pytest_c6 "$PY" -X utf8 -m pytest -q -p no:cacheprovider -rs --basetemp="$(w "$O/pytest_tmp")" --junitxml="$(w "$O/c6_junit.xml")" \
  tests/integration/test_index_on_corpus.py tests/integration/test_hybrid_retrieval_on_corpus.py tests/integration/test_corpus_ingestion.py \
  tests/unit/test_rag_index.py tests/unit/test_rag_retrieval.py tests/unit/test_rag_embeddings.py tests/unit/test_rag_chunking.py tests/unit/test_rag_ingestion.py
mkdir -p "$O/probe"
step probe "$PY" -X utf8 "$(w "$T/c6_probe.py")" "$(w "$O/probe")"
git -C "$C" status --porcelain --ignored > "$O/clone_status_after.txt"
log "end; failed steps=$FAILS"; echo "DONE failed_steps=$FAILS"
