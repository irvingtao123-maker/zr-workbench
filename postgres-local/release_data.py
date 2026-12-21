"""A read-only cutover comparison. Outputs only counts and aggregate SHA-256."""
from pathlib import Path
import json
import os
import sys
import psycopg
from disaster_db import fingerprint

def collect(c):
    c.execute("set transaction isolation level repeatable read read only")
    # This release adds two tables. Login and ops logs change independently of business data.
    ignored={'desk.cloud_archive','desk.schema_release','desk.session','desk.log'}
    tables={name:info[:2] for name,info in fingerprint(c)['tables'].items()
            if name.split('.')[0] in ('zr','desk','vault') and name not in ignored}
    totals=c.execute("""select (select count(*) from zr.version),
          (select sum(size_bytes)::bigint from zr.version),(select count(distinct sha256) from zr.version),
          (select count(*) from zr.line),(select sum(amount)::text from zr.line),
          (select count(*) from desk.current_amount),(select count(*) from zr.citation),
          (select count(*) from desk.pp_page),(select count(*) from desk.fact_event),
          (select count(*) from zr.task),(select count(*) from desk.project_progress)""").fetchone()
    if not tables or 'zr.version' not in tables:raise RuntimeError('业务表覆盖不完整')
    return dict(tables=tables,summary=dict(zip('versions bytes unique_files claims total candidates citations pages reviews tasks progress'.split(),totals)))

if __name__=='__main__':
    os.umask(0o077)
    if len(sys.argv)!=3 or sys.argv[1] not in ('baseline','check'):raise SystemExit('release_data.py baseline|check FILE')
    output=Path(sys.argv[2])
    with psycopg.connect() as c:current=collect(c)
    if sys.argv[1]=='baseline':
        encoded=json.dumps(current,sort_keys=True,indent=2)
        with output.open('x') as f:f.write(encoded)
    else:
        before=json.loads(output.read_text())
        if current!=before:
            raise SystemExit('业务表发生变化，请停止切换并人工复核 '+','.join(n for n in current['tables'].keys()|before['tables'].keys()
              if current['tables'].get(n)!=before['tables'].get(n)))
    print('PASS',len(current['tables']),'tables',current['summary'])
