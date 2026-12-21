"""Closed document projection. No file names, amounts, identifiers or free text."""
import json
import semantic

CATEGORIES = {
    '0101':'信托合同与补充协议','0102':'投向约定与投资清单','0103':'投资协议与交易合同',
    '0201':'产权登记与权属清单','0202':'资产评估与估值报告','0203':'挂牌与成交处置',
    '0301':'账户流水与对账','0302':'收付款回单与凭证','0303':'尾款与交割核对',
    '0401':'债权申报与计息','0402':'诉讼保全与执行','0403':'法律意见与审查复核','0404':'函件与送达',
    '0501':'项目受理与授权','0502':'分工与办理交接','0503':'阶段通报与成果交付'
}
PROMPT = """按文书主要用途选择唯一二级目录，综合考虑文种和标题、正文关键词。风险申明书属于信托合同附属文件，份额确认及受益权转让属于投资交易，证据目录、起诉、答辩和质证属于诉讼，送达地址确认属于函件。避免把引述、聊天和新闻当成正式文书。资料不足或无适配类别用0000。每行依次为临时序号、文种、载体、标题词、正文词。按输入逐行返回严格JSON对象 {"rows":[[序号,"四位目录代码"]]}。目录为""" + semantic.dump(CATEGORIES)


def validate(row):
    if type(row) is not list or len(row)!=4 or row[0] not in semantic.ROLES or row[1] not in semantic.MODES:
        raise ValueError('归档特征无效')
    for group in row[2:]:
        if type(group) is not list or len(group)>18 or any(type(w) is not str or w not in semantic.WORDS for w in group):
            raise ValueError('禁止发送白名单以外特征')
        if sorted(set(group))!=group:
            raise ValueError('特征顺序无效')
    return row


def payload(vectors):
    if not 1<=len(vectors)<=32:
        raise ValueError('批次大小异常')
    rows=[[i,*validate(v)] for i,v in enumerate(vectors,1)]
    return dict(model=semantic.MODEL,messages=[dict(role='system',content=PROMPT),
        dict(role='user',content=semantic.dump(rows))],temperature=0,thinking={'type':'disabled'},
        response_format={'type':'json_object'},max_tokens=1600)


def decode(result,n):
    if result.get('model')!=semantic.MODEL or len(result['choices'])!=1:
        raise ValueError('模型不匹配')
    choice=result['choices'][0]
    if choice['finish_reason']!='stop':
        raise ValueError('返回内容不完整')
    data=json.loads(choice['message']['content'],object_pairs_hook=semantic.unique)
    if type(data)!=dict or set(data)!={'rows'} or type(data['rows'])!=list or len(data['rows'])!=n:
        raise ValueError('批次数量异常')
    answers={}
    for row in data['rows']:
        if type(row)!=list or len(row)!=2:
            raise ValueError('返回结构无效')
        i,code=row
        if type(i)!=int or not 1<=i<=n or i in answers or (code!='0000' and code not in CATEGORIES):
            raise ValueError('分类编号无效')
        answers[i]=code
    return [answers[i] for i in range(1,n+1)]


def ask(vectors):
    body=payload(vectors)
    response=semantic.request('/chat/completions',body)
    return decode(response,len(vectors))
