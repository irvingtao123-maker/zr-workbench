set -euo pipefail
python3 verify.py
live=../phase6-20261221
app=$live/linux-runtime/postgres-local
state=$live/state/public8
mkdir -p "$state/outputs"
cp -al outputs/. "$state/outputs/"
chgrp -R 10081 "$state"
chmod -R g+rX,o-rwx "$state"
cp -a index/outputs/产品调查证据库/. "$state/outputs/产品调查证据库/"
docker stop -t 4 zr-phase8-research
docker rename zr-phase8-research zr-phase8-index-only
chown -R 65534:10081 "$state/outputs/产品调查证据库"
chmod -R u+rwX,g+rX,o-rwx "$state/outputs/产品调查证据库"
CACHE_DIR="$(realpath "$state/outputs/产品调查证据库")" bash start.sh
cmp backup/postgres-local/service.py "$app/service.py"
cmp backup/postgres-local/desk.js "$app/desk.js"
while read -r f; do
 install -o root -g 10081 -m 640 "patch/$f" "$app/$f"
done < <(cd patch && find . -type f)

docker exec zr-phase6-workbench python -B -c 'from release_manifest import inventory;import json;print(json.dumps(inventory()))' > manifest.next
install -o root -g 10081 -m 640 manifest.next "$app/release-v6.json"
docker exec zr-phase6-workbench python -B -c 'from release_manifest import ensure_release;ensure_release();import service;assert "product_investigation" in service.app.view_functions'
docker restart zr-phase6-workbench
