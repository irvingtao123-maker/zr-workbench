set -eu
live=../phase6-20261221/linux-runtime/postgres-local
docker stop zr-phase8-research zr-phase8-rank
while read -r f; do
 if test ! -e "backup/postgres-local/$f" && test -f "$live/$f"; then
  mkdir -p "reverted/$(dirname "$f")"
  mv "$live/$f" "reverted/$f"
 fi
done < <(cd patch && find . -type f)
cp -a backup/postgres-local/. "$live/"
docker restart zr-phase6-workbench
docker exec -i -u postgres zr-phase6-pg sh -c 'cat > "$PGDATA/pg_hba.conf"' <backup/pg_hba.conf
docker exec -i -u postgres zr-phase6-pg sh -c 'cat > "$PGDATA/pg_ident.conf"' <backup/pg_ident.conf
docker exec -u postgres zr-phase6-pg psql -U admin -d zr_workbench -c 'select pg_reload_conf()'
