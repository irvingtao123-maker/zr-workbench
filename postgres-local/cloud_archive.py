"""Confirm one manager-authorized, independent copy in the local evidence register."""
import hashlib
import subprocess
from pathlib import PurePosixPath
from uuid import UUID

from flask import abort, g, request
from psycopg.errors import LockNotAvailable

import cloud_oidc
import cloud_source

CHANGED = '原件、版本或授权已变化，请刷新后核对'
SCOPE = '仅可归档已完成处理、全体内部成员可见的正式项目资料'
ROUTE = '/api/cloud/input/<uuid:jid>/archive'


def source(row, *, probe):
    """The source verifies the managed root, manager, file identity and visibility."""
    try:
        data = cloud_source.read(row, subject=row['subject'], probe=probe, write=True, archive=True)
    except (cloud_source.Unavailable, OSError, subprocess.TimeoutExpired):
        abort(409, CHANGED)
    if not probe and (not isinstance(data, bytes) or len(data) != row['bytes']
                      or hashlib.sha256(data).hexdigest() != row['sha']):
        abort(409, CHANGED)
    return data


def install(app, one, rows, guard, audit, register, content):
    def load(jid):
        row = one("""SELECT j.id,j.fid,j.path,j.sha,j.rev,j.bytes,j.etag,j.state,s.scope,s.subject,a.*
                   FROM hub.job j CROSS JOIN LATERAL hub.source(j.id) s
                   LEFT JOIN LATERAL hub.archive_info(j.id) a ON true WHERE j.id=%s""", (jid,))
        if not row:
            abort(404, CHANGED)
        return row

    def plan(row):
        name = PurePosixPath(row['path']).name
        view = dict(allowed=False, reason='', rev=row['rev'], sha=row['sha'], file=None,
                    edition=None, prior=None, mode=None, title=name, superseded=False)
        if row['state'] != '已完成':
            return dict(view, reason='待该文件处理完成后再核对归档')
        if not row['eligible']:
            return dict(view, reason=SCOPE)
        if (row['previous_rev'] or 0) > row['rev']:
            abort(409, CHANGED)
        # A current matching hash can be reused. An unrelated or ambiguous
        # local lineage must never be advanced by the cloud version counter.
        matches = rows("""SELECT v.id,v.edition,d.title,
                  EXISTS (SELECT FROM zr.version n WHERE n.prior=v.id) superseded
                  FROM zr.version v JOIN zr.document d ON d.id=v.doc
                  WHERE v.sha256=%s AND v.size_bytes=%s LIMIT 2""", (row['sha'], row['bytes']))
        if row['archived']:
            if row['recorded_sha'] != row['sha']:
                abort(409, CHANGED)
            match = next((m for m in matches if m['id'] == row['archived']), None)
            if not match:
                abort(409, CHANGED)
            return dict(view, file=match['id'], title=match['title'], edition=match['edition'],
                        mode=row['recorded_mode'], prior=row['recorded_prior'],
                        superseded=match['superseded'], reason='该版本已归档')
        previous = row['previous']
        if matches:
            local = matches[0]
            if len(matches) != 1 or local['superseded'] or previous and previous != local['id']:
                return dict(view, reason='相同内容涉及历史版本或多份档案，请先核对本机版本')
            return dict(view, allowed=True, mode='reuse', prior=local['id'],
                        edition=local['edition'], title=local['title'])
        if name.lower().endswith(('.csv', '.zip')):
            return dict(view, reason='请先核对原始表格或分卷材料，再按项目支持的格式归档')
        if not previous:
            return dict(view, allowed=True, mode='new', edition=1)
        if not row['owned']:
            return dict(view, reason='此前引用的是已有档案，不能用云盘副本覆盖原档案')
        last = one("""SELECT v.edition,d.title FROM zr.version v JOIN zr.document d ON d.id=v.doc
                      WHERE v.id=%s AND NOT EXISTS (SELECT FROM zr.version n WHERE n.prior=v.id)""",
                   (previous,))
        if not last:
            return dict(view, reason='本机已有其他后续版本，请核对版本历史')
        return dict(view, allowed=True, mode='version', prior=previous,
                    edition=last['edition'] + 1, title=last['title'])

    def check(view):
        if not (view['allowed'] or view['file']) or view['superseded']:
            abort(409, view['reason'] if not view['file'] else CHANGED)
        if (g.body['rev'], g.body['sha'], g.body['prior']) != (
                view['rev'], view['sha'], str(view['prior']) if view['prior'] else None):
            abort(409, CHANGED)

    @app.route(ROUTE, methods=['GET', 'POST'])
    def confirm_cloud_archive(jid):
        writing = request.method == 'POST'
        guard('admin', 'operator', 'lawyer')
        if writing:
            if not g.cloud or (g.user['level'] != 'operator' and not g.get('team_work')):
                abort(403)
            if set(g.body) != {'confirm', 'rev', 'sha', 'prior'} or g.body['confirm'] is not True \
                    or type(g.body['rev']) is not int or not isinstance(g.body['sha'], str):
                abort(400, '请明确确认当前版本的归档范围')
            if g.body['prior'] is not None:
                try:
                    UUID(str(g.body['prior']))
                except ValueError:
                    abort(400)

        row = load(jid)
        if not g.cloud or row['epoch'] is None:
            if writing:
                abort(403)
            return dict(allowed=False, reason='须由项目负责人确认归档')
        view = plan(row)
        if not writing:
            if not view['allowed'] and not view['file']:
                return dict(allowed=False, reason=view['reason'])
            source(row, probe=True)
            if load(jid) != row:
                abort(409, CHANGED)
            return view

        check(view)
        data = source(row, probe=False)
        # A slow download can outlive the issuing login. Check it again before
        # taking the project lock. The final database check also uses wall time.
        cloud_oidc.require_current(one)
        try:
            # Local upload, supersession, citations and archive use the same lock.
            # A duplicate confirmation after waiting must return the committed file.
            g.c.execute("SET LOCAL lock_timeout='3s'")
            one("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", ('claims' + str(g.p),))
            current = load(jid)
            if any(current[k] != row[k] for k in (
                    'id', 'fid', 'path', 'rev', 'sha', 'bytes', 'etag', 'scope', 'subject', 'epoch')):
                abort(409, CHANGED)
            view = plan(current)
            check(view)
            file = view['file']
            if not file and view['mode'] == 'reuse':
                file = view['prior']
            if file:
                _, stream = content(file)
                stream.close()
            else:
                result = register(PurePosixPath(row['path']).name, data, view['prior'], cloud=True)
                file = result['file']
                if result['edition'] != view['edition']:
                    abort(409, CHANGED)

            # Recheck after byte handling. If stale, roll back the bytes,
            # version, location and audit entry together.
            source(row, probe=True)
            recorded = one("SELECT hub.archive_record(%s,%s,%s,%s,%s) ok",
                           (jid, row['epoch'], file, view['mode'], view['prior']))
            if not recorded['ok']:
                abort(409, CHANGED)
            if not view['file']:
                audit('云盘确认归档', str(file))
        except LockNotAvailable:
            abort(409, '资料正在同步或办理，请稍后刷新再试')
        return dict(file=file, mode=view['mode'], edition=view['edition'], superseded=False,
                    reused=bool(view['file']) or view['mode'] == 'reuse')
