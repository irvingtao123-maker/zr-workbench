"""Classify each immutable version from its own text and verified page boxes."""
import re
import unicodedata
import semantic
import filing_model as model

RULES = (
 ('0404',r'送达地址确认书|送达回证|送达回执|送达地址及方式|原告提供的被告联系|律师事务所函|律师函|催告函|催收函|告客户书'),
 ('0501',r'授权委托书|委托代理协议|委托代理合同|律师执业证|律师执业证号|执业机构.{0,40}执业证|项目受理单'),
 ('0401',r'申报金额说明书|债权申报表|债权登记表|申报本金.{0,30}申报利息|债权计息底稿|债权核定表'),
 ('0403',r'法律意见书|专项审阅意见|诉讼要点分析|审查意见书|初步法律意见|复核意见书'),
 ('0402',r'民事起诉状|民事诉状|民事判决书|民事裁定书|执行裁定书|执行通知书|保全申请书|财产保全申请|质证意见|答辩状|答辩意见|执行异议|追加被告申请|举证通知书|证据目录|民事传票|人民法院传票|证据清单|人民法院.{0,35}传票'),
 ('0301',r'个人客户交易明细|银行流水|账户流水|银行对账单|专户交易明细|交易流水清单|借款记录统计表|银行转账记录统计'),
 ('0302',r'银行.{0,10}回单|银行.{0,8}转账凭证|电子回单|回单编号|转账成功|汇款回执|付款回单|收款回单|支付凭证|入账凭证|交易回执'),
 ('0303',r'尾款交割|尾款核对|回款核销|交割核对'),
 ('0103',r'受益权转让|受益权受让|份额确认书|投资协议|股权转让协议|借款合同|信托单位确认书|认购申请书|申购申请书|转让确认书|转让协议书|^借条'),
 ('0101',r'风险申明书|风险声明书|信托合同补充协议|信托协议书|集合资金信托合同|信托计划信托合同'),
 ('0102',r'投资标的清单|投向汇总表|投资配置清单|产品投向明细|合同约定投向'),
 ('0201',r'不动产权证书|产权登记回执|权属清单|权属证明书'),
 ('0202',r'资产评估报告|资产估值报告|估值复核表'),
 ('0203',r'拍卖成交确认书|成交确认书|资产处置方案|挂牌公告'),
 ('0502',r'工作交接单|办理与交接记录|项目分工表|责任岗位表'),
 ('0503',r'成果移交单|成果交付清单|交付回执|阶段工作报告|项目进展报告|阶段通报')
)
ROLE={'0402':'法律文书','0403':'法律文书','0404':'法律文书','0302':'银行回单',
      '0101':'信托合同','0401':'计算底稿'}
BLOCK=re.compile(r'聊天|微信|朋友圈|截图|新闻|推介|报道|自媒体|执业证复印|个人页面|合并|证据汇总')
def features(parts,pages):
    text=''.join(x[1] for x in parts[:650] if x[2]!='OCR')[:24000]
    scans=''.join(b['text'] for page in pages for b in page['boxes'])[:24000]
    if not scans:
        scans=''.join(x[1] for x in parts[:650] if x[2]=='OCR')[:24000]
    norm=lambda t:re.sub(r'\s+','',unicodedata.normalize('NFKC',t))
    body=norm(text or scans)
    if text and scans:
        body=norm(text)[:12000]+norm(scans)[:12000]
    heading=body[:240]
    matches=[]
    for code,pattern in RULES:
        found=re.search(pattern,heading)
        if found:
            matches.append((found.start(),code,found.group()))
    matches.sort()
    code=matches[0][1] if matches else ''
    if not code and '银行' in heading and '受理' in body and re.search('转账|交易金额|汇款|收款人',body):
        code='0302'
    if not code and '信托合同' in heading and ('合同编号' in heading or '受托人' in heading):
        code='0101'
    role=ROLE.get(code,'文种待核')
    if '起诉状' in heading:role='起诉状'
    elif '证据目录' in heading:role='证据目录'
    elif '确认书' in heading:role='确认书'
    elif '计划说明书' in heading:role='计划说明书'
    elif '管理报告' in heading:role='定期报告'
    mode='OCR' if scans else (parts[0][2] if parts and parts[0][2] in semantic.MODES else '其他')
    def keywords(sample):
        return sorted({w for w in semantic.WORDS if w in sample},key=lambda w:(sample.find(w),w))[:18]
    vec=[role,mode,sorted(keywords(heading)),sorted(keywords(body[240:]))]
    return body,code,model.validate(vec)

def decide(name,body,rule,vector,answer=None,folder=""):
    """Evidence from the current version outranks mentions in its attachments."""
    try:from support.archive_classification import TAXONOMY
    except ModuleNotFoundError:from archive_classification import TAXONOMY
    assert {c['code']:c['name'] for g in TAXONOMY['groups'] for c in g['children']}==model.CATEGORIES
    h=body[:160]
    def result(code,reason,suggest=True):
        candidates=list(dict.fromkeys(x for x in (code,rule,answer) if x in model.CATEGORIES)) if suggest else []
        return dict(status='classified' if code else 'provisional' if candidates else 'unclassified',
                    code=code or next(iter(candidates),None),reason=reason,candidates=candidates,
                    modelCode=answer,sourceModel=semantic.MODEL if answer else None,
                    inputHash=semantic.sha(semantic.dump([vector,model.PROMPT])),rules=1)
    # An explicit litigation exhibit folder establishes use, never evidentiary validity.
    exhibits=bool('诉讼' in folder and '证据' in folder) or any(re.search('起诉.{0,8}证据|证据.{0,8}文件|证据.{0,8}证据|诉讼证据',p) for p in folder.split('/'))
    if name.lower().endswith('.zip'):return result(None,'压缩包请分卷后归档',False)
    if not body:return result(None,'未取得可读文字，请核对原件清晰度',False)
    if re.search('诉讼.{0,12}登记信息查询|诉讼.{0,12}信息查询',h):return result('0402','诉讼信息查询材料，归入诉讼保全与执行')
    if '质证意见' in name and '证据' in name and '合同' in h:return result('0402','包含合同附件的质证材料，按诉讼用途归档')
    if (re.search('财产.{0,8}申请书',h) and '申请人' in h or
        ('人民法院' in h and ('保全' in h or '申请' in name or '律师使用承诺' in name)) or
        ('律师' in h and '申请' in name and '诉讼代理' in h) or
        ('判决' in name and '判决' in h and '起诉' in folder)):
        return result('0402','法院办理或诉讼申请材料，归入诉讼保全与执行')
    if '原告' in name and '身份' in name and '身份' in h:
        return result('0402','原告诉讼主体资格附件，按诉讼用途归档')
    if '份额确认书' in name and '份额' in h and '合同' in h and not BLOCK.search(name):
        return result('0103','份额确认书及份额字段相符，自动归入投资协议与交易合同')
    if re.search('受益权.{0,8}申请',name) and re.search('受益权.{0,12}申请|申请.{0,12}受益权',h):
        return result('0103','受益权申请及正文相符，自动归入投资协议与交易合同')
    if '送达' in name and '确认' in name and '送达' in body[:400]:
        return result('0404','送达确认资料，自动归入函件与送达')
    def exhibit():
        return result('0402','按原诉讼证据目录归入诉讼保全与执行，仅表示材料用途')
    if '证据材料' in name or '证据清单' in name and '诉讼' in folder:
        if re.search('证据|原告|法院|诉讼',body):return result('0402','诉讼证据清单或汇编，按诉讼用途归档')
    if BLOCK.search(name):
        if exhibits:return exhibit()
        return result(None,'截图、合卷或辅助资料，请按证明用途确认目录',False)
    def title(pat):return re.search(pat,h)
    code=None
    if title('起诉状|质证意见|答辩意见|答辩状|民事判决书|民事裁定书|执行裁定书|财产保全申请|保全申请书|追加被告申请|举证通知书|传票|证据目录|证据清单') and rule=='0402':
        code='0402'
    elif title('财产线索清单') and '保全' in body:code='0402'
    elif title('律师事务所函|送达地址确认书|原告提供的被告联系|送达地址及方式'):code='0404'
    elif title('授权委托书|委托代理协议|委托代理合同') or '律师执业证' in name and re.search('执业|律师事务所',body):code='0501'
    elif title('诉讼要点分析|法律意见书|专项审阅意见'):code='0403'
    elif title('借款记录统计表') and '借条' not in name:code='0301'
    elif title('^借条'):code='0103'
    elif title('个人客户交易清单|银行转账记录统计|银行对账单|银行流水|个人客户交易明细'):code='0301'
    elif title('申报金额说明书|债权申报表|债权登记表'):code='0401'
    elif title('执行.{0,6}申请书|执行异议') and rule=='0402':code='0402'
    elif title('保管协议') and '信托' in h:code='0103'
    elif title('计息天数') and '本息合计' in body and '认购金额' in body:code='0401'
    elif title('份额确认书|受益权转让协议|受益权转让确认|受益权受让确认|转让确认书|^借条') and not title('起诉状|答辩|质证'):code='0103'
    elif title('风险申明书|风险声明书') and '信托' in h:code='0101'
    elif title('年化参考收益率公示表') and '信托' in body and ('收益率' in name or answer=='0101'):code='0101'
    elif rule=='0302':
        if '银行' in h and re.search('交易金额|金额|收款|付款|汇款|交易流水|回单编号',body) and (
            title('回单|转账凭证|回执|网上银行转') or answer==rule or '受理' in body and '收款' in body):
            code=rule
    else:
        for group in TAXONOMY['groups']:
            for item in group['children']:
                cid=item['code']
                if cid=='0302':continue
                label=any(t in h[:80] for t in item['titles'])
                terms=sum(t in body for t in item['terms'])
                if label and (terms>=2 or cid==rule==answer or terms and cid==rule):
                    if code and code!=cid:return result(None,'正文涉及多个目录，请核对主要用途')
                    code=cid
    if code:
        if re.search('答辩|质证|起诉状|证据[一二三四五六七八九十0-9]',name) and code.startswith('01'):
            return result(None,'文件名与正文文种不一致，请核对原件')
        return result(code,('标题与正文分类一致' if answer==code else '依据原件标题与文书格式')+'，自动归入'+model.CATEGORIES[code])
    if exhibits:return exhibit()
    if re.search('起诉|诉讼',folder) and re.search('证据材料|证据清单|证据汇总',name):return exhibit()
    return result(None,'缺少明确的文书标题或用途，请核对候选目录' if rule or answer in model.CATEGORIES else '现有目录未能明确匹配，请按证明用途核对')

def authorized(name,parts):
    from deployment import SETTINGS,exclusion
    return SETTINGS and exclusion() not in name and not any(exclusion() in p[1] for p in parts)

def classify(name,parts,scans,*,allow_model=False,verify=None):
    from cloud_pipeline import LOCAL_ONLY,FORMAL,clean
    body,rule,vector=features(parts,list((scans or {}).values()))
    answer=None
    if allow_model and not name.lower().endswith('.zip') and authorized(name,parts) and FORMAL.search(body) and not LOCAL_ONLY.search(clean(name)) and not any(LOCAL_ONLY.search(clean(p[1])) for p in parts):
        import semantic_worker
        if semantic_worker.enabled('increment'):
            if verify:verify()
            try:answer=model.ask([vector])[0]
            except Exception as exc:
                print('目录判读暂不可用，使用本地文书规则',type(exc).__name__,flush=True)
    return decide(name.split('/')[-1],body,rule,vector,answer,name.rpartition('/')[0])
