#!/usr/bin/env bash
# usage: verify.sh <image-tag> <code-clone> <data-clone>   (writes into $D = this script's folder /run)
set -u
I=$1; R=$2; DS_POSIX=$3
S=<scratch>; D=$S/dk2/run; mkdir -p $D
PY=<home>/AppData/Local/Programs/Python/Python313/python.exe; U=http://127.0.0.1:8000
export MSYS_NO_PATHCONV=1
DS=$(cygpath -m $DS_POSIX); DW=$(cygpath -m $D); DM=$DW
j() { $PY -I -c "import json,sys;b=json.load(open(sys.argv[1],encoding='utf-8'));print(eval(sys.argv[2]))" "$(cygpath -w $1)" "$2"; }

echo "## step1 build"; (cd $R && git rev-parse HEAD > $D/build_head.txt && docker build --progress=plain -t $I . > $D/build.log 2>&1; echo build_exit=$?)
docker image inspect $I --format 'id={{.Id}} size={{.Size}} os={{.Os}}/{{.Architecture}}'; docker run --rm --network none $I id
echo "## step2"; docker run --rm --network none $I python -m pip check; echo pipcheck=$?
docker run --rm --network none $I python -m pip freeze --all | tr -d '\r' | grep -v -E '^(pip|setuptools|wheel)==' | sort -f > $D/freeze.txt
grep -v -E '^\s*(#|$|-)' $R/requirements-lock.txt | tr -d '\r' | sed 's/ *;.*//; s/ *--hash.*//' | sed 's/ *[\\]$//' | grep -v -i '^pywin32' | sort -f > $D/lock_nowin.txt
echo "freeze=$(wc -l <$D/freeze.txt) lock_minus_pywin32=$(wc -l <$D/lock_nowin.txt)"; diff -i $D/lock_nowin.txt $D/freeze.txt && echo freeze_equals_lock
echo "## step3"; docker run --rm --network none $I sh -c "find / -xdev \( -name '*.sqlite3' -o -name '.env' -o -name '.env.*' \) 2>/dev/null; echo found_end; for d in /app/data/plantguard/mock_api /app/data/processed/plantguard /app/runtime/mock_api /app/runtime/memory /app/evaluation/reports/m8_final; do echo \"\$d: \$(ls -A \$d 2>/dev/null | wc -l) entries\"; done; env | grep -i -E 'key|token|secret' || echo no_key_env"
docker history --no-trunc $I --format '{{.CreatedBy}}' | grep -i -E 'api_key|secret|token' || echo history_no_secret
docker run --rm --network none $I grep -c 'not an approved procedure' /app/src/capstone/agents/maintenance_agent.py | sed 's/^/rule12_label_in_image=/'

echo "## step4"; (netstat -ano | grep -E "127.0.0.1:8000|0.0.0.0:8000" | grep LISTEN) && { echo port8000_busy; exit 1; }
$PY -c "import secrets;print('demo-'+secrets.token_hex(12))" > $D/demo_key.txt; K=$(cat $D/demo_key.txt)
docker tag $I plantguard-api:m8
cd $R; export PLANTGUARD_API_KEY=$K PLANTGUARD_DATA_SOURCE=$DS
docker compose -p pgverify up -d --no-build 2>&1 | tail -3
for i in $(seq 1 40); do st=$(docker inspect -f '{{.State.Health.Status}}' pgverify-api-1 2>/dev/null); [ "$st" = healthy ] && break; [ "$st" = unhealthy ] && break; sleep 4; done; echo health=$st
curl -s -w ' http=%{http_code}\n' $U/health | tee $D/step4_health.txt; docker port pgverify-api-1

echo "## step5"; docker run -d --name pgverify-nodata -p 127.0.0.1:8002:8000 -e PLANTGUARD_API_KEY=$K -v pgverify_nodata:/var/lib/plantguard/state --cap-drop ALL plantguard-api:m8 >/dev/null
sleep 10; curl -s -w ' http=%{http_code}\n' http://127.0.0.1:8002/health | tee $D/s5_health.txt
curl -s -w ' http=%{http_code}\n' -H 'Content-Type: application/json' -d '{"request":"Drive pulley seals look worn on VPW-CONV-BELT-01; please advise."}' http://127.0.0.1:8002/runs | tee $D/s5_runs.txt

echo "## step6"; REQ='{"request":"Drive pulley seals look worn on VPW-CONV-BELT-01; the PM-9000 overhaul is due. Please advise."}'
curl -s -o $DM/s6_create.json -w 'create http=%{http_code}\n' -H 'Content-Type: application/json' -d "$REQ" $U/runs
j $D/s6_create.json "('started',b.get('started'),'route',b['run'].get('route'),'team_status',b['run'].get('team_status'),'approval',b['run'].get('approval_status'),'actions',[a['action_type'] for a in b['run'].get('actions',[])],'purchase',b['run'].get('purchase_record'),'plant_history_unavailable' in json.dumps(b))"
RID=$(j $D/s6_create.json "b['run']['run_id']"); REC=$(j $D/s6_create.json "b['request']['record_id']"); RH=$(j $D/s6_create.json "b['request']['recommendation_hash']")
curl -s -o /dev/null -w 'approve_no_key http=%{http_code}\n' -H 'Content-Type: application/json' -d '{}' $U/runs/$RID/approve
curl -s -o /dev/null -w 'approve_wrong_key http=%{http_code}\n' -H 'X-API-Key: wrong-key-0000000000000' -H 'Content-Type: application/json' -d '{}' $U/runs/$RID/approve
curl -s -o $DM/s6_reject.json -w 'reject_with_key http=%{http_code}\n' -H "X-API-Key: $K" -H 'Content-Type: application/json' -d '{"record_id":"'$REC'","recommendation_hash":"'$RH'","approver":"Verification Reviewer","reason":"Container verification: rejected deliberately."}' $U/runs/$RID/reject
j $D/s6_reject.json "(b['run']['team_status'],b['run']['outcome'],b['run']['approval_status'],b['run']['purchase_record'])"
curl -s -o /dev/null -w 'second_decision http=%{http_code}\n' -H "X-API-Key: $K" -H 'Content-Type: application/json' -d '{}' $U/runs/$RID/approve
echo "## step7 (read-only memory mount)"; docker inspect -f '{{range .Mounts}}{{.Destination}} rw={{.RW}}{{"\n"}}{{end}}' pgverify-api-1 | grep -i memory
echo "## step8"; docker compose -p pgverify restart 2>&1 | tail -1
for i in $(seq 1 40); do st=$(docker inspect -f '{{.State.Health.Status}}' pgverify-api-1); [ "$st" = healthy ] && break; sleep 3; done; echo health=$st
REQ2='{"request":"Drive pulley seals look worn on VPW-CONV-BELT-02; the PM-9000 overhaul is due. Please advise."}'
curl -s -o $DM/s8_create.json -w 'create_after_restart http=%{http_code}\n' -H 'Content-Type: application/json' -d "$REQ2" $U/runs
j $D/s8_create.json "('record_id',b['request']['record_id'],'run',b['run']['run_id'])"
curl -s $U/runs > $D/s8_runs.json; j $D/s8_runs.json "('listed',[r.get('run_id') for r in (b.get('runs',b) if isinstance(b,dict) else b)])"
echo "## step9"; docker run --rm -v "$(cygpath -m $S/dk/probe_guard.py)":/probe/probe_guard.py:ro plantguard-api:m8 python /probe/probe_guard.py 2>&1 | tee $D/s9_guard.txt
echo "## step10"; docker compose -p pgverify stop 2>&1 | tail -1
docker run --rm -v pgverify_plantguard-state:/state:ro -v "$DW":/backup python:3.13.14-slim tar czf /backup/state.tgz -C /state . && echo backup_ok
docker volume create pgverify_restore >/dev/null
docker run --rm -v pgverify_restore:/state -v "$DW":/backup:ro python:3.13.14-slim sh -c "tar xzf /backup/state.tgz -C /state && stat -c '%u:%g %n' /state"
docker run -d --name pgverify-restore -p 127.0.0.1:8001:8000 -e PLANTGUARD_API_KEY -v pgverify_restore:/var/lib/plantguard/state -v "$DS/data/plantguard/mock_api":/app/data/plantguard/mock_api:ro -v "$DS/data/processed/plantguard":/app/data/processed/plantguard:ro -v "$DS/runtime/mock_api":/app/runtime/mock_api:ro -v "$DS/runtime/memory":/app/runtime/memory:ro --security-opt no-new-privileges:true --cap-drop ALL plantguard-api:m8 >/dev/null
for i in $(seq 1 40); do st=$(docker inspect -f '{{.State.Health.Status}}' pgverify-restore); [ "$st" = healthy ] && break; sleep 3; done; echo restored_health=$st
curl -s http://127.0.0.1:8001/runs > $D/s10_runs.json
$PY -I -c "import json,sys;g=lambda p:[r['run_id'] for r in (lambda b:b.get('runs',b) if isinstance(b,dict) else b)(json.load(open(p)))];a,b=g(sys.argv[1]),g(sys.argv[2]);print('original',a,'restored',b,'equal',a==b)" "$(cygpath -w $D/s8_runs.json)" "$(cygpath -w $D/s10_runs.json)"
echo "## logs, key scan, cleanup"
docker compose -p pgverify start >/dev/null 2>&1; docker logs pgverify-api-1 > $D/api_container.log 2>&1; docker logs pgverify-restore > $D/restore_container.log 2>&1; docker logs pgverify-nodata > $D/nodata_container.log 2>&1
echo "key occurrences: $(cat $D/*.log $D/*.json $D/*.txt 2>/dev/null | grep -v -x -F "$K" | grep -c -F "$K")"
docker image inspect $I --format 'image {{.Id}} {{.Created}}'
docker rm -f pgverify-restore pgverify-nodata >/dev/null; PLANTGUARD_API_KEY=x docker compose -p pgverify down 2>&1 | tail -1; docker volume rm pgverify_plantguard-state pgverify_restore pgverify_nodata >/dev/null; rm -f $D/state.tgz
docker ps -a --format '{{.Names}}' | grep pgverify || echo no_pgverify_containers_left
