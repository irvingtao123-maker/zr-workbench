"""Register a dedicated local PKCE client. No raw OpenCloud configuration leaves the volume."""
import subprocess,time,sys
D=['/usr/local/bin/docker']
C='zhongrong-opencloud-pilot-cloud-1'
CHECK=r'''
set -eu
test "$OC_URL" = https://localhost:19200
cd /etc/opencloud
test ! -e idp.yaml && test -s opencloud.yaml
test "$(stat -c %a opencloud.yaml)" = 600
verify() {
 for k in web OpenCloudDesktop OpenCloudAndroid OpenCloudIOS zhongrong-workbench; do
   test "$(grep -Ec "^ *- id: $k$" "$1")" = 1 || return 1
 done
 grep -Fq -- 'https://localhost:19200/workbench-api/callback' "$1"
}
has_client() {
 test "$(grep -Ec '^ *- id: zr-local-pg$' "$1")" = 1 &&
 awk '/^ *- id: / {wanted=($3=="zr-local-pg")} wanted && $2=="http://127.0.0.1:19312/oidc/callback" {ok=1} END {exit !ok}' "$1"
}
'''
UPDATE=CHECK+r'''
umask 077
verify opencloud.yaml
if has_client opencloud.yaml; then echo unchanged;exit;fi
test ! -e .pre-zr-local-pg-20261218
if grep -qE 'zr-local-pg|127\.0\.0\.1:19312' opencloud.yaml; then exit 5;fi
test "$(grep -cx '  clients:' opencloud.yaml)" = 1
test "$(grep -c '^  - id:' opencloud.yaml)" = 5
test "$(grep -c '^  # Zhongrong local PKCE client$' opencloud.yaml)" = 1
cp -p opencloud.yaml .pre-zr-local-pg-20261218
w=$(mktemp .pg-client.XXXXXXXX)
awk '/^  # Zhongrong local PKCE client$/ {
  print "  - id: zr-local-pg"
  print "    name: Zhongrong Local PostgreSQL"
  print "    trusted: false"
  print "    secret: \"\""
  print "    redirect_uris:"
  print "    - http://127.0.0.1:19312/oidc/callback"
  print "    post_logout_redirect_uris: []"
  print "    origins: []"
  print "    application_type: native"
} {print}' opencloud.yaml > "$w"
verify "$w"
has_client "$w"
cmp -s opencloud.yaml .pre-zr-local-pg-20261218
mv "$w" opencloud.yaml
sha256sum opencloud.yaml > .zr-local-pg-applied.sha256
echo changed
'''
NATIVE=CHECK+r'''
umask 077
verify opencloud.yaml
has_client opencloud.yaml
sha256sum -c .zr-local-pg-applied.sha256 >/dev/null
check_native() {
  awk '/^ *- id: / {wanted=($3=="zr-local-pg")} wanted && $1=="application_type:" && $2=="native" {ok=1} END {exit !ok}' "$1"
}
if check_native opencloud.yaml; then echo unchanged;exit;fi
test ! -e .pre-zr-native-20261218
cp -p opencloud.yaml .pre-zr-native-20261218
w=$(mktemp .pg-client.XXXXXXXX)
awk '/^ *- id: /{wanted=($3=="zr-local-pg")} wanted && $1=="application_type:" && $2=="\"\"" {$0="    application_type: native";n++} {print} END {exit (n!=1)}' opencloud.yaml > "$w"
verify "$w"
has_client "$w"
check_native "$w"
cmp -s opencloud.yaml .pre-zr-native-20261218
mv "$w" opencloud.yaml
sha256sum opencloud.yaml > .zr-local-pg-applied.sha256
echo changed
'''
# Enable SSO only on the registered local app with its single fixed callback.
# This changes the identifier confirmation screen, not membership or cloud roles.
SSO=CHECK+r'''
umask 077
verify opencloud.yaml && has_client opencloud.yaml || exit 1
sha256sum -c .zr-local-pg-applied.sha256 >/dev/null
check_scope() {
  awk '/^ *- id: / {wanted=($3=="zr-local-pg");next}
    wanted && $1=="-" {n++;if ($2=="http://127.0.0.1:19312/oidc/callback") ok++}
    wanted && $1=="application_type:" && $2=="native" {native++}
    wanted && $1=="origins:" && $2=="[]" {origins++}
    wanted && $1=="trusted:" && $2==target {matches++}
    END {exit !(matches==1 && native==1 && origins==1 && n==1 && ok==1)}' target="$2" "$1"
}
if check_scope opencloud.yaml true || awk '/^  - id: / {wanted=($3=="zr-local-pg")} wanted && $1=="trusted:" && $2=="true" {sso=1} wanted && $2=="https://localhost:19200/project-desk/oidc/callback" {cb=1} END {exit !(sso && cb)}' opencloud.yaml; then echo unchanged;exit;fi
check_scope opencloud.yaml false
test ! -e .pre-zr-local-sso-20261219
w=$(mktemp .pg-sso.XXXXXXXX)
awk '/^ *- id: / {wanted=($3=="zr-local-pg")}
  wanted && $1=="trusted:" && $2=="false" {sub("trusted: false","trusted: true");n++}
  {print} END {exit (n!=1)}' opencloud.yaml > "$w"
verify "$w" && has_client "$w" && check_scope "$w" true || exit 1
sha256sum -c .zr-local-pg-applied.sha256 >/dev/null
cp -p opencloud.yaml .pre-zr-local-sso-20261219
mv "$w" opencloud.yaml
sha256sum opencloud.yaml > .zr-local-pg-applied.sha256
echo changed
'''
# Move the project desk callback to the same HTTPS origin, retaining the legacy
# HTTP callback registration for older local releases during rollback.
UNIFIED=CHECK+r'''
umask 077
verify opencloud.yaml
has_client opencloud.yaml
unified() {
 awk '/^  - id: / {wanted=($3=="zr-local-pg")} wanted && $2=="https://localhost:19200/project-desk/oidc/callback" {cb++} wanted && $2=="https://localhost:19200/project-desk/signed-out" {logout++} END {exit !(cb==1 && logout==1)}' "$1"
}
if unified opencloud.yaml; then echo unchanged;exit;fi
sha256sum -c .zr-local-pg-applied.sha256 >/dev/null
test ! -e .pre-zr-unified-logout-20261221
w=$(mktemp .pg-unified.XXXXXXXX)
awk '/^  - id: / {wanted=($3=="zr-local-pg")}
 wanted && $2=="http://127.0.0.1:19312/oidc/callback" {print;print "    - https://localhost:19200/project-desk/oidc/callback";cb++;next}
 wanted && $1=="post_logout_redirect_uris:" && $2=="[]" {print "    post_logout_redirect_uris:";print "    - https://localhost:19200/project-desk/signed-out";logout++;next}
 {print} END {exit !(cb==1 && logout==1)}' opencloud.yaml > "$w"
verify "$w" && has_client "$w" && unified "$w"
cp -p opencloud.yaml .pre-zr-unified-logout-20261221
mv "$w" opencloud.yaml
sha256sum opencloud.yaml > .zr-local-pg-applied.sha256
echo changed
'''
ACTIVE=CHECK+r'''
r=/var/lib/opencloud/idp/tmp/identifier-registration.yaml
verify "$r" && has_client "$r" &&
 awk '/^ *- id: / {wanted=($3=="zr-local-pg")} wanted && $1=="application_type:" && $2=="native" {ok=1} wanted && $1=="trusted:" && $2=="true" {sso=1} wanted && $2=="https://localhost:19200/project-desk/oidc/callback" {cb=1} wanted && $2=="https://localhost:19200/project-desk/signed-out" {logout=1} END {exit !(ok && sso && cb && logout)}' "$r" && echo active
'''
def run(script):
    a=subprocess.run(D+['exec','-i',C,'sh','-s'],input=script,text=True,capture_output=True,timeout=20)
    if a.returncode:return 'not verified'
    return a.stdout.strip()
if __name__=='__main__':
    if sys.argv[1:] not in (['check'],['install']):raise SystemExit('use check or install')
    if sys.argv[1]=='install':
        r=run(UPDATE)
        if r=='unchanged':r=run(NATIVE)
        if r not in ('changed','unchanged'):raise SystemExit('registration precondition failed')
        # On an already upgraded client the earlier one-callback scope check
        # is intentionally skipped. UNIFIED checks the existing registration.
        enabled=run(SSO) if run(ACTIVE)!='active' else 'unchanged'
        if enabled not in ('changed','unchanged'):raise SystemExit('local SSO precondition failed')
        if enabled=='changed':r='changed'
        unified=run(UNIFIED)
        if unified not in ('changed','unchanged'):raise SystemExit('unified callback precondition failed')
        if unified=='changed':r='changed'
        print(r,flush=True)
        if r=='changed':subprocess.run(D+['restart','--time','15',C],check=True,timeout=90,stdout=subprocess.DEVNULL)
    for _ in range(60 if sys.argv[1]=='install' else 1):
        if run(ACTIVE)=='active':
            print('PASS local callback and SSO active, five existing clients retained')
            break
        time.sleep(1)
    else:raise SystemExit('registration is not active')
