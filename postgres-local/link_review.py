"""Map all cases locally. Offline, no model calls, no case information leaves this machine."""
import json
from pathlib import Path
from review_policy import FIELDS,EVIDENCE,RESULTS
policy=json.loads(Path(__file__).with_name('semantic-reviews.json').read_text())
def review(d):
    if not d:return {}
    status=d['status']
    field=d['tag']
    if field in ('合同门槛','示例','费率条件','主体信息'):field='条款'
    if field=='支付':field='付款'
    if field=='合计':field='汇总'
    if field not in FIELDS:field='性质未知'
    if status=='缺单位或金额':rule=0
    elif status=='副本目录冲突':rule=7
    elif len(d['plans'])>1:rule=2
    elif d['basis']=='目录':rule=5
    elif not d['plans']:rule=1
    elif d.get('peer_count'):rule=6
    elif d['lines']:rule=4
    else:rule=3
    tip=policy['policy'][field][EVIDENCE[rule]]
    assert tip in RESULTS
    return dict(model=policy['model'],suggest=tip,caseType=field)
