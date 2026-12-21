set -eu
mkdir rank
chown 10081:65534 rank
chmod 750 rank
chmod 644 rank.py
docker run -d --name zr-phase8-rank --read-only --cap-drop ALL --user 10081:65534 --security-opt no-new-privileges --memory 192m --pids-limit 16 --restart unless-stopped  -v "$(realpath ../phase6-20261221/model-gateway):/model:ro" -v "$PWD/rank:/rank" -v "$PWD/rank.py:/app/rank.py:ro" -e PYTHONPATH=/model -e ZR_DEEPSEEK_KEY_FILE=/model/deepseek.key  "$(docker inspect zr-phase6-model-gateway --format '{{.Config.Image}}')" python -B /app/rank.py
