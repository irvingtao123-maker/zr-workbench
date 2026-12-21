"""Generate a general document-review rubric. Neither a database connection nor any file from a case is used."""
import json
from pathlib import Path
from deepseek_local import MODEL,answer
FIELDS=['条款','付款','本金','利息','费用','余额','汇总','性质未知']
EVIDENCE=['未明确单位','缺产品标识','多个产品','产品命中金额不同','同产品同金额','仅目录命中','同产品同金额且有其他文件','副本来源矛盾']
RESULTS=['查原文单位','区分条款和交易','查用途和流水','补产品证据','查时点或口径','核对申报字段','拆分多产品','核对副本来源']
if __name__=='__main__':
    prompt='你是财务文档审核流程设计师。为以下通用笛卡尔积设计复核策略。每一种字段在每一种条件下，选最优先复核的一项，不得决定入账或归属。输出JSON对象，键为字段名，值为8个整数的数组，依照条件的顺序对应复核方向编号，从0开始。字段'+json.dumps(FIELDS,ensure_ascii=False)+'。条件'+json.dumps(EVIDENCE,ensure_ascii=False)+'。复核方向'+json.dumps(dict(enumerate(RESULTS)),ensure_ascii=False)
    response=answer(prompt)
    assert set(response)==set(FIELDS)
    result={}
    for field in FIELDS:
        values=response[field]
        assert len(values)==len(EVIDENCE) and all(type(v)==int and 0<=v<len(RESULTS) for v in values)
        result[field]=dict(zip(EVIDENCE,[RESULTS[v] for v in values]))
    Path('semantic-reviews.json').write_text(json.dumps(dict(model=MODEL,policy=result),ensure_ascii=False,indent=2))
    print('general policies',len(FIELDS)*len(EVIDENCE))
