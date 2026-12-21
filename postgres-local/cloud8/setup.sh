set -euo pipefail
umask 077
here=$PWD
live=$PWD/../phase6-20261221
pg(){ docker exec -i -u postgres zr-phase6-pg psql -X -v ON_ERROR_STOP=1 -U admin -d zr_workbench "$@"; }
mkdir backup
docker exec -u postgres zr-phase6-pg pg_dump -U admin -Fc zr_workbench > backup/pre.dump
docker exec -i -u postgres zr-phase6-pg pg_restore -l <backup/pre.dump >backup/catalog
cp -a "$live/linux-runtime/postgres-local" backup/
docker exec -u postgres zr-phase6-pg sh -c 'cat "$PGDATA/pg_hba.conf"' >backup/pg_hba.conf
docker exec -u postgres zr-phase6-pg sh -c 'cat "$PGDATA/pg_ident.conf"' >backup/pg_ident.conf
{
 cat schema.sql seed.sql
 echo "select setval('desk.research_run_id_seq',max(id)) from desk.research_run;"
 echo "select count(*) from desk.research_scope;"
} | pg -1
docker exec -u postgres zr-phase6-pg sh -c '
cd "$PGDATA"
echo "research8 nobody zr_research" >>pg_ident.conf
sed -i "/^local all all reject/i local zr_workbench zr_research peer map=research8" pg_hba.conf'
pg -c 'select pg_reload_conf()'
