source ops.sh
app=$live/linux-runtime/postgres-local
docker stop zr-phase7-builder zr-phase7-minutes
while read -r f; do
 if test ! -e "backup/linux-runtime/postgres-local/$f" && test -f "$app/$f"; then
   mkdir -p "reverted/$(dirname "$f")"
   mv "$app/$f" "reverted/$f"
 fi
done < <(cd patch && find . -type f)
cp -a backup/linux-runtime/postgres-local/. "$app/"
docker restart zr-phase6-workbench
