source ops.sh
cp -a backup/linux-runtime next
mkdir -m700 test-state minute
chown 10081:10081 test-state minute
key=$(openssl rand -hex 30)
echo "create role zr_builder login password '$key' nosuperuser nocreatedb nocreaterole connection limit 10; grant connect on database zr_parity7 to zr_builder;" | pg -q
printf 'localhost:5432:*:zr_builder:%s\n' "$key" >pgpass
chown 10081:10081 pgpass
chmod 600 pgpass
docker exec -u postgres zr-phase6-pg sh -c 'cd "$PGDATA"; sed -i "/^local all all reject/i local zr_parity7 zr_builder scram-sha-256\nlocal zr_parity7 zr_web,zr_extract peer map=zrdesk" pg_hba.conf'
pg -c 'select pg_reload_conf()'
build
init
