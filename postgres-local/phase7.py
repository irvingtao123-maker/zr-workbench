"""Local independent projects. Reconcile source declarations separately from PDF evidence."""
import collections, re, uuid, hashlib, datetime, io
from decimal import Decimal as D
import openpyxl
from psycopg import sql
from psycopg.rows import dict_row
from claims import statement, ledger_sheet, product_key, cents, calc, docx_xml, sheet_basis
from trace_scope import cover_scope, scope_quote
import case_store

def family(label):
    return re.split(r'(?<=号)|(?=[a-zA-Z])',product_key(label).removeprefix('（受让）'),1)[0]

def scan(text):
    text=re.sub(r'\s+','',text).split('本机原件提取的候选读数')[0]
    name=re.search(r'中融[-－—–]?([\u4e00-\u9fff]{2,10}\d+号|[\u4e00-\u9fff]{2,10})集合资金信托计划',text[:500])
    if '份额确认书' in text[:120] and name:
        date=re.search(r'取得日(\d{4})年(\d{1,2})月(\d{1,2})日',text)
        money=re.search(r'资金金额小写[（(]币种[:：]人民币[)）]([\d,]+\.\d{2})',text)
        qty=re.search(r'本次认/申购的?份额份数([\d,]+\.\d{2})',text)
        if date and money and qty:
            return ('份额',family(name[1]),datetime.date(*map(int,date.groups())),D(money[1].replace(',','')),D(qty[1].replace(',','')))
    if '回单' in text[:100] and '去账' in text[:120]:
        date=re.search(r'交易时间(\d{4}-\d\d-\d\d)',text)
        amounts=set(re.findall(r'(?<![\d,.])((?:\d{1,3}(?:,\d{3})+|\d{5,})\.\d{2})(?!\d)',text))
        if date and len(amounts)==1:
            return ('付款',text[:500],datetime.date.fromisoformat(date[1]),D(amounts.pop().replace(',','')),None)

def refresh_title(c,pid,key,previous,title):
    """Only a pending, never edited, auto-generated reconciliation task."""
    ident=uuid.uuid5(pid,'task:p7:'+key)
    c.execute("""update zr.task t set title=%s where t.project_id=%s and t.id=%s
        and t.step='filing-reconcile' and t.status='待办理' and t.title=%s
        and exists(select from zr.object o where (o.project_id,o.id)=(t.project_id,t.id)
            and o.rev=1 and o.kind='task' and o.source_key=%s and o.archived_at is null)""",
        (title,pid,ident,previous,'p7:'+key))
    return c.rowcount==1

def run(conn,visible=None):
    local=bool(re.fullmatch("zr_project_[a-f0-9]{12}",conn.info.dbname))
    if local and visible is None:raise ValueError("缺少当前版本清单")
    if not local and not re.fullmatch('zr_desk_test_[a-f0-9]{12}',conn.info.dbname):
        raise ValueError('仅限独立验收库')
    with conn.transaction(),conn.cursor(row_factory=dict_row) as c:
        c.execute("select pg_advisory_xact_lock(hashtext('phase7'))")
        projects=c.execute('select * from zr.project').fetchall()
        project,=projects
        pid=project['id']
        if project['status']!=('本地独立项目' if local else '演练'):raise ValueError('仅限演练')
        c.execute("select pg_advisory_xact_lock(hashtextextended(%s,0))",('claims'+str(pid),))
        def add(table,key,**fields):
            key='p7:'+str(key)
            ident=uuid.uuid5(pid,table+':'+key)
            old=c.execute('select id from zr.object where project_id=%s and kind=%s and source_key=%s',(pid,table,key)).fetchone()
            if old:return old['id']
            c.execute('insert into zr.object(id,project_id,kind,source_key) values(%s,%s,%s,%s)',(ident,pid,table,key))
            vals=dict(id=ident,project_id=pid,**fields)
            c.execute(sql.SQL('insert into zr.{} ({}) values ({})').format(sql.Identifier(table),
                sql.SQL(',').join(map(sql.Identifier,vals)),sql.SQL(',').join(sql.Placeholder() for _ in vals)),tuple(vals.values()))
            return ident

        def cite(dst,f,loc,purpose):
            key=f"{dst}:{f['id']}:{loc}:{purpose}"
            a=add('anchor',key,file=f['id'],kind='原件位置',locator=loc,digest=f['sha256'])
            b=add('citation',key,anchor_id=a,purpose=purpose,status='待核读')
            add('relation',key,src=b,dst=dst,kind='引证',target_rev=1,status='登记')

        def task(key,title,f,loc):
            t=add('task',key,step='filing-reconcile',title=title,owner=project['lead'],status='待办理')
            cite(t,f,loc,'待核来源')
        # Don't deserialize an entire case under the claims lock when originals
        # already own the ledger. Their workers track extraction independently.
        if c.execute("select 1 from desk.origin_claim_draft where project_id=%s limit 1",(pid,)).fetchone():
            return {'originals':True}
        files=c.execute("""select v.id,v.sha256,v.size_bytes,l.filename,e.fragments
          from zr.version v join zr.location l on l.file=v.id
          left join lateral(select fragments from desk.extraction where file=v.id order by created desc limit 1)e on true
          where v.project_id=%s and not exists(select from zr.version n where n.prior=v.id) order by v.sha256""",(pid,)).fetchall()
        if visible is not None:
            files=[f for f in files if f['id'] in visible and f['filename'].lower().endswith(('.pdf','.docx','.xlsx'))]
        if any(f['fragments'] is None for f in files):return {'waiting':True}
        facts=[];covers=[];docs=[];books=[]
        for f in files:
            if any(tag in f['filename'] for tag in ('样表','模板')):continue
            ext=f['filename'].lower().split('.')[-1]
            if ext=='pdf':
                text=''.join(part[1] for part in f['fragments'])
                try:fact=scan(text)
                except (ArithmeticError,ValueError):fact=None
                if fact:facts.append((f,fact))
                if '集合资金信托计划' in text[:600]:
                    covers.append((f,re.sub(r'\s+','',text[:600])))
            elif ext in ('docx','xlsx'):
                try:
                    with case_store.fetch(conn.info.dbname,f['sha256'],f['size_bytes']) as h:
                        if ext=='docx':
                            xml=docx_xml(h)
                            if '申报债权总额' in ''.join(xml.itertext()):docs.append((f,statement(xml,f['id'])))
                        else:
                            book=openpyxl.load_workbook(io.BytesIO(h.read()),data_only=True)
                            if any('认购金额/元' in [c.value for c in s[1]] for s in book):
                                books.append((f,ledger_sheet(book)))
                except (ValueError, KeyError, IndexError, ArithmeticError, AttributeError, TypeError):
                    task(f['id'],'文档表头或内容无法匹配，请核对来源',f,'表头及明细')
        stats=collections.Counter(x[0] for _,x in facts)
        if len(docs)!=1 or not books:
            if len(docs)>1:
                for f,_ in docs:task(f['id'],'存在多份申报说明书，核对适用版本',f,'正文')
            return dict(stats,statements=len(docs),books=len(books))
        src,(doc,words)=docs[0]
        previous=c.execute('select file from zr.sheet').fetchall()
        if not words:return {'incomplete':True}
        books=list({f['id']:(f,s) for f,s in books}.values())
        if previous and previous!=[{'file':src['id']}]:
            task(src['id'],'申报说明书发生变更，核对后再采用',src,'正文')
            return {'revision':True}
        claim=add('claim',src['id'],owner=project['client'],against=project['debtor'],basis='卷内申报说明书待核',currency='CNY')
        sheet=add('sheet',src['id'],claim_id=claim,file=src['id'],declared=doc['amount'])
        def issue(dst,title,actual,expected,delta=None):
            ident=add('exception',str(dst)+title,kind=title,observed=str(actual),expected=str(expected),
                delta=delta,impact='请核对来源，未改写申报原值',owner=project['lead'],status='待核')
            add('relation',str(ident),src=ident,dst=dst,kind='差异',target_rev=1,status='登记')
        total=sum(D(w['amount']) for w in words.values())
        if total!=D(doc['amount']):
            issue(sheet,'正文与明细合计差异',doc['amount'],total,D(doc['amount'])-total)
        scopes={}
        for i,w in words.items():
            label=w['name'];name=label.removeprefix('（受让）')
            plan=family(name);principal=D(w['principal'])
            product=add('product',plan,name=plan,trustee=project['debtor'])
            series=add('tranche',name,plan=product,raw_label=name,currency='CNY')
            key=f'{sheet}:{i}'
            loc=f"金额表第{w['sourceRows']['amount']}行、构成表第{w['sourceRows']['components']}行"
            line=add('line',key,sheet_id=sheet,seq=i,label=label,series=series,row1=w['sourceRows']['amount'],
                row2=w['sourceRows']['components'],amount=w['amount'],principal=principal,interest=w['interest'],
                fee_raw=w['feeRaw'],fee=None if re.fullmatch('[-—－]+',w['feeRaw']) else w['costs'],
                origin='受让' if '受让' in label else '待核取得方式')
            cite(line,src,loc,'说明书')
            issues=[];recalcs=[]
            for f,s in books:
                options=[(j,r) for j,r in enumerate(s.values,1) if r[0]==i or (r[0] is None and r[1] and product_key(str(r[1]))==product_key(label) and r[2]==principal and j==w['sourceRows']['amount'])]
                if len(options)!=1:
                    issues.append('底稿行不唯一');continue
                j,r=options[0]
                seq,title,amount,_,rate,start,end,cut,days,raw=r[:10]
                if product_key(title)!=product_key(label) or amount!=principal:
                    issues.append('底稿产品或本金差异');continue
                if not all(isinstance(v,datetime.datetime) for v in (start,end,cut)) or cut<start or not all(isinstance(v,(int,float,D)) for v in (rate,raw)):
                    issues.append('底稿参数缺失或格式异常');continue
                try:base=sheet_basis(s,j)
                except ValueError:
                    issues.append('计息年基数待核');continue
                rate=D(str(rate));value=calc(principal,rate,start,cut,base)
                if (cut-start).days!=days:issues.append('计息天数异常');continue
                recalcs.append((value,base,rate,start,cut,end))
                add('calculation',key+str(f['id']),claim_line=line,file=f['id'],cell=f'{s.title}!A{j}:J{j}',
                    start=start.date(),maturity=end.date(),cutoff=cut.date(),days=days,rate=rate,base=base,
                    formula=f'参考本金×年率×天数/{base}',rounding='逐笔四舍五入至分',raw=D(str(raw)),rounded=value,
                    source_seq=seq,match_state='参考' if seq else '候选待核')
                if not seq:
                    issues.append('底稿缺序号')
                    issue(line,f'第{i}笔底稿缺序号','空白',i)
                start_doc=datetime.datetime.strptime(w['period'].split('-')[0],'%Y.%m.%d').date()
                if start.date()!=start_doc:
                    issue(line,f'第{i}笔起息日差异',start_doc,start.date())
                    issues.append('起息日差异')
                if value!=cents(raw) or value!=D(w['interest']):issues.append('利息差异')
                cite(line,f,f'{s.title}!A{j}:J{j}','计息来源')
            if len(recalcs)!=len(books) or len(set(recalcs))!=1:issues.append('重算待核')
            if D(w['difference']):
                issues.append('分项合计差异')
                issue(line,f'第{i}笔分项合计差异',w['amount'],w['componentTotal'],D(w['difference']))
            matches=[(f,x) for f,x in facts if x[0]=='份额' and x[1]==plan and x[3]==principal]
            acquired=datetime.datetime.strptime(w['period'].split('-')[0],'%Y.%m.%d').date()
            same_day=[pair for pair in matches if pair[1][2]==acquired]
            if len(same_day)==1 and '受让' not in label:
                matches=same_day
                stats['日期也相符']+=1
                cite(line,matches[0][0],f'取得日{acquired}','起息日同日份额，身份待核')
            if matches:
                stats['份额候选行']+=1
                for f,x in matches:cite(line,f,f'取得日{x[2]} · 本次{x[4]}份','候选份额，持有人待核')
            if len(matches)!=1:issues.append('份额缺失或多解')
            elif not same_day:issues.append('取得日与起息日待核')
            else:
                payments=[(f,x) for f,x in facts if x[0]=='付款' and x[2]==matches[0][1][2] and x[3]==principal]
                for f,x in payments:
                    cite(line,f,'交易时间及金额','同日同额去账待核')
                    if plan not in product_key(x[1]):issues.append('付款用途待核')
                if len(payments)!=1:issues.append('付款缺失或多解')
                else:stats['同日同额行']+=1
            candidates=[(f,cover_scope(cover,name,plan)) for f,cover in covers if cover_scope(cover,name,plan)]
            exact=[f for f,kind in candidates if kind==('合同条款','期类可核')]
            if len(exact)==1:
                cite(line,exact[0],'第1页','候选合同，签署及身份待核')
            else:issues.append('合同缺失或多解')
            if series not in scopes:
                scopes[series]=None
                import pypdfium2
                from trace_scope import page_text
                quotes={}
                for f,kind in candidates:
                    with case_store.fetch(conn.info.dbname,f['sha256'],f['size_bytes']) as h,pypdfium2.PdfDocument(h) as pdf:
                        for page in range(1,len(pdf)+1):
                            q=scope_quote(page_text(pdf,page))
                            if q:
                                quotes.setdefault(q,(f,page))
                                break
                if len(quotes)==1:
                    file,page=next(iter(quotes.values()))
                    cite(series,file,f'第{page}页','投资范围')
                    stats['范围']+=1
            if len(matches)==1 and any(x['principal']==w['principal'] and family(x['name'])==plan and x['period']==w['period'] and x!=w for x in words.values()):
                issues.append('同产品同本金多笔')
            if not issues:issues.append('核对持有人与凭证')
            title=f'第{i}笔 · '+ '、'.join(dict.fromkeys(issues))
            task(key,title,src,loc)
            prev=c.execute('select title,status from zr.task where id=%s',(uuid.uuid5(pid,'task:p7:'+key),)).fetchone()
            if prev['title']!=title:
                if prev['status']=='待办理':
                    refresh_title(c,pid,key,prev['title'],title)
                else:
                    task(key+hashlib.sha256(title.encode()).hexdigest(),title,src,loc)
        return dict(stats,rows=len(words))
