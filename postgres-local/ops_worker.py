"""Run only a known workbench entry point. A dead supervisor cannot leave an orphan."""
import json
import logging
import os
from pathlib import Path
import re
import time
import runpy
import sys
import threading


class RequestLog(logging.Handler):
    """Accept only the fixed server diagnostic event, never format third-party messages."""
    def __init__(self, path):
        super().__init__(logging.WARNING)
        self.path = path

    def emit(self, record):
        if record.msg != 'request=%s handler=%s status=%d ms=%d reason=%s':
            return
        try:
            req, endpoint, status, ms, reason = record.args
            if not (re.fullmatch('[a-f0-9]{24}', req) and re.fullmatch('[A-Za-z0-9_.]{1,96}', endpoint)
                    and type(status) is int and 100 <= status <= 599 and type(ms) is int and ms >= 0
                    and re.fullmatch('[A-Za-z0-9_-]{1,64}', reason)):
                return
            data = dict(time=int(time.time()), request=req, handler=endpoint, status=status, ms=ms, reason=reason)
            if self.path.exists() and self.path.stat().st_size >= 512 * 1024:
                os.replace(self.path, self.path.with_suffix('.previous'))
            fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, 'a') as out:
                out.write(json.dumps(data) + '\n')
        except (OSError, TypeError, ValueError):
            # Never interrupt a request or attach raw exception data to the log.
            return


def exit_on_eof(fd):
    try:
        while os.read(fd, 1):
            pass
    finally:
        os._exit(1)


def main():
    parent_fd, lock_fd = map(int, sys.argv[1:3])
    if sys.argv[3:] not in (['service.py'], ['hub_sync.py', 'watch'],
                            ['cloud_worker.py', 'watch'], ['center_worker.py', 'watch']):
        return 2
    os.set_inheritable(lock_fd, False)
    os.set_inheritable(parent_fd, False)
    threading.Thread(target=exit_on_eof, args=(parent_fd,), daemon=True).start()
    sys.argv = sys.argv[3:]
    if sys.argv[0] == 'service.py' and 'PGHOST' in os.environ:
        path = Path(os.environ['PGHOST']).parent / 'ops-requests.jsonl'
        # Flask derives the app name from sys.argv[0] when runpy loads __main__.
        for name in ('service', '__main__'):
            logging.getLogger(name).addHandler(RequestLog(path))
    runpy.run_path(sys.argv[0], run_name='__main__')
    return 0


if __name__ == '__main__':
    sys.exit(main())
