"""Read the host-only secret before serving requests as an unprivileged UID."""
import os
from pathlib import Path
import pwd

account = pwd.getpwnam("workbench")
os.umask(0o077)
key = Path("/run/secrets/openai_key")
runtime = Path("/run/workbench")
runtime.mkdir(exist_ok=True)
os.chown(runtime, account.pw_uid, account.pw_gid)
copy = runtime / "openai_key"
copy.write_bytes(key.read_bytes() if key.exists() else b"")
os.chown(copy, account.pw_uid, account.pw_gid)
os.environ["OPENAI_KEY_FILE"] = str(copy)
os.setgroups([])
os.setgid(account.pw_gid)
os.setuid(account.pw_uid)
from gateway import run

run()
