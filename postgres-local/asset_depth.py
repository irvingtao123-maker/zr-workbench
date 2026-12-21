"""Read only public page text. Return candidate evidence, never post principal or proceeds."""
from probe8 import docs,CACHE
import re,json,collections,hashlib
COMPANY=re.compile(r'[\u4e00-\u9fff（）()A-Za-z0-9·]{3,44}?(?:有限责任公司|股份有限公司|有限公司|合伙企业[（(]有限合伙[）)])')
SPLIT=re.compile(r'融资人情况|融资人|共同还款人|主要投资标的企业情况|用于和|用于给|推荐方为|合同约定|资金运用于|约定出质人|落实了对|投资于|支付给|本信托计划向|本信托计划|本计划向|本计划|信托资金|资金已向|分别向|用于向|通过向|向(?=北京|上海|天津|深圳|广州|杭州|重庆|成都|洛阳|武汉|宁波)|发放给|支付给|投资于|提供给|融资方为|融资人为|借款人为|由|受让|持有的|以下简称|签署的|与|转让给|实际用款人为|借款人|项目公司|交易对手为|抵押人|质押人|保证人|担保人|贷款人|债务人|债权人')
KEY=re.compile(r'[（(]20\d{2}[）)][\u4e00-\u9fff\d]{1,12}(?:方圆执字第|执字第|执恢|执保|执异|执|民初|民终|破申|破)\d{1,8}号|[\u4e00-\u9fff]{1,4}[（(]20\d{2}[）)][\u4e00-\u9fff]{1,9}不动产(?:权|证明)第\d+号|(?:合同编号|合同号|登记证明号|权证号|编号为)[：:]?[A-Za-z\d（）()\-—]{7,52}')
STEP={
 '融资':r'回购本金|贷款合同|发放.{0,12}贷款|融资方|融资人|借款人|信托贷款|转让价款|回购合同|回购协议|受让.{0,22}收益权',
 '担保':r'抵押物|抵押合同|质押合同|保证合同|保证担保|质押登记|抵押登记|抵押权|质权|提供.{0,14}(?:担保|抵押|质押)',
 '执行':r'执行证书|申请强制执行|执行裁定|执行立案|终结本次执行|执行案号|执恢?\d+号|恢复执行|查封|冻结',
 '处置':r'处置方案|拍卖成交|竞买成功|成交裁定|以物抵债|司法拍卖|变卖|流拍|挂牌转让|拍卖公告|拍卖款',
 '回款':r'已收回|已收到|实际收到|收回.{0,12}本金|偿还.{0,14}本金|收到.{0,20}(?:回购款|还款|分配款|执行款|偿还)|已划付|已分配|已向.{0,12}支付|未收到|尚未收回'}
RX={k:re.compile(v) for k,v in STEP.items()}
NEG=re.compile('尚未|未能|未收到|未支付|未偿还|未收回|未按|暂未|未获|无法|未实际|未完成|未予|未到账|并未|未执行')
FUTURE=re.compile('拟于|拟将|将于|应当|预计|如未|计划于|有权|可能|拟对|申请|尚需|待收|将向|应于')
def state(k,q):
 if k=='回款' and NEG.search(q) and re.search(r'已收到[\d,.]+万元|偿还本金[\d,.]+万元',q) and not re.search('未偿还本金|应偿还本金|计划偿还本金|拟偿还本金|应于',q):return '部分履行，余额另核'
 if k=='执行' and '执行证书' in q:return '执行证书，法院受理另核'
 if k=='执行' and '终结本次' in q:return '终本，非清偿'
 if k=='处置' and re.search('有权|推进|拟|申请|将于|公告|起拍',q):return '处置进程，未证实成交'
 if NEG.search(q):return '含否定或未履行'
 if FUTURE.search(q):return '申请或条件待核'
 if k=='回款':
    if '已收到' in q and '对价款' in q:return '计划收款线索'
    if re.search('认购|募集|放款|借款人支付贷款|投资款|转让价款全部用于',q):return '资金方向待核'
    if re.search('受益人|分配|划付',q):return '计划分配线索'
    if re.search('(?:收到|收回|偿还).{0,32}(?:贷款|本金|回购款|还款|本息|执行款)',q):return '上游收款线索'
    return '收付方向待核'
 if k=='处置' and '流拍' in q:return '流拍，待核后续'
 return '原文提及'
def parties(t):
 for m in COMPANY.finditer(t):
    name=SPLIT.split(m[0])[-1].strip('的')
    if len(name)>=7 and not name[0].isdigit() and '中融国际信托' not in name and not name.startswith(('证券','中国银行','中国工商银行','中国建设银行','中国农业银行')):yield name
def walk(seeds,reader=docs):
 seeds=set(seeds)
 rx=re.compile('|'.join(map(re.escape,sorted(seeds,key=len,reverse=True))))
 out={s:dict(names={},steps={k:[] for k in STEP},keys={},links=[]) for s in seeds}
 idx=collections.defaultdict(list)
 def record(s,sha,i,t,via='',rank=0):
    data=out[s]
    if re.search('(?:两种|抵扣|冲抵|口径|抵充|先息后本|先本后息|执行证书|差异|差额)',t) and re.search('本金|回购款',t):
        amounts=re.findall(r'(?<![\d.,])(?:\d{1,3}(?:,\d{3})+|\d{6,})\.\d{2}(?=元)',t)
        if len(set(amounts))>=2 or ('冲抵' in t and '执行证书' in t and t.count('回购本金')>=2):
            data.setdefault('conflicts',[]).append(dict(sha=sha,page=i,quote=t[:1100]))
    for m in KEY.finditer(t):
        key=m[0]
        if key.startswith('编号为') and ('合同' not in t[max(0,m.start()-20):m.end()+25] or len(key)<14):continue
        data['keys'].setdefault(key,[sha,i])
    for k,pat in RX.items():
        for m in list(pat.finditer(t))[:6]:
            pos=m.start();lo=max(t.rfind('。',0,pos)+1,pos-80)
            end=t.find('。',m.end())
            q=t[lo:min(end+1 if end!=-1 else len(t),m.end()+120)]
            if len(q)<10:continue
            if k=='回款' and not re.search('本金|款项|收回|分配|偿还|对价款|回购款|本息|到账|利息|执行款|还款|清偿|支付.{0,18}元',q):continue
            if k=='融资' and not via:
                for nm in parties(q):
                    data['names'].setdefault(nm,[sha,i,q])
            score=rank+sum(w in q for w in ('合同','编号','登记','裁定','元','本金','执行','抵押','质押','回购','收到','名称'))+2*bool(KEY.search(q))
            if k=='执行' and '执行证书' in q:score+=6
            if k=='融资' and re.search('合同编号|编号为|贷款合同|回购本金',q):score+=5
            if k=='回款' and re.search('支付.*转让价款|全部用于|募集资金|投资者支付',q) and '收到' not in q:continue
            data['steps'][k].append(dict(basis='编号交叉' if via else ('计划报告' if rank==4 else '邻近文字'),sha=sha,page=i,quote=q,via=via,score=score,state=state(k,q)))
 for sha,n,pg in reader():
    if not pg:continue
    title=pg[0][:260]
    primary=set(rx.findall(title))
    focus=next(iter(primary)) if len(primary)==1 and re.search('集合资金信托|管理报告|临时报告|清算报告',title) and not re.search('证券代码|股票代码|董事会',title) else None
    if not focus and (CACHE/(sha+'.ocrpages')).exists():
        allnames=set(rx.findall(''.join(pg)))
        if len(allnames)==1 and '受益人大会' in title:focus=next(iter(allnames))
    for i,t in enumerate(pg,1):
        keys=set(KEY.findall(t))
        for key in keys:idx[key].append((sha,i,t))
        products=set(rx.findall(t))
        if focus and not products:products={focus}

        for s in products:
            if focus==s and (not rx.search(t) or s in rx.findall(t)):
                record(s,sha,i,t,rank=4)
                for nm in parties(t):
                    p=t.find(nm)
                    if p>=0:out[s]['names'].setdefault(nm,[sha,i,t[max(0,p-28):p+len(nm)+35]])
            else:
                for nm in parties(t):
                    p=t.find(nm)
                    if p>=0 and abs(p-t.find(s))<360:out[s]['names'].setdefault(nm,[sha,i,t[max(0,p-35):p+len(nm)+38]])
                pos=t.index(s)
                record(s,sha,i,t[max(0,pos-120):pos+200],rank=1)
 for s,data in out.items():
    used=set()
    for depth in range(3):
        todo=sorted(set(data['keys'])-used)[:40]
        if not todo:break
        for key in todo:
            used.add(key)
            a,p=data['keys'][key]
            for sha,i,t in idx[key][:30]:
                if sha==a:continue
                pos=t.index(key)
                window=t[max(0,pos-130):pos+len(key)+180]
                data['links'].append([key,a,p,sha,i])
                record(s,sha,i,window,key)
    for k,hits in data['steps'].items():
        seen=set();chosen=[]
        for h in sorted(hits,key=lambda x:-x['score']):
            if h['quote'] in seen:continue
            seen.add(h['quote']);chosen.append(h)
            if len(chosen)==12:break
        data['steps'][k]=chosen
 return out
if __name__=='__main__':
    import sys
    seeds=json.loads((CACHE/'asset-seeds.json').read_text())+sys.argv[1:]
    results=walk(seeds)
    raw=json.dumps(results,ensure_ascii=False,sort_keys=True).encode()
    dest=CACHE/'asset-predictions-v1.json'
    with dest.open('xb') as f:f.write(raw)
    print(hashlib.sha256(raw).hexdigest(),len(results),sum(bool(v['names']) for v in results.values()))
