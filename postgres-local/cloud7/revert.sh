source ops.sh
[[ $db == zr_workbench ]]
app=$live/linux-runtime/postgres-local
if has_builder "$builder"; then docker stop "$builder"; else [[ $? == 1 ]]; fi
while read -r f; do
 if test ! -e "backup/linux-runtime/postgres-local/$f" && test -f "$app/$f"; then
   mkdir -p "reverted/$(dirname "$f")"
   mv "$app/$f" "reverted/$f"
 fi
done < <(cd patch && find . -type f)
cp -a backup/linux-runtime/postgres-local/. "$app/"
docker restart zr-phase6-workbench
restore_builder
