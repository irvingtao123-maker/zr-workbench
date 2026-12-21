"""A one-way, closed-vocabulary projection and the only outbound group-analysis route."""
import hashlib,json,re
from deepseek_local import MODEL,request
POLICY='roles-v1'
ROLES=('计算底稿','信托合同','计划说明书','起诉状','证据目录','文种待核','银行回单','定期报告','确认书','合同条款','法律文书','其他')
USES=('底稿本金核对','规模与优先顺序','收益分档','诉讼请求','诉状陈述付款','诉状其他引述','目录引述','上下文待核')
TAGS=('本金','申报','利息','费用','合计','支付','余额','主体信息','合同门槛','示例','费率条件','注册资本','总额','价款','违约金','收益','金额','诉讼费','金额待定')
MATCH=('产品及金额相符','多个可能或仅目录','仅同额','副本目录冲突','多产品待辨','仅产品关联','产品与金额不一致','背景或条款','缺单位或金额','待补依据')
MODES=('正文','表格','单元格','OCR','其他')
BASIS=('邻近正文','文首','目录','未知')
UNITS=('明确','未明')
FIELDS=('本金','利息','费用','申报')
WORDS=tuple('最低 认购起点 门槛 规模 优先 以上 以下 小于 大于 不足 低于 不低于 含 超过 递增 上限 最高 预计 预期 收益率 年化 收益 业绩 示例 假设 例如 演算 报酬 保管费 管理费 服务费 诉讼费 费用 利息 本息 违约金 注册资本 合计 总计 余额 期初 期末 净值 持仓 估值 账面 份额 比例 本金 申报 到期 受让 转让 认购 申购 赎回 兑付 分配 返还 赔偿 支付 已付 已收 实付 实收 付款 收款 汇入 划转 汇款 转账 到账 回单 受理 交易 流水 借方 贷方 账户 银行 户名 对方 用途 合同 委托 受益 信托资金 投资 诉讼请求 起诉 判决 申请 原告 被告 证据 目录 单价 价格 拍卖 成交 资产 债权 债务 出资 约定 应当 尚未 不得 累计 当期 日期'.split())
KINDS=('信息不足','合同门槛或规模','收益条件或示例','底稿核算','申报或诉讼主张','目录或转述','付款线索','入账线索','本金或份额','利息或收益','费用','余额或统计','处置或回款','主体背景')
LINKS=('待补证','仅背景','核对申报原列','跨文件同值待查','检查冲突','核查付款与入账','回查被引用证据')
NEXT=('查单位或币种','查凭证与流水号','查合同条款','查产品期类及主体','查起息与截止日期','查底稿公式','取目录所列原件','查重复或版本','查收付方向','复核扫描件','查费用票据','核对申报字段')
RISKS=('依据不足','条款误计','重复计算','口径或期间','产品归属','转述未证实','收付方向不明','识别误差','缺少单位','主体未核')
ENUMS=(KINDS,LINKS,NEXT,RISKS)
COLUMNS=(ROLES,USES,TAGS,MATCH,MODES,BASIS,UNITS)
def sha(t):return hashlib.sha256(t.encode('utf8')).hexdigest()
def dump(v):return json.dumps(v,ensure_ascii=False,separators=(',',':'),sort_keys=True)
def choose(v,values):return v if type(v)==str and v in values else values[-1]
def terms(text,right=False):
    found=sorted(((text.find(w) if right else text.rfind(w),w) for w in WORDS if w in text))
    return [w for _,w in (found[:9] if right else found[-9:])]
def profile(data,parts,pos,start,raw,amount,role,usage,other):
    text=parts[pos][1]
    if start<0 or not raw or text[start:start+len(raw)]!=raw:raise ValueError('原文位置失效')
    left=(''.join(p[1] for p in parts[max(0,pos-3):pos])+text[:start])[-75:]
    right=(text[start+len(raw):]+''.join(p[1] for p in parts[pos+1:pos+4]))[:65]
    h=''.join(p[1] for p in parts[:12])[:350]
    if role=='文种待核':
        if '回单' in h[:35] and '付款' in h and '收款' in h:role='银行回单'
        elif '报告' in h[:55]:role='定期报告'
        elif '确认书' in h[:48]:role='确认书'
        elif '合同' in h[:65]:role='合同条款'
        elif any(w in h[:50] for w in ('诉状','裁定书','判决书','法律意见')):role='法律文书'
    attrs=[role,usage,data.get('tag'),data.get('status'),parts[pos][2],data.get('basis'),'明确' if amount is not None else '未明']
    vector=[choose(v,values) for v,values in zip(attrs,COLUMNS)]
    fields=[w for w in FIELDS if any(x.endswith(' '+w) for x in data.get('same',[]))]
    return vector+[fields,terms(left),terms(right,True),sorted(set(other))[:5]]
def validate(v):
    if type(v)!=list or len(v)!=11:raise ValueError('投影长度异常')
    for x,allowed in zip(v,COLUMNS):
        if type(x)!=str or x not in allowed:raise ValueError('非许可字段')
    for x,allowed,n in zip(v[7:],(FIELDS,WORDS,WORDS,ROLES),(4,9,9,5)):
        if type(x)!=list or len(x)>n or any(type(y)!=str or y not in allowed for y in x) or len(set(x))!=len(x):
            raise ValueError('非许可标记')
    return v
SYSTEM="""你是金融资料核查助手。每行是一组独立的去标识证据特征，按其上下文分别判断，不能合并同类行。标签或匹配只是初筛，同数值不等于同笔款。不要推断身份，不确认权属，不决定入账。目录是转述、诉状是当事人主张，合同门槛、收益档、估算和例子不是交易。保留单位缺失与OCR风险。底稿仅供核算，区分付款与入账。
各行依次为临时序号、文种、用途初筛、字段、匹配、载体、产品依据、单位、同值字段列表、金额前关键词、金额后关键词、其他不同内容同产品同值文种。空表表示缺少线索。逐行综合分析，挑选最贴切的金额性质、关联建议、下一步、首要风险四项，均用下表整数。输出严格JSON对象 {"rows":[[临时序号,性质码,关联码,下一步码,风险码]]}，一行一条，序号必须原样返回，不要说明。"""
PROMPT=SYSTEM+dump([dict(enumerate(k)) for k in ENUMS])
def input_hash(v):return sha(POLICY+MODEL+PROMPT+dump(validate(v)))
def payload(vectors):
    if not 1<=len(vectors)<=48:raise ValueError('批次大小异常')
    rows=[[i,*validate(x)] for i,x in enumerate(vectors,1)]
    return dict(model=MODEL,messages=[dict(role='system',content=PROMPT),dict(role='user',content=dump(rows))],
                temperature=0,thinking={'type':'disabled'},response_format={'type':'json_object'},max_tokens=2600)
def codes(row):
    if type(row)!=list or len(row)!=4 or any(type(n)!=int or not 0<=n<len(a) for n,a in zip(row,ENUMS)):
        raise ValueError('响应越界')
    return dict(zip(('kind','link','next','risk'),[a[n] for n,a in zip(row,ENUMS)]))
def unique(pairs):
    if len(dict(pairs))!=len(pairs):raise ValueError('重复字段')
    return dict(pairs)
def decode(out,n):
    if out.get('model')!=MODEL or len(out['choices'])!=1:raise ValueError('模型不匹配')
    answer=out['choices'][0]
    if answer['finish_reason']!='stop':raise ValueError('不完整')
    parsed=json.loads(answer['message']['content'],object_pairs_hook=unique)
    if type(parsed)!=dict or set(parsed)!= {'rows'} or type(parsed['rows'])!=list or len(parsed['rows'])!=n:raise ValueError('行数不一致')
    ids={}
    for item in parsed['rows']:
        if type(item)!=list or len(item)!=5:raise ValueError('非结构化')
        k=item[0]
        if type(k)!=int or not 1<=k<=n or k in ids:raise ValueError('错组')
        codes(item[1:])
        ids[k]=item[1:]
    return [ids[k] for k in range(1,n+1)]
def ask(vectors):
    body=payload(vectors)
    result=request('/chat/completions',body)
    answers=decode(result,len(vectors))
    return answers,sha(dump(body)),sha(dump(answers)),result.get('usage',{}).get('total_tokens',0)
