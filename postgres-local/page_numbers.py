"""Local evidence. Supplemental readings never edit primary OCR or stand in for receipts."""
import re
from pp_diag import amount,clean

_TAG=re.compile(r'第([1-9]\d*)页 · (原页校读|双引擎复读) · ([\u4e00-\u9fff]{1,24}) · 框 (\d+),(\d+),([1-9]\d*),([1-9]\d*)')
def region(loc):
    m=_TAG.fullmatch(loc)
    if m:return dict(zip('xywh',map(int,m.groups()[3:])))

def fragment(page,box,raw,kind='用途待核',manual=False):
    method='原页校读' if manual else '双引擎复读'
    tag=f"第{page}页 · {method} · {kind} · 框 "+','.join(map(str,box))
    if not region(tag):raise ValueError('box')
    # The text contains the exact numeric token, not a reconstruction of the sentence.
    return [tag,raw,'OCR']

def reading(pos,loc,text):
    m=_TAG.fullmatch(loc)
    v=amount(text)
    if v is None:raise ValueError('invalid numeric supplement')
    return (pos,0,text,m[3],'元',v,None,[m[2]+'，原页单位为元','仅作证据候选，须另核用途和申报归属'])

def prepare(parts,scans,issues):
    """Allow only an independently confirmed, clearly denominated, missing number.
    Preserve disagreements as warnings. A valid-looking conflicting primary is held too.
    """
    from center_parse import scan_warnings,extract,ambiguous
    from cloud_table import foreign
    parts=list(parts)
    if not scans:return parts,issues,{}
    warnings=[];held={}
    by_page={}
    for i,(loc,text,mode) in enumerate(parts):
        m=re.fullmatch(r'(?:第(\d+)页|图片(\d+)) · 行\d+ · 框 (\d+),(\d+),(\d+),(\d+)',loc)
        if mode=='OCR' and m:by_page.setdefault(int(m[1] or m[2]),[]).append((i,tuple(map(int,m.groups()[2:]))))
    for n,p in scans.items():
        state=p.get('diagnostic_state')
        if state and state not in ('完成','未运行'):warnings.append(f'需人工核对 · 第{n}页 数字复读{state}，仅覆盖已完成区域')
        # PP may put a currency label or negative sign into a separate text box.
        rows=by_page.get(n,[])
        dangers=[]
        for i,(a,b,c,e) in rows:
            t=clean(parts[i][1])
            if foreign(t) or re.fullmatch(r'[负−-]|[负−-]?(?:USD|EUR|JPY)|[/／](?:股|份)',t):
                dangers.append((a,b,c,e))
        def adjacent(x,y,w,h):
            return any(abs((2*b+e)-(2*y+h))<=max(e,h) and a<=x+w+2*h and x<=a+c+2*h
                       for a,b,c,e in dangers)
        if dangers:
            for i,box in rows:
                if adjacent(*box) and any(a[5] is not None for a in extract([parts[i]],{})):
                    held[i]='需核对相邻负号、单位或币种'
                    warnings.append('需人工核对 · '+parts[i][0]+' 相邻负号、单位或币种存在疑问')
        if not p.get('diagnostics'):continue
        page_parts=[parts[i] for i,_ in by_page.get(n,[])]
        seen={a[5] for a in extract(page_parts,{}) if a[5] is not None}
        for d in p['diagnostics']:
            x,y,w,h=[d[k] for k in 'xywh']
            if not (0<=x<x+w<=p['width'] and 0<=y<y+h<=p['height']):
                warnings.append(f'需人工核对 · 第{n}页 数字区域越界')
                continue
            raw=d['reading'];v=amount(raw)
            close=[i for i,(a,b,c,e) in by_page.get(n,[]) if x<a+c and a<x+w and b<=y+h/2<=b+e]
            risk=adjacent(x,y,w,h) or any(ambiguous.search(parts[i][1]) or re.search(
                r'[%％]|万[股份]|账号|编号|[负−-]\s*[\d￥]',clean(parts[i][1]),re.I) for i in close)
            # Compare every reading at this location before appending any of them.
            conflict=any((v,d['unit'])!=(amount(t['reading']),t['unit']) and
                2*(min(x+w,t['x']+t['w'])-max(x,t['x']))>=min(w,t['w']) and
                2*(min(y+h,t['y']+t['h'])-max(y,t['y']))>=min(h,t['h']) for t in p['diagnostics'])
            for i in close:
                for a in extract([parts[i]],{}):
                    if a[5] is not None and (a[5]!=v or d['unit']!='元' or risk or conflict):
                        held[i]='同一区域数字或单位复读冲突，核对原页'
                        conflict=True
            if d['verified'] is True and d['unit']=='元' and v is not None and v not in seen and not risk and not conflict:
                parts.append(fragment(n,[x,y,w,h],raw))
                seen.add(v)
            else:
                value=(raw+' '+d['unit']) if v is not None else '未确认'
                note='同区复读不一致' if conflict else '请核负号、单位或币种' if risk else d['note']
                warnings.append(f"需人工核对 · 第{n}页 框 {x},{y},{w},{h} 数字复读 {value}，{note}，未另计入金额")
    warnings.extend(scan_warnings(parts))
    if len(warnings)>30:warnings=warnings[:29]+[f'需人工核对 · 另有 {len(warnings)-29} 项，请逐页复核']
    return parts,[*warnings,*issues],held
