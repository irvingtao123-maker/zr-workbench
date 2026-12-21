set -euo pipefail
here=$PWD
test -s index/outputs/产品调查证据库/liquidation-seeds.json
mkdir -p index/outputs/产品调查证据库/verified worker/postgres-local
cp patch/*.py worker/postgres-local/
cp watch.py worker/postgres-local/
cp rank_client.py worker/postgres-local/deepseek_local.py
chmod -R a+rX worker
chown -R 65534:10081 index
chmod -R u+rwX,g+rX,o-rwx index
docker run -d --name zr-phase8-research --user 65534:65534 --read-only --cap-drop ALL --security-opt no-new-privileges --memory 2000m --cpus 1.5 --pids-limit 60 --restart unless-stopped  -v "$here/rank:/rank:ro" -v "$here/worker:/research:ro" -v "$here/index:/public:ro" -v "${CACHE_DIR:-$here/index/outputs/产品调查证据库}:/public/outputs/产品调查证据库" -v zr-phase6-pg-socket:/var/run/postgresql:ro  -e ZR_RESEARCH_WORKER=1 -e ZR_PUBLIC_ROOT=/public -e PGUSER=zr_research -e PGHOST=/var/run/postgresql -e PGDATABASE=zr_workbench  -w /research/postgres-local "$(docker inspect zr-phase6-workbench --format '{{.Config.Image}}')" python -B watch.py
