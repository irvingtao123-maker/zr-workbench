import archive_api,filing
from unittest.mock import patch

def cases():
    for name,body,code in [
        ('银行.txt','银行电子回单 付款户名 收款户名 交易金额','0302'),
        ('份额确认书.pdf','信托合同编号 认购份额 份额确认书','0103'),
        ('申报说明.pdf','申报金额说明书 债权申报','0401'),
        ('新文件.txt','民事起诉状 原告 被告 诉讼请求','0402'),
        ('转账截图.png','银行电子回单 付款户名 收款户名 交易金额',None),
        ('诉讼/证据/转账截图.png','银行电子回单 付款户名 收款户名 交易金额','0402'),
        ('合同.pdf','',None),
        ('技术文件.txt','无归档依据',None)]:
        r=filing.classify(name,[],{1:{'boxes':[{'text':body}]}})
        assert (r['code'] if r['status']=='classified' else None)==code,(name,r)
    # A checkout has no customer deployment file. Exercise both authorization paths
    # without inheriting the operator's live settings or invoking any external model.
    with patch('deployment.SETTINGS',{}),patch('filing.model.ask') as denied:
        filing.classify('文件.txt',[['行','中融信托份额确认书','正文']],{},allow_model=True)
        denied.assert_not_called()
    with patch('deployment.SETTINGS',{'private_exclusion':'示意排除'}),patch('filing.model.ask',return_value=['0101']) as ask,patch('semantic_worker.enabled',return_value=True):
        row=filing.classify('文件.txt',[['行','中融信托份额确认书 1234567 王某','正文']],{},allow_model=True)
        assert row['code']=='0103' and ask.call_count==1 and '1234567' not in str(ask.call_args)
        filing.classify('测试.txt',[['行','中融信托合同','正文']],{},allow_model=True)
        filing.classify('示意排除.txt',[['行','中融信托合同','正文']],{},allow_model=True)
        assert ask.call_count==1
    try:filing.model.payload([['信托合同','OCR',['敏感原文'],[]]])
    except ValueError:pass
    else:raise AssertionError('白名单失效')
    print('PASS text, scans, mixed sources, low evidence, whitelist, model conflict')

if __name__=='__main__':cases()
