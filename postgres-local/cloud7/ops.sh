set -euo pipefail
umask 077
live=$(realpath ../phase6-20261221)
base=$PWD
db=${DB:-zr_parity7}
pg(){ docker exec -i -u postgres zr-phase6-pg psql -X -v ON_ERROR_STOP=1 -U admin -d "$db" "$@"; }
image=$(docker inspect zr-phase6-workbench --format '{{.Config.Image}}')
state=$base/test-state
if [[ $db == zr_workbench ]];then state=$live/state;fi
common=(--read-only --cap-drop ALL --security-opt no-new-privileges --network none --user 10081:10081 --memory 2g --cpus 2 --pids-limit 100 --tmpfs /tmp:rw,noexec,nosuid,size=512m -e HOME=/state -e PGHOST=/var/run/postgresql -e PGDATABASE="$db" -e ZR_OCR_ROOT=/ocr -e ZR_DEPLOYMENT=/private/config/deployment.json -e ZR_PRIVACY_RULES=/private/config/privacy.json -v "$live/ocr-layout:/ocr:ro" -v "$live/config/deployment.json:/private/config/deployment.json:ro" -v "$live/config/privacy.json:/private/config/privacy.json:ro" -v "$live/originals:/private/originals:ro" -v "$state:/state" -v "$base/next:/release:ro" -v zr-phase6-pg-socket:/var/run/postgresql:ro -w /release/postgres-local)
args=("${common[@]}" -e PGUSER=zr_builder -e PGPASSFILE=/private/builder -v "$base/pgpass:/private/builder:ro" -v "$base/minute:/minute:ro")
run(){ docker run --rm "${args[@]}" "$image" python -B "$@"; }
# A maintenance run can be retried before activation. Keep the previous
# container stopped (including its restart policy) with its release for rollback.
builder=zr-phase7-builder
previous_builder=$builder-previous-$(printf '%s' "$base" | sha256sum | cut -c1-12)
has_builder(){
 local names
 names=$(docker ps -a --format '{{.Names}}') || return 2
 grep -Fxq -- "$1" <<<"$names"
}
pause_builder(){
 [[ $db == zr_workbench ]] || return 1
 if has_builder "$previous_builder"; then
   [[ -f builder.paused && $(docker inspect -f '{{.State.Running}}' "$previous_builder") == false ]] || return 1
   if has_builder "$builder"; then return 1; else [[ $? == 1 ]] || return 1; fi
 elif [[ $? != 1 ]]; then return 1
 elif has_builder "$builder"; then
   if [[ ! -e builder.paused ]]; then
     docker inspect -f '{{.State.Running}}' "$builder" >builder.state || return 1
     mv builder.state builder.paused || return 1
   fi
   docker stop "$builder" >/dev/null || return 1
   docker rename "$builder" "$previous_builder" || return 1
 else [[ $? == 1 && ! -e builder.paused ]] || return 1
 fi
}
restore_builder(){
 [[ $db == zr_workbench ]] || return 1
 if has_builder "$builder"; then
   docker rename "$builder" "$builder-reverted-$(date +%s)" || return 1
 else [[ $? == 1 ]] || return 1
 fi
 if [[ -f builder.paused ]]; then
   docker rename "$previous_builder" "$builder" || return 1
   if [[ $(cat builder.paused) == true ]]; then docker start "$builder" >/dev/null || return 1; fi
   mv builder.paused builder.restored
 fi
}
build(){
 cp -a patch/. next/postgres-local/
 chown -R root:10081 next
 chmod -R u+rwX,g+rX,o-rwx next
 docker run --rm "${common[@]}" "$image" python -B -c 'import service,runner,center_worker;from release_manifest import inventory;import json;print(json.dumps(inventory()))' >manifest
 install -o root -g 10081 -m640 manifest next/postgres-local/release-v6.json
}
init(){
 [[ $db == zr_workbench || $db == zr_parity7 ]] || return 1
 test -s patch/reviewer.sql || return 1
 for scope in root child; do
   docker run --rm "${common[@]}" "$image" python -B -c 'from runner import prepare
import sys
class Export:
 def __init__(self,name):self.info=self;self.dbname=name
 def execute(self,q):
  if q.startswith("select to_reg"):return self
  print(q+";")
 def fetchone(self):return [True]
prepare(Export("zr_workbench" if sys.argv[1]=="root" else "zr_project_000000000000"))' "$scope" >"$scope.sql"
 done
 cp child.sql schema.sql
 if [[ $db == zr_workbench ]]; then
   cp root.sql schema.sql
   if [[ $(pg -Atq -c "select to_regclass('hub.team_owner') is null" </dev/null) == t ]]; then
     cat patch/team_upgrade.sql root.sql >schema.sql
   fi
 fi
 echo 'create table if not exists desk.project_pool(id text primary key,used boolean default false);' >>schema.sql
 # Apply the versioned grant file from this release. Each target must be
 # registered locally and carry the same root project, including unused slots.
 test -s patch/grants.sql || return 1
 local root children name
 root=$(pg -Atq -c 'select id from zr.project') || return 1
 [[ $root =~ ^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$ ]] || return 1
 cat schema.sql patch/grants.sql | pg -1 -q -f - || return 1
 children=$(pg -Atq -c 'select id from desk.project_catalog union select id from desk.project_pool order by id') || return 1
 # A restored staging catalog could refer to production child databases in
 # the same cluster. Never follow copied references from the parity database.
 if [[ $db == zr_parity7 && -n $children ]]; then
   echo '验收库含子库映射，禁止跨库升级，请使用独立空白验收环境' >&2
   return 1
 fi
 while IFS= read -r name; do
   [[ -n $name ]] || continue
   [[ $name =~ ^zr_project_[a-f0-9]{12}$ ]] || return 1
   (
     db=$name
     # docker exec -i must not consume subsequent project names in the loop.
     [[ $(pg -Atq -c "select id from zr.project where status='本地独立项目'" </dev/null) == "$root" ]] || exit 1
     cat patch/reviewer.sql child.sql patch/grants.sql | pg -1 -q -v root_project="$root" -f - || exit 1
   ) || return 1
 done <<<"$children"

 run runner.py once
}
