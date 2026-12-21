"""Read the host-only secret before serving requests as an unprivileged UID."""
import os
from pathlib import Path
import pwd

account = pwd.getpwnam("workbench")
os.umask(0o077)
provider = os.environ.get("WORKBENCH_MODEL_PROVIDER", "openai").strip().lower()
if provider not in {"openai", "deepseek"}:
    raise SystemExit("模型服务配置无效。")
name = provider + "_key"
key = Path("/run/secrets") / name
runtime = Path("/run/workbench")
runtime.mkdir(exist_ok=True)
os.chown(runtime, account.pw_uid, account.pw_gid)
copy = runtime / name
copy.write_bytes(key.read_bytes() if key.exists() else b"")
os.chown(copy, account.pw_uid, account.pw_gid)
os.environ[provider.upper() + "_KEY_FILE"] = str(copy)
# Read a data file only, never execute host scripts in this service.
rules = Path("/run/local-reading-rules/aliases.json")
if rules.is_file():
    target = runtime / "aliases.json"
    target.write_bytes(rules.read_bytes())
    os.chown(target, account.pw_uid, account.pw_gid)
os.setgroups([])
os.setgid(account.pw_gid)
os.setuid(account.pw_uid)
from gateway import run

run()
