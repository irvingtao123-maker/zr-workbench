"""Original investment-scope evidence. No payment or allocation is inferred from a clause."""
from collections import Counter,defaultdict
import io,re

import pypdfium2 as pdf
from PIL import ImageDraw
from flask import abort
from werkzeug.exceptions import HTTPException

from trace_data import PDF_LOCK


# The original catalogue pinned one PDF page to each tranche. An explicit
# investment-range citation can replace that link after a document rollover.
SOURCES = """
with scope_source as (
    select r.dst, r.target_rev, a.locator, a.digest, c.status, v.id file, v.edition,
           d.title, v.sha256, exists(select from zr.version n where n.prior=v.id) newer
      from zr.relation r join zr.citation c on c.id=r.src
      join zr.anchor a on a.id=c.anchor_id join zr.version v on v.id=a.file
      join zr.document d on d.id=v.doc
     where r.project_id=%s and r.status='登记'
       and ((r.kind='候选摘录' and c.purpose='候选摘录')
         or (r.kind='引证' and c.purpose='投资范围'))
), claims as (
    select series, array_agg(l.seq order by l.seq) seqs
      from zr.line l where l.project_id=%s and l.origin is distinct from '原件复核' group by l.series
)
select t.id, t.raw_label, p.name plan, l.seqs, o.rev, s.*
  from claims l join zr.tranche t on t.id=l.series join zr.product p on p.id=t.plan
  join zr.object o on o.id=t.id left join scope_source s on s.dst=t.id
 order by l.seqs[1], t.id, s.file
"""


def cover_scope(cover, name, plan):
    """Only an exact plan title may support a plan-level category. Reject a conflicting class."""
    match = re.search(r'中融[-－—–]?([^（）()]{1,20}?)集合资金信托计划之(信托合同|信托计划说明书)',cover[:450])
    if not match:
        return None
    family = match[1]
    if plan not in (family, '中融-'+family+'集合资金信托计划'):
        return None
    name = re.sub(r'(?<!\d)0+(?=\d+号)', '', name)
    if not name.startswith(family):
        return None
    suffix = name[len(family):].removesuffix('类')
    extra = cover[match.end():].lstrip('：:')
    level = '计划层面'
    if extra.startswith(('（','(')):
        series = re.match(r'[（(]第?((?:\d+期)?[A-Za-z]\d*)类(?:，[^）)]*)?[）)]',extra)
        if not series or series[1] != suffix:
            return None
        level = '期类可核'
    label = '合同条款' if match[2]=='信托合同' else '产品说明'
    return label,level


def scope_quote(text):
    # Use the catalogue's scope headings on the cited page only. The old
    # 200-character preview cut off the last asset classes in three prospectuses.
    try:
        from support.case_evidence import CLAUSE
    except ModuleNotFoundError as exc:
        if exc.name not in ('support','support.case_evidence'):raise
        from case_evidence import CLAUSE
    for heading in CLAUSE.finditer(text):
        # The heading can occur mid-sentence, e.g. 不得将信托资金投资于….
        # Do not turn a prohibition or conditional permission into an affirmative excerpt.
        prefix = re.split(r'[。？！!?]',text[:heading.start()])[-1]
        if re.search(r'不|禁|未|无权|除|限制|仅|须|需|若|如果|假如|条件|前提|批准|同意|许可|授权后|方可|才可',prefix):
            continue
        end = text.find('。',heading.end(),heading.start()+480)
        if end < heading.end()+15:
            continue
        if re.search(r'债券|股权|债权|信托计划|投资基金|银行存款|受益权|金融工具|融资款|理财产品',
                     text[heading.end():min(end,heading.end()+95)]):
            return text[heading.start():end+1]
    return None


def page_text(doc, page):
    pg = doc[page-1]
    try:
        tp = pg.get_textpage()
        try:
            return re.sub(r'\s+','',tp.get_text_bounded())
        finally:
            tp.close()
    finally:
        pg.close()


def read_clause(row, content, *, pages=None):
    locator = re.fullmatch(r'(?:PDF\s*([1-9]\d{0,4})|第\s*([1-9]\d{0,4})\s*页)',row['locator'],re.I)
    if not locator:
        return None,'请核对投资范围所在的原件页码'
    page = int(locator[1] or locator[2])
    try:
        meta,fp = content(row['file'])
        with fp:
            if (not meta['filename'].lower().endswith('.pdf') or meta['sha256']!=row['sha256']
                    or row['digest'] not in (None,row['sha256'])):
                return None,'请核对文件格式及原件版本'
            # content() must still authorize and verify every file read. Only
            # the extracted strings can be shared inside this one selector.
            key=(row['file'],row['sha256'],row['edition'],page)
            pair=pages.get(key) if pages is not None else None
            if pair is None:
                with PDF_LOCK, pdf.PdfDocument(fp) as doc:
                    cover=page_text(doc,1)
                    kind=cover_scope(cover,row['raw_label'],row['plan'])
                    if not kind:
                        return None,'原件封面的产品或期类尚未核实'
                    excerpt=(cover if page==1 else page_text(doc,page) if page<=len(doc) else '')
            else:
                cover,excerpt=pair
                kind=cover_scope(cover,row['raw_label'],row['plan'])
                if not kind:
                    return None,'原件封面的产品或期类尚未核实'
            quote=scope_quote(excerpt) if excerpt else None
            if pages is not None and pair is None and quote:
                pages[key]=(cover,excerpt)
    except HTTPException as exc:
        if exc.code not in (404,409):
            raise
        return None,'未能核实原件及版次'
    except (OSError,ValueError,RuntimeError,IndexError,pdf.PdfiumError):
        return None,'原件暂无法核读'
    if not quote:
        return None,'引证页未定位到完整投资范围条款'
    return dict(file=str(row['file']),title=row['title'],edition=row['edition'],page=page,
                quote=quote,label=kind[0],scope=kind[1],status=row['status']),''


DRAFTS = """
select d.evidence file,d.contract_number,d.facts->>'product' plan,
       v.edition,v.sha256,b.title,e.fragments
  from desk.origin_claim_draft d
  join zr.version v on v.id=d.evidence and v.project_id=d.project_id
  join zr.document b on b.id=v.doc and b.project_id=d.project_id
  left join desk.current_extraction e on e.file=v.id and e.engine=%s and e.sha=v.sha256
 where d.project_id=%s and d.facts->>'product' is not null
   and (%s::uuid is null or d.evidence=%s)
   and not exists(select from zr.version n where n.prior=v.id)
   and (not exists(select from desk.delivery y where y.file=v.id) or
        exists(select from desk.delivery y where y.file=v.id and not exists(
          select from desk.removal r where (r.path,r.project_id)=(y.path,y.project_id) and r.desired<>'恢复')))
 order by plan,d.contract_number
"""


def proposed_pages(fragments):
    """Use extraction as a locator only. Quotes are re-read from the current PDF."""
    pages=defaultdict(list)
    for fragment in fragments or ():
        if not isinstance(fragment,(list,tuple)) or len(fragment)<2:continue
        marker=re.search(r'第\s*([1-9]\d{0,4})\s*页',str(fragment[0]))
        if marker:pages[int(marker[1])].append(str(fragment[1]))
    return [n for n,parts in sorted(pages.items()) if scope_quote(re.sub(r'\s+','',''.join(parts)))]


def draft_clause(row,content):
    try:
        meta,fp=content(row['file'])
        with fp:
            if not meta['filename'].lower().endswith('.pdf') or meta['sha256']!=row['sha256']:
                return None,'请核对合同原件格式或版本'
            candidates=proposed_pages(row.get('fragments'))
            with PDF_LOCK,pdf.PdfDocument(fp) as doc:
                cover=page_text(doc,1)
                from origin_inputs import product_name,normalize_label,normalize_code
                identified=product_name(cover)
                suffix=row['contract_number'].rsplit('-E-',1)[-1]
                if identified!=normalize_label(row['plan']) or len(suffix)<4 or not re.search(
                    r'(?<![A-Z0-9])'+re.escape(normalize_code(suffix))+r'(?![A-Z0-9])',normalize_code(cover)):
                    return None,'合同封面与产品或合同编号尚未核实'
                # Recheck each candidate, including the actual PDF page of a redacted copy.
                def scan(numbers):
                    hits={}
                    for n in numbers:
                        if not 1<=n<=len(doc):continue
                        q=scope_quote(cover if n==1 else page_text(doc,n))
                        if q:hits.setdefault(q,n)
                        if len(hits)>1:break
                    return hits
                hits=scan(candidates)
                if not hits:
                    checked=set(candidates)
                    hits=scan(n for n in range(1,min(200,len(doc))+1) if n not in checked)
    except HTTPException as exc:
        if exc.code not in (404,409):raise
        return None,'未能核实原件及版次'
    except (OSError,ValueError,RuntimeError,IndexError,pdf.PdfiumError):
        return None,'合同原件暂无法核读'
    if len(hits)!=1:
        return None,'投资范围有多处表述，需核对适用条款' if hits else '合同中暂未定位到完整投资范围条款'
    quote,page=next(iter(hits.items()))
    return dict(file=str(row['file']),title=row['title'],edition=row['edition'],page=page,
                quote=quote,label='合同条款',scope='本笔合同',status='原件摘录 · 待核'),''


def scope_products(rows,content,project,only=None,*,pick=None):
    groups = defaultdict(list)
    for row in rows(SOURCES,(project,project)):
        if only is None or row['id']==only:
            groups[row['id']].append(row)
    result = []
    from center_parse import ENGINE
    drafts=rows(DRAFTS,(ENGINE,project,only,only))
    # Keep the whole authorized selector, but verify PDFs only for the requested
    # scope. The original endpoint and "all" always verify every eligible clause.
    def deferred(key):
        return pick is not None and pick!='all' and key!=pick
    if pick not in (None,'all'):
        keys=[str(r['file']) for r in drafts]+[str(k) for k in groups]
        if keys and pick not in keys:pick=keys[0]
    for row in drafts:
        product=dict(key=str(row['file']),file=str(row['file']),plan=row['plan'],
                  name=row['plan']+' · '+row['contract_number'].rsplit('-E-',1)[-1],
                  seqs=[],clause=None)
        if deferred(product['key']):product['deferred']=True
        else:product['clause'],product['reason']=draft_clause(row,content)
        result.append(product)
    pages={}
    occurrences=Counter(s['file'] for group in groups.values() for s in group if s['file'])
    for key,sources in groups.items():
        row = sources[0]
        product = dict(key=str(key),name=row['raw_label'],plan=row['plan'],seqs=row['seqs'],clause=None)
        if deferred(product['key']):
            product['deferred']=True
            result.append(product)
            continue
        current = [s for s in sources if s['file'] and not s['newer'] and s['target_rev']==s['rev']]
        if not current:
            product['reason'] = '原件或对应期类已变更，请重新引证' if row['file'] else '尚无投资范围引证'
        elif len(current)>1:
            product['reason'] = '存在多条不同的投资范围引证，请核准适用版本'
        else:
            source=current[0]
            if occurrences[source['file']]>1:
                product['clause'],product['reason']=read_clause(source,content,pages=pages)
            else:
                product['clause'],product['reason']=read_clause(source,content)
        result.append(product)
    return result


def highlight_clause(pg,bitmap,image,quote):
    """Draw verified PDF text runs only. If ambiguous, show the uncropped page unmarked."""
    tp=pg.get_textpage()
    try:
        raw=tp.get_text_range()
        if len(raw)!=tp.count_chars():
            return False
        compact=re.sub(r'\s+','',raw)
        if compact.count(quote)!=1:
            return False
        pos=compact.index(quote)
        indices=[i for i,c in enumerate(raw) if not c.isspace()]
        start,end=indices[pos],indices[pos+len(quote)-1]
        count=tp.count_rects(start,end+1-start)
        if not 1<=count<=len(quote):
            return False
        conv=bitmap.get_posconv(pg)
        draw=ImageDraw.Draw(image,'RGBA')
        for i in range(count):
            left,bottom,right,top=tp.get_rect(i)
            (x,y),(u,v)=conv.to_bitmap(left,bottom),conv.to_bitmap(right,top)
            draw.rectangle((min(x,u)-1,min(y,v)-1,max(x,u)+1,max(y,v)+1),
                           fill=(255,207,51,95))
        return True
    finally:
        tp.close()


def scope_image(rows,content,project,key,file,page):
    products=scope_products(rows,content,project,only=key)
    if not products:
        abort(404)
    clause=products[0]['clause']
    if not clause:
        abort(409,'材料或引证已变化，请刷新后重新核对')
    if clause['file']!=str(file) or clause['page']!=page:
        abort(404)
    _,fp=content(file)
    with fp,PDF_LOCK,pdf.PdfDocument(fp) as doc:
        pg=doc[page-1]
        try:
            bitmap=pg.render(scale=1600/max(pg.get_size()))
            try:
                image=bitmap.to_pil().convert('RGB')
                located=highlight_clause(pg,bitmap,image,clause['quote'])
            finally:
                bitmap.close()
        finally:
            pg.close()
    out=io.BytesIO()
    image.save(out,'PNG')
    out.seek(0)
    return out,located
