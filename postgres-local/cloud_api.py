"""User-facing, revocable cloud results. All reads use the current file/ACL from the database."""
import os,re,io,subprocess
from pathlib import Path
from flask import g,request,abort,send_file
from collections import defaultdict
import cloud_source,page_locator
from semantic import MODEL
from uuid import UUID

def progress(rows):
    # Recompute only reviewed jobs. A decision replaces the rule for that amount,
    # not other amounts in the same document that may independently match the same claim.
    return rows("""WITH latest AS (
        SELECT DISTINCT ON (job,idx) job,idx,decision,seq FROM hub.feedback
        ORDER BY job,idx,revision DESC
       ), stats AS (
        SELECT job,count(*) assessed,
          count(*) FILTER (WHERE decision IN ('建议关联','建议排除')) pending,
          count(*) FILTER (WHERE decision IN ('待补证','复核退回')) returned
        FROM latest GROUP BY job
       )
       SELECT j.id,j.fid,j.rev,j.path,j.state,j.stage,j.detail,j.summary,j.attempts,j.sha,
         hub.can_process(j.id) as editable,to_char(j.touched,'YYYY-MM-DD HH24:MI') AS time,
         coalesce(s.assessed,0) assessed,coalesce(s.pending,0) pending,coalesce(s.returned,0) returned,
         CASE WHEN s.job IS NULL THEN coalesce(j.summary->'possible','[]'::jsonb)
         ELSE to_jsonb(ARRAY(
           SELECT DISTINCT l.seq::int
           FROM jsonb_array_elements(j.extraction->'amounts') WITH ORDINALITY a(x,n)
           LEFT JOIN latest m ON m.job=j.id AND m.idx=a.n-1
           CROSS JOIN LATERAL jsonb_array_elements_text(
             CASE WHEN m.decision IS NULL THEN a.x->'match'->'lines'
                  WHEN m.decision IN ('建议关联','复核通过') AND m.seq IS NOT NULL THEN jsonb_build_array(m.seq)
                  ELSE '[]'::jsonb END) l(seq)
           ORDER BY 1
         )) END effective
       FROM hub.job j LEFT JOIN stats s ON s.job=j.id ORDER BY j.touched DESC,j.id""")

def install(app,one,rows,guard,field,audit):
    def load(jid):
        guard('admin','operator','lawyer')
        r=one("select j.*,s.scope,s.subject,hub.can_process(j.id) as editable from hub.job j cross join lateral hub.source(j.id) s where j.id=%s",(jid,))
        if not r:abort(404,'该文件的版本或访问权限已变化，请刷新云盘同步')
        return r
    def fresh(r,probe=True,write=False):
        try:data=cloud_source.read(r,subject=r['subject'],probe=probe,write=write)
        except (cloud_source.Unavailable,subprocess.TimeoutExpired,OSError):
            abort(409,'原件已变化或云盘暂时不可用，请同步后重试')
        if not one('select 1 from hub.job where id=%s',(r['id'],)):abort(404)
        return data
    def amount(r,i):
        if not r['extraction'] or not 0<=i<len(r['extraction']['amounts']):abort(404)
        a=r['extraction']['amounts'][i]
        loc,text,mode=r['extraction']['parts'][a['pos']]
        if text[a['offset']:][:len(a['raw'])]!=a['raw'] or loc!=a['where']:abort(409)
        return a,loc,text,mode
    @app.get('/api/cloud/input')
    def oc_progress_view():
        guard('admin','operator','lawyer')
        return dict(items=progress(rows))
    @app.get('/api/cloud/pending')
    def cloud_reviews():
        guard('admin','operator','lawyer')
        # Job + feedback policies both depend on current file access. Do not expose the extracted text.
        items=rows("""with latest as (
          select distinct on (job,idx) job,idx,decision,seq,revision,actor from hub.feedback
          order by job,idx,revision desc)
          select j.id,j.path,j.rev,x.idx,x.decision,x.seq,x.revision,
                 hub.can_process(j.id) editable,x.actor=%s mine
          from latest x join hub.job j on j.id=x.job
          where j.project_id=%s and x.decision in ('建议关联','建议排除','待补证','复核退回')
          order by j.path,j.id,x.idx""",(g.name,g.p))
        for item in items:
            item['can_act']=item['editable'] and bool((g.get('team_work') and item['decision'] in ('复核退回','待补证')) or (
                not item['mine'] and item['decision'] in ('建议关联','建议排除','待补证')
                if g.user['level']=='lawyer' or g.get('team_work') else item['decision'] in ('待补证','复核退回')))
        return dict(items=items)
    @app.get('/api/cloud/claim/<int:seq>')
    def oc_candidates(seq):
        guard('admin','operator','lawyer')
        if not 0<seq<1000000 or not one('select 1 from zr.line where project_id=%s and seq=%s',(g.p,seq)):abort(404)
        # RLS-filter candidates at request time. A human decision supersedes the rule suggestion.
        # Never include these provisional links in a claim revision, adopted evidence or totals.
        hits=rows("""select j.id,j.path,j.rev,a.n-1 as idx,m.decision,
                    case when m.decision is null then '系统提示' when m.decision='复核通过' then '已复核' else '经办建议' end as kind
              from hub.job j cross join lateral jsonb_array_elements(j.extraction->'amounts') with ordinality as a(x,n)
              left join lateral (select r.seq,r.decision from hub.feedback r
                   where r.job=j.id and r.idx=a.n-1 order by revision desc limit 1) m on true
              where (m.decision is null and a.x->'match'->'lines' @> jsonb_build_array(%s::int))
                 or (m.decision in ('建议关联','复核通过') and m.seq=%s)
              order by (m.decision is not null) desc,j.path,j.id,a.n limit 41""",(seq,seq))
        return dict(items=hits[:40],truncated=len(hits)>40)
    @app.get('/api/cloud/input/<uuid:jid>')
    def oc_inspected(jid):
        r=load(jid)
        doc=r['extraction'] or dict(parts=[],amounts=[])
        try:offset=int(request.args.get('offset',0))
        except ValueError:abort(400)
        if not 0<=offset<=len(doc['amounts']):abort(400)
        reviews=defaultdict(list)
        prior=defaultdict(list)
        for item in rows("""select idx,revision,actor,decision,seq,reason,to_char(at_time,'YYYY-MM-DD HH24:MI') as time
            from hub.prior_opinions(%s,%s) order by at_time desc,revision desc""",(jid,offset)):
            prior[item['idx']].append(item)
        for item in rows("""select idx,revision,actor,decision,seq,reason,to_char(created,'YYYY-MM-DD HH24:MI') as time
            from hub.feedback where job=%s and idx between %s and %s order by revision desc""",(jid,offset,offset+39)):
            reviews[item['idx']].append(item)
        result=[]
        for idx in range(offset,min(offset+40,len(doc['amounts']))):
            a,loc,text,mode=amount(r,idx)
            result.append(dict(idx=idx,**a,reviews=reviews[idx],previous=prior[idx],
                 before=text[max(0,a['offset']-58):a['offset']],after=text[a['offset']+len(a['raw']):][:64],
                 page=bool(re.match(r'第\d+页|图片\d+',loc))))
        return dict(id=jid,editable=r['editable'],path=r['path'],sha=r['sha'],rev=r['rev'],state=r['state'],stage=r['stage'],detail=r['detail'],
                    geometry={n:[p.get('width'),p.get('height')] for n,p in doc.get('pages',{}).items() if p.get('diagnostics')},
                    summary=r['summary'],sample=[dict(loc=p[0],text=p[1][:220]) for p in doc['parts'][:6]],
                    offset=offset,items=result,lines=rows('select seq,label from zr.line where project_id=%s order by seq',(g.p,)))
    @app.get('/api/cloud/input/<uuid:jid>/links/<int:idx>')
    def oc_links(jid,idx):
        r=load(jid)
        a,*_=amount(r,idx)
        d=a['match']
        # Fetch peers only for the requesting user's current view. Never store another file's
        # title/ID inside an extraction: revoking one file must also revoke the back-link.
        if a['amount'] is None or len(d['plans'])!=1 or d['status'] in ('背景或条款','副本目录冲突'):return dict(local=[],cloud=[])
        local=rows("""select distinct 'C'||l.fingerprint as key,doc.title
          from desk.cross_link l join desk.current_amount a on a.id=l.source
          join zr.version v on v.id=a.file join zr.document doc on doc.id=v.doc
          where l.version='terms-2' and a.amount=%s and v.sha256<>%s and l.project_id=%s and l.data->'plans'=jsonb_build_array(%s::text)
          and l.data->>'status' not in ('背景或条款','副本目录冲突') and not exists(select from zr.version n where n.prior=v.id)
          order by 1 limit 21""",(a['amount'],r['sha'],g.p,d['plans'][0]))
        cloud=rows("""select j.id,j.path,min(a.n)-1 as idx from hub.job j
          cross join lateral jsonb_array_elements(j.extraction->'amounts') with ordinality as a(x,n)
          where j.sha<>%s and a.x->>'amount'=%s and a.x->'match'->'plans'=jsonb_build_array(%s::text)
          and a.x->'match'->>'status' not in ('背景或条款','副本目录冲突') group by j.id,j.path order by 2 limit 21""",(r['sha'],a['amount'],d['plans'][0]))
        return dict(local=local[:20],cloud=cloud[:20],truncated=len(local)>20 or len(cloud)>20)
    @app.get('/api/cloud/input/<uuid:jid>/source')
    def oc_source(jid):
        r=load(jid)
        data=fresh(r,False)
        audit('下载云盘现版',str(jid))
        return send_file(io.BytesIO(data),as_attachment=True,mimetype='application/octet-stream',download_name=Path(r['path']).name,conditional=False)
    @app.get('/api/cloud/input/<uuid:jid>/scan/<int:n>')
    def oc_scan(jid,n):
        r=load(jid)
        p=(r.get('extraction') or {}).get('pages',{}).get(str(n))
        if not p or not p.get('diagnostics') or p.get('page')!=n:abort(404)
        data=fresh(r,False)
        with page_locator.PDF_LOCK:im=page_locator.render(data,Path(r['path']).suffix.lower(),n)
        if im.size!=(p['width'],p['height']):abort(409)
        out=io.BytesIO();im.save(out,'PNG');out.seek(0)
        if not one('select 1 from hub.job where id=%s',(jid,)):abort(404)
        audit('核对云盘扫描数字',str(jid)+'/'+str(n))
        res=send_file(out,mimetype='image/png')
        res.headers['X-Hits']='0'
        return res
    @app.get('/api/cloud/input/<uuid:jid>/image/<int:idx>')
    def oc_preview(jid,idx):
        r=load(jid)
        a,loc,text,mode=amount(r,idx)
        m=re.match(r'第(\d+)页|图片(\d+)',loc)
        if not m:abort(422,'请查看表格单元格或原文段落')
        n=int(m[1] or m[2])
        data=fresh(r,False)
        line=re.search(r'行(\d+)',loc)
        boxes=r['extraction']['pages'].get(str(n),{}).get('boxes',[])
        if mode=='OCR' and line and len(boxes)>=int(line[1]):
            exact=boxes[int(line[1])-1]
            if exact['text'].strip()==text:boxes=[exact]
        out,count=page_locator.preview(data,Path(r['path']).suffix.lower(),n,a['raw'],text,a['offset'],boxes,
                                      int(line[1]) if mode=='正文' and line else None,exact=page_locator.region(loc) if mode=='OCR' else None)
        if not one('select 1 from hub.job where id=%s',(jid,)):abort(404)
        audit('云盘原件定位',str(jid)+'/'+str(idx))
        res=send_file(out,mimetype='image/png')
        res.headers['X-Hits']=str(count)
        return res
    @app.post('/api/cloud/input/<uuid:jid>/retry')
    def oc_retry(jid):
        guard('admin','operator')
        r=load(jid)
        if not r['editable']:abort(403,'云盘成员未获编辑权限')
        fresh(r,write=True)
        if not one('select hub.retry(%s) as ok',(jid,))['ok']:abort(409)
        audit('重试云盘处理',str(jid))
        return dict(ok=True)
    @app.post('/api/cloud/input/<uuid:jid>/feedback/<int:idx>')
    def oc_feedback(jid,idx):
        r=load(jid)
        a,*_=amount(r,idx)
        if not r['editable']:abort(403,'云盘成员未获编辑权限')
        decision=field('decision')
        reason=field('reason',500)
        seq=field('seq',6,True)
        revision=g.body.get('revision')
        if type(revision) is not int or revision<0:abort(400)
        if seq:
            if not re.fullmatch('[1-9][0-9]*',seq) or not one("select 1 from zr.line where seq=%s and project_id=%s",(int(seq),g.p)):abort(400)
            seq=int(seq)
        else:seq=None
        review=decision in ('复核通过','复核退回')
        if review:guard('lawyer')
        else:
            guard('operator','admin')
            if decision not in ('建议关联','待补证','建议排除'):abort(400)
            if decision=='建议关联' and not seq:abort(400,'请选择对应申报行')
            if decision!='建议关联' and seq:abort(400,'只在建议关联时填写申报行')
        fresh(r,write=True)
        one("select pg_advisory_xact_lock(hashtextextended(%s,0))",('cloud-feedback'+str(jid)+'/'+str(idx),))
        old=one("""select revision,actor,seq,decision from hub.feedback
          where job=%s and idx=%s order by revision desc limit 1""",(jid,idx))
        if revision!=(old['revision'] if old else 0):abort(409)
        if review:
            if not old or old['decision'] not in ('建议关联','待补证','建议排除') or old['seq']!=seq:abort(409)
            if old['actor']==g.name:abort(409,'请由另一位项目成员独立复核')
            if old['decision']=='待补证' and decision=='复核通过':abort(409,'请经办人补齐材料并重新提出建议后再复核')
        elif old and old['decision'] not in ('复核退回','待补证'):abort(409,'已有处理建议，请等待复核')
        if not one('select 1 from hub.job where id=%s',(jid,)):abort(409)
        g.c.execute("""insert into hub.feedback(project_id,job,idx,revision,actor,decision,seq,reason)
         values(%s,%s,%s,%s,%s,%s,%s,%s)""",(g.p,jid,idx,revision+1,g.name,decision,seq,reason))
        audit('云盘候选'+decision,str(jid)+'/'+str(idx))
        return dict(ok=True)
