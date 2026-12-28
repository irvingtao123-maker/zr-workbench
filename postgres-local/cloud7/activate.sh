source ops.sh
[[ $db == zr_workbench ]]
pause_builder
run runner.py once
run cloud_smoke.py
docker exec zr-phase6-workbench python -B -c 'from release_manifest import ensure_release;ensure_release()'
app=$live/linux-runtime/postgres-local
while read -r f; do
 install -o root -g 10081 -m640 "next/postgres-local/$f" "$app/$f"
done < <(cd patch && find . -type f)
install -o root -g 10081 -m640 manifest "$app/release-v6.json"
docker exec zr-phase6-workbench python -B -c 'import service;from release_manifest import ensure_release;ensure_release()'
docker run -d --name zr-phase7-builder --restart unless-stopped "${args[@]}" "$image" python -B runner.py watch
docker restart zr-phase6-workbench
