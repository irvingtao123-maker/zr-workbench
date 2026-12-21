"""DeepSeek develops an abstract taxonomy. The local matcher never transmits case data."""
from deepseek_local import answer,MODEL
import json
from pathlib import Path
TAGS={'合同门槛':['起点','最低','不少于','不低于','起购','认购起点','上限','下限','递增','整数倍','不超过'],
 '示例':['举例','示例','假设','例如','例：','举例如下'],
 '费率条件':['报酬','保管费','管理费','手续费','年化','费率','预期收益率'],
 '主体信息':['注册资本','实收资本','注册资金'],
 '本金':['认购金额','本金','投资金额','申购金额','实付金额','认购资金'],
 '支付':['付款金额','汇款金额','交易金额','转账金额','支付金额'],
 '利息':['利息','计息','利率','孳息'],
 '费用':['诉讼费','受理费','保全费'],
 '合计':['合计','总额','小计','汇总'],
 '余额':['期末','余额','净值','期初','账面价值']}
if __name__=='__main__':
    prompt='你在设计一套通用金融文档分类词典。按给定每个类别补充3至5个常见的同义字段短语。只输出 JSON 对象，保留所有键，每个值是简体中文字符串数组。'+json.dumps(TAGS,ensure_ascii=False)
    data=answer(prompt)
    import re
    clean={k:[t for t in data[k] if isinstance(t,str) and re.fullmatch('[一-龥]{2,12}',t)][:5] for k in TAGS}
    assert all(clean.values())
    Path('semantic-terms.json').write_text(json.dumps(dict(model=MODEL,terms=clean),ensure_ascii=False,indent=2))
