"""Append explicit phase and filing-stage registrations without editing the imported project."""
from flask import abort, g


PHASES = ('s1', 's2', 's3', 's4')
STAGES = ('preparation', 'filing', 'followup', 'distribution')
HISTORY = """SELECT phase, stage, note, actor,
    to_char(created AT TIME ZONE 'Asia/Shanghai','YYYY-MM-DD HH24:MI') AS at, rev
    FROM desk.project_progress WHERE project_id=%s ORDER BY rev DESC"""


def current(one):
    role = g.user['level']
    if role not in ('admin', 'operator', 'lawyer', 'reader'):
        abort(403)
    project = one("SELECT name,status,phase,stage FROM zr.project WHERE id=%s", (g.p,))
    if not project:
        abort(404)
    project.update(rev=None, at=None, note=None, registered=False)
    if role == 'reader':
        latest = one('SELECT phase,stage FROM desk.reader_progress()')
        if latest:
            project.update(latest, registered=True)
    else:
        latest = one(HISTORY + " LIMIT 1", (g.p,))
        project['rev'] = 0
        if latest:
            project['registered'] = True
            project.update({k: latest[k] for k in ('phase', 'stage', 'rev', 'at', 'note')})
    return project


def install(app, one, rows, guard, field, audit):
    @app.get('/api/project-progress')
    def project_progress_history():
        guard('admin', 'operator', 'lawyer')
        return dict(items=rows(HISTORY, (g.p,)))

    @app.post('/api/project-progress')
    def register_project_progress():
        guard('admin', 'operator')
        if set(g.body) != {'phase', 'stage', 'note', 'rev'}:
            abort(400)
        phase, stage = field('phase'), field('stage')
        note, rev = field('note', 500).strip(), g.body['rev']
        if phase not in PHASES or stage not in STAGES:
            abort(400, '请选择项目阶段和申报环节')
        if type(rev) is not int or not 0 <= rev < 2**63 - 1:
            abort(400)
        # Reject stale or skipped revisions. The unique key resolves simultaneous saves.
        saved = one("""INSERT INTO desk.project_progress(project_id,rev,phase,stage,note,actor)
            SELECT %s,%s,%s,%s,%s,%s
            WHERE coalesce((SELECT max(rev) FROM desk.project_progress WHERE project_id=%s),0)=%s
            ON CONFLICT (project_id,rev) DO NOTHING RETURNING rev""",
            (g.p, rev + 1, phase, stage, note, g.name, g.p, rev))
        if not saved:
            abort(409, '项目进度已更新，请刷新核对后再登记')
        audit('登记项目进度', str(saved['rev']))
        return saved
