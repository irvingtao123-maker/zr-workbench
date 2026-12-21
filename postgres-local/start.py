"""Launch the local workbench. Database provisioning is a separate maintenance step."""
from ops_watch import cli

if __name__ == '__main__':
    raise SystemExit(cli(['start']))
