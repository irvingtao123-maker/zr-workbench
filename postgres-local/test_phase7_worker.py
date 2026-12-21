"""Loopback pilot only. Poll uploaded versions until interrupted or --once."""
import os,re,sys,time
import psycopg
import service,center_worker,phase7
from psycopg.rows import dict_row
from contextlib import contextmanager

def pilot(name):
    if not re.fullmatch('zr_desk_test_[a-f0-9]{12}',name):
        raise ValueError('需要独立的演练库')
    os.environ['PGDATABASE']=name
    previous=None
    while True:
        with psycopg.connect(dbname=name,autocommit=True) as c:
            if c.execute("select status from zr.project").fetchall()!=[('演练',)]:
                raise ValueError('拒绝正式项目')
            current=c.execute('select id,sha256 from zr.version order by id').fetchall()
            if current and current!=previous:
                with psycopg.connect(dbname=name,autocommit=True,row_factory=dict_row) as worker:
                    worker.execute('set session authorization zr_extract')
                    center_worker.ingest(worker)
                result=phase7.run(c)
                print(result,flush=True)
                if not result.get('waiting'):previous=current
        if '--once' in sys.argv:return
        time.sleep(15)
if __name__=='__main__':pilot(sys.argv[1])
