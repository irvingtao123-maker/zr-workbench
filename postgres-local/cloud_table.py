"""Limit table interpretation to a single row and the current column header."""
import re,unicodedata
from itertools import groupby

def norm(text):
    return unicodedata.normalize('NFKC',text).upper().strip()
# An explicit currency column is authoritative. An unknown or missing code is not RMB.
CURRENCY=re.compile(r'^(?:(?:交易|结算|账户|原|支付|收付|本外|记账|计价|金额|申报))?(?:币种|币别|货币(?:种类|名称|代码)?|CURRENCY)(?:代码|名称|类别)?(?:\s*[（(].*)?$')
RMB=re.compile(r'(?:人民币|RMB|CNY|CNH|元|人民币元|¥|￥|156)(?:\s*[(（](?:人民币|RMB|CNY|元)[)）])?')
FOREIGN=re.compile(r'美元|美金|港元|港币|欧元|日元|日币|英镑|澳元|澳币|澳门元|加元|加拿大元|韩元|卢布|泰铢|台币|法郎|新加坡元|新币|外币|非人民币|[$€£₩]|(?<![A-Z])(?:USD|HKD|EUR|JPY|GBP|AUD|CAD|NZD|SGD|CHF|TWD|KRW|RUB|THB|MOP|INR|AED|MYR|VND|IDR)(?![A-Z])')
def foreign(text):
    return bool(FOREIGN.search(norm(text)))
def coord(part):
    loc,_,mode=part
    if mode=='表格':m=re.fullmatch(r'(表\d+)行(\d+)列(\d+)',loc)
    elif mode=='单元格':
        x=re.fullmatch(r'(.+)!([A-Z]+)(\d+)',loc)
        return (mode,x[1],x[3],x[2]) if x else None
    else:return None
    return (mode,m[1],m[2],m[3]) if m else None

def index(parts,names):
    # Row groups share data, bounded by the existing fragment and character caps.
    out={}
    columns=set()
    previous=None
    for key,positions in groupby(range(len(parts)),key=lambda j:(coord(parts[j]) or (None,))[:-1]):
        if not key:continue
        if key[:2]!=previous:
            columns=set()
            previous=key[:2]
        entries={coord(parts[j])[-1]:j for j in positions}
        cells={k:norm(parts[j][1]) for k,j in entries.items()}
        current={k for k,s in cells.items() if len(s)<64 and CURRENCY.fullmatch(s)}
        if current:columns=current
        unresolved=any(not RMB.fullmatch(cells.get(k,'')) for k in columns)
        # Do not let another row, sheet or a product-like file name identify a row.
        labels=sorted({x for s in cells.values() for x in names(s)})
        standalone=any(len(s)<24 and FOREIGN.fullmatch(s) for s in cells.values())
        for j in entries.values():out[j]=(labels,unresolved or standalone)
    return out
def projected(parts,a):
    # Lookup and model features must see the same heading, never the next row.
    item=parts[a['pos']]
    if item[2] not in ('表格','单元格'):return parts,a['pos']
    heading=next((x.partition(' · ')[2] for x in a['checks'] if x.startswith('核对表头 · ')),'')
    return [['表头',heading,'表格'],item],1
