"""启动本机业务平台，复用 OpenCloud 身份、已有文件和独立业务卷。"""
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
from uuid import UUID

root = Path(__file__).resolve().parent
private = root / ".local"
private.mkdir(mode=0o700, exist_ok=True)
credentials = private / "accounts.json"
if not credentials.exists():
    accounts = {"admin": secrets.token_urlsafe(24)}
    with os.fdopen(os.open(credentials, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as output:
        json.dump(accounts, output, indent=2)
        output.write("\n")
else:
    accounts = json.loads(credentials.read_text())

tls = private / "tls"
tls.mkdir(mode=0o700, exist_ok=True)
if not (tls / "localhost-leaf.key").exists() and not (tls / "localhost-leaf.crt").exists():
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-sha256", "-nodes",
         "-days", "180", "-subj", "/O=Zhongrong Local Workbench/CN=localhost",
         "-addext", "subjectAltName=DNS:localhost",
         "-addext", "basicConstraints=critical,CA:FALSE",
         "-addext", "keyUsage=critical,digitalSignature,keyEncipherment",
         "-addext", "extendedKeyUsage=serverAuth",
         "-keyout", str(tls / "localhost-leaf.key"), "-out", str(tls / "localhost-leaf.crt")],
        check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
compose = ["docker", "compose", "-f", str(root / "compose.yaml")]
key_path = private / "openai_key"
if not key_path.exists():
    key_path.touch(mode=0o600, exist_ok=False)
subprocess.run(
    [*compose, "run", "--rm", "--no-deps", "-T", "-e", "IDM_ADMIN_PASSWORD",
     "--entrypoint", "/bin/sh", "cloud", "-ec",
     "if [ ! -s /etc/opencloud/opencloud.yaml ]; then opencloud init --insecure true --quiet; fi"],
    cwd=root, env={**os.environ, "IDM_ADMIN_PASSWORD": accounts["admin"]}, check=True,
)
subprocess.run([*compose, "up", "-d", "cloud"], cwd=root, check=True)
subprocess.run([sys.executable, str(root / "register-client.py")], cwd=root, check=True)
admin_id = subprocess.check_output(
    [*compose, "exec", "-T", "cloud", "awk", "$1 == \"admin_user_id:\" {print $2}", "/etc/opencloud/opencloud.yaml"],
    cwd=root, text=True,
).strip()
bootstrap = private / "bootstrap.env"
setting = "WORKBENCH_BOOTSTRAP_ID=" + str(UUID(admin_id)) + "\n"
if bootstrap.exists() and bootstrap.read_text() != setting:
    sys.exit("云盘管理员标识发生变化，请核对当前挂载的云盘实例。")
if not bootstrap.exists():
    bootstrap.write_text(setting)
    bootstrap.chmod(0o600)
peer = private / "opencloud-peer.crt"
cert = subprocess.check_output([*compose, "exec", "-T", "cloud", "cat", "/var/lib/opencloud/proxy/server.crt"], cwd=root)
if not peer.exists() or peer.read_bytes() != cert:
    peer.write_bytes(cert)
subprocess.run([*compose, "up", "-d", "--build"], cwd=root, check=True)
subprocess.run([*compose, "exec", "-T", "portal", "nginx", "-s", "reload"], cwd=root, check=True)
