"""Generate the Wulanchabu bridge overlay without changing its bound DAV root."""
import hashlib
from pathlib import Path
import sys

DIRECTORY = '''
from pathlib import Path
import tempfile, shutil
scratch=tempfile.TemporaryDirectory()
def open_directory():
    # SQLite needs writable shared memory to replay a WAL. Copy only a stable
    # generation into private tmpfs and reject races or missing source files.
    paths=[Path('/directory/platform.sqlite3'+suffix) for suffix in ('','-wal')]
    def version(p):
        try:
            stat=p.stat()
            return stat.st_ino,stat.st_ctime_ns,stat.st_mtime_ns,stat.st_size
        except FileNotFoundError:
            return None
    folder=Path(tempfile.mkdtemp(dir=scratch.name))
    before=list(map(version,paths))
    require(before[0] and sum(x[-1] for x in before if x)<48*1024**2)
    for path,meta in zip(paths,before):
        if meta:shutil.copyfile(path,folder/path.name)
    require(before==list(map(version,paths)))
    conn=sqlite3.connect(folder/paths[0].name)
    conn.execute("pragma query_only=on")
    conn.row_factory=sqlite3.Row
    return conn,folder
directory=None
def check_directory():
    global directory,current_folder
    if directory is not None:
        directory.close()
        shutil.rmtree(current_folder)
    directory,current_folder=open_directory()
    rows=directory.execute("""select b.spaceId,b.ownerId from sync_bindings b
        join biz_projects p on p.id=b.projectId where b.projectId=?
        and b.id like 'managed-%' and p.archived=0""",(pid,)).fetchall()
    require(len(rows)==1 and rows[0][0]==scope[1] and
        rows[0][1]==db.execute("select ownerId from sync_bindings where projectId=? and enabled=1 and id like 'managed-%'",(pid,)).fetchone()[0])
check_directory()
'''


def build(src, out):
    root = Path(__file__).resolve().parents[1]
    reader = (src/'phase6_cloud_reader.py').read_text()
    if hashlib.sha256(reader.encode()).hexdigest() != 'ae0f55e24194cd00eaa3bcfb9177c10c27ed48e933574431dfeb828dde48f789':
        raise ValueError('unexpected bridge version')
    reader = reader[:reader.index('def listing():')] + DIRECTORY + reader[reader.index('def listing():'):]
    reader = reader[:reader.index('users={}')] + "check_directory()\ndirectory.execute('begin')\n" + (root/'cloud_reader.py').read_text().split('require(scope==binding())\n')[-1]
    source = (root/'cloud_source.py').read_text().split('prelude+r"""')[1].split('"""')[0]
    sink = (root/'delivery_sink.py').read_text().replace('https://localhost:19200','https://8.160.173.196:18436')

    def live(s):
        for key in ('db.execute("select id,role,status','db.execute("select id,name','_projects(db,','_policy(db,','policies(db,'):
            s = s.replace(key,key.replace('db','directory'))
        return s
    source = source.replace('def verify():','def verify():\n    check_directory()')
    source = source.replace("role in ('admin','lawyer')", "role in ('admin','lawyer','case_reader')")
    source = source.replace("        if plan['archive'] and projects:", """        if u['role']=='case_reader':
            if (plan['subject']==u['id'] and not plan['write'] and not plan['archive']
                and projects and not projects[0]['archived'] and projects[0]['access']=='viewer' and m._visible(user,pol)):
                return
            continue
        if plan['archive'] and projects:""")
    sink = sink.replace('def managed_check(crumbs,fid):','def managed_check(crumbs,fid):\n    check_directory()')
    out.mkdir(exist_ok=True)
    for name, body in [('phase6_cloud_reader.py',reader),('phase6_cloud_source.txt',source),('delivery_sink.py',sink)]:
        code = live(body)
        compile(code,name,'exec')
        (out/name).write_text(code)


if __name__ == '__main__':
    build(Path(sys.argv[1]),Path(sys.argv[2]))
