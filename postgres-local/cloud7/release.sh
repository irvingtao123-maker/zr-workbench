source ops.sh
[[ $db == zr_workbench ]]
docker exec -u postgres zr-phase6-pg sh -c 'cd "$PGDATA";sed -i "/^local all all reject/i local zr_workbench zr_builder scram-sha-256" pg_hba.conf'
pg -q -c 'grant connect on database zr_workbench to zr_builder;select pg_reload_conf()'
init
run compare7.py
run cloud_smoke.py
