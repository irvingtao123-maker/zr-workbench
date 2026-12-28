"""Local encrypted repository retention. Call only under the repository writer lock."""
from datetime import datetime, timedelta, timezone
import io
import json
import os
import re
import time

from disaster_db import require

ZONE = timezone(timedelta(hours=8))
GRACE = 7 * 86400
BATCH = re.compile(r'[0-9]{10}-[0-9a-f]{12}')


def keep(records, now):
    """Use authenticated creation time, including ties within a second."""
    ordered = sorted(records, key=lambda x:(x['created'], x['id']), reverse=True)
    chosen = {r['id'] for r in ordered[:3]}
    chosen.update([r['id'] for r in ordered if r.get('platform')][:2])
    today = datetime.fromtimestamp(now,ZONE).date()
    seen = set()
    for row in ordered:
        require(row['created'] <= now, 'clock_reversed')
        date = datetime.fromtimestamp(row['created'],ZONE).date()
        days = (today-date).days
        months = (today.year-date.year)*12 + today.month-date.month
        for period, offset, limit in [('day',days,7),('week',(days+date.weekday()-today.weekday())//7,4),('month',months,3)]:
            if offset < limit and (period,offset) not in seen:
                seen.add((period,offset))
                chosen.add(row['id'])
    return chosen


def receipt(repo, name, digest):
    """Only after a successful local drill. No extracted identities on disk."""
    from disaster import publish, encrypt
    target = repo.root / 'last-full-drill.enc'
    payload = json.dumps(dict(id=name,digest=digest,time=int(time.time()))).encode()
    stage = repo.root / ('checked-'+os.urandom(8).hex())
    with publish(stage) as out:
        encrypt(repo.key,'last-full-drill',io.BytesIO(payload),out)
    os.replace(stage,target)
    sync(repo.root)


def verified(repo):
    from disaster import decrypt
    path = repo.root/'last-full-drill.enc'
    if not path.exists():
        return None
    buf = io.BytesIO()
    decrypt(repo.key,'last-full-drill',path,buf)
    return json.loads(buf.getvalue())


def sync(path):
    fd = os.open(path,os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def references(repo, data):
    from disaster import databases
    items = [*data['programs'], *data.get('registry',[])]
    for part in databases(data).values():
        items.extend([part['database'],*part['originals']])
    if data.get('platform'):
        items.extend(data['platform']['objects'].values())
    return items


def inspect(repo, now):
    """Authenticate every manifest and validate every referenced ciphertext once."""
    from disaster import directory, ID, decrypt
    active, archived, seen = {}, {}, {}
    paths=[repo.index]
    retired=repo.root/'retired'
    if retired.exists() or retired.is_symlink():
        directory(retired)
        for folder in retired.iterdir():
            directory(folder)
            require(BATCH.fullmatch(folder.name) and int(folder.name[:10])<=now,'unexpected_batch')
            paths.append(folder)
    for folder in paths:
        for path in folder.iterdir():
            require(path.suffix=='.enc' and ID.fullmatch(path.stem),'unexpected_manifest')
            require(path.stem not in active and path.stem not in archived,'duplicate_manifest')
            data, digest=repo.read(path.stem,folder=folder)
            require(data['created']<=now,'clock_reversed')
            repo.check(data,deep=False)
            for item in references(repo,data):
                obj=repo.object(item)
                if obj.name not in seen:
                    require(decrypt(repo.key,obj.name,obj)==item['sha'],'object_mismatch')
                    seen[obj.name]=item['size']
            record = dict(id=path.stem,created=data['created'],platform=bool(data.get('platform')),
                          digest=digest,objects={repo.object(x).name for x in references(repo,data)},path=path)
            (active if folder==repo.index else archived)[path.stem]=record
    require(active,'no_backup')
    return active,archived


def rotate(repo, apply=False, now=None):
    """Move manifests first. Only objects positively referenced by expired batches can be removed."""
    from disaster import directory, regular
    now = time.time() if now is None else now
    active, archived = inspect(repo,now)
    latest=max(active.values(),key=lambda r:r['created'])
    protected=keep(active.values(),now)
    proof=verified(repo)
    if proof:
        checked=active.get(proof['id'])
        require(checked and checked['platform'] and checked['digest']==proof['digest'],'unverified_drill')
        protected.add(proof['id'])
    moving=set(active)-protected
    expired={n for n,r in archived.items() if now-int(r['path'].parent.name[:10])>=GRACE}
    used=set()
    candidates=set()
    for r in [*active.values(),*archived.values()]:
        (candidates if r['id'] in expired else used).update(r['objects'])
    garbage=candidates-used
    stats=dict(active=len(active),retire=len(moving),kept=len(protected),isolated=len(archived)+len(moving)-len(expired),
               expire=len(expired),objects=len(garbage),bytes=sum(regular(repo.objects/o) for o in garbage))
    if not apply:
        return stats
    require(getattr(repo,'writing',False),'readonly_repository')
    require(proof and now-latest['created']<=14*3600 and repo.latest(14)['state']=='ok','verify_before_rotation')
    if moving:
        root=repo.root/'retired'
        root.mkdir(mode=0o700,exist_ok=True)
        directory(root)
        batch=root/(str(int(now))+'-'+os.urandom(6).hex())
        batch.mkdir(mode=0o700)
        sync(repo.root)
        sync(root)
        for name in sorted(moving):
            src=active[name]['path']
            os.rename(src,batch/src.name)
        sync(batch)
        sync(repo.index)
    # Recheck the survivor set before unlinking. A crash may leak space, never remove live objects.
    require(set(repo.ids())==protected,'manifest_set_changed')
    if expired:
        batches=set()
        for name in expired:
            path=archived[name]['path']
            path.unlink()
            batches.add(path.parent)
        for batch in batches:
            sync(batch)
            batch.rmdir()
        sync(repo.root/'retired')
        for obj in garbage:
            (repo.objects/obj).unlink()
        sync(repo.objects)
    return stats


def recover_manifest(repo, name, expected):
    from disaster import ID, directory
    require(repo.writing and ID.fullmatch(name) and re.fullmatch('[0-9a-f]{64}',expected),'bad_id')
    retired=repo.root/'retired'
    directory(retired)
    matches=[]
    for batch in retired.iterdir():
        directory(batch)
        require(BATCH.fullmatch(batch.name),'unexpected_batch')
        path=batch/(name+'.enc')
        if path.exists():
            matches.append(path)
    require(len(matches)==1 and name not in repo.ids(),'unknown_retired_snapshot')
    path=matches[0]
    data,_=repo.read(name,expected,folder=path.parent)
    repo.check(data)
    os.rename(path,repo.index/path.name)
    sync(repo.index)
    sync(path.parent)
    return dict(state='reactivated',id=name)
