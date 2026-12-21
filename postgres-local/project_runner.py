import psycopg
from psycopg.rows import dict_row
import center_worker,project_build

def tick(name,previous):
    with psycopg.connect(dbname=name,autocommit=True,row_factory=dict_row) as worker:
        worker.execute('set session authorization zr_extract')
        center_worker.ingest(worker)
    return project_build.advance(name,previous)
