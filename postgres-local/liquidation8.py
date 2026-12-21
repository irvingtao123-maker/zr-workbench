from probe8 import docs,CACHE
import hashlib,json,re
from decimal import Decimal
def forecast():
 seeds=json.loads((CACHE/'liquidation-seeds.json').read_text())
 rx=re.compile('|'.join(map(re.escape,seeds)))
 result=[]
 for sha,n,pg in docs():
    if not pg:continue
    title=pg[0][:250]
    plans=set(rx.findall(title))
    if len(plans)!=1 or not re.search('清算|终止|分配报告',title):continue
    for i,t in enumerate(pg,1):
        for m in re.finditer(r'(?:累计|合计|共计|总计|实现|分配|支付|取得|获得).{0,28}?(?:信托收益|收益总额|信托利益|收益)[^。；]{0,24}?([\d,]+\.\d{1,4})(万?)元',t):
            result.append(dict(plan=next(iter(plans)),amount=str(Decimal(m[1].replace(',',''))*(10000 if m[2] else 1)),quote=m[0],page=i,sha=sha))
 return result
if __name__=='__main__':
 raw=json.dumps(forecast(),ensure_ascii=False).encode()
 with (CACHE/'liquidation-prediction.json').open('xb') as f:f.write(raw)
 print(hashlib.sha256(raw).hexdigest(),len(json.loads(raw)))
