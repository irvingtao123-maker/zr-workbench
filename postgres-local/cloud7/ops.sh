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
build(){
 cp -a patch/. next/postgres-local/
 chown -R root:10081 next
 chmod -R u+rwX,g+rX,o-rwx next
 docker run --rm "${common[@]}" "$image" python -B -c 'import service,runner,center_worker;from release_manifest import inventory;import json;print(json.dumps(inventory()))' >manifest
 install -o root -g 10081 -m640 manifest next/postgres-local/release-v6.json
}
init(){
 docker run --rm "${common[@]}" "$image" python -B -c 'from runner import prepare
class Export:
 def execute(self,q):print(q+";")
prepare(Export())' >schema.sql
 echo 'create table desk.project_pool(id text primary key,used boolean default false);' >>schema.sql
 cat schema.sql grants.sql | pg -1 -q
 run runner.py once
}
