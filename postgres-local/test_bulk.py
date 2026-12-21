"""Only for an isolated, session-authenticated restore. No external calls."""
import io
def verify(c,sc,cli,origin,base,operator,local_op,reader,lawyer,guest,api):
    from delivery import process
    assert c.info.dbname==sc.info.dbname and c.info.dbname.startswith('zr_desk_test_')
    name='QA回执.txt'
    payload=b'QA-case-20261221'
    def post(token,path,body=payload,expected=200):
        res=cli.post('/api/upload',base_url=base,headers={'Origin':origin,'Authorization':'Bearer '+token},
            data={'relative':path,'file':(io.BytesIO(body),path.rsplit('/',1)[-1])})
        assert res.status_code==expected,(res.status_code,expected,res.json.get('error'))
        return res.json
    for token in (reader,guest,lawyer,local_op):
        post(token,name,expected=403)
    for p in ['../','/','A//','C:/','A\\','A/%2F/','A/.private/']:
        post(operator,p+name,expected=400)
    path='QA入卷/'+name
    first=post(operator,path)
    assert first['status']=='已收录新件'
    assert post(operator,path)['status']=='已收录'
    assert post(operator,name)['status']=='合并来源'
    post(operator,path,b'changed',409)
    post(operator,path+'/test.txt',expected=409)
    assert not any('sources' in r for r in api('list/files',reader)['items'])
    def send(plan,data):
        assert plan['subject'] and data==payload
        return dict(state='已同步',fid='isolated-test',etag='test')
    with c.transaction():
        c.execute("update hub.binding set healthy=false")
    assert not process(sc,send)
    c.execute("update hub.binding set healthy=true,checked=now()")
    assert process(sc,lambda p,b:dict(state='同名冲突'))
    api('files/'+first['file']+'/retry-sync',reader,{},403)
    api('files/'+first['file']+'/retry-sync',operator,{})
    assert process(sc,send) and process(sc,send) and not process(sc,send)
    assert c.execute("select count(*) n from desk.delivery where state='已同步'").fetchone()['n']==2
    print('PASS operator upload, retry, duplicate, directory conflict, reader isolation, stale binding')
    from delivery import relocate_one
    obj=dict(file=first['file'],path=path)
    other=dict(obj,path=name)
    def move(plan,data):
        assert plan['subject'] and not data and plan['fid']=='isolated-test'
        return dict(fid=plan['fid'],state='已回收' if plan['trash'] else '已恢复')
    for t in (local_op,reader,lawyer,guest):
        api('recycle',t,dict(action='回收',items=[obj]),403)
    api('recycle',operator,dict(action='回收',items=[obj,dict(obj,path='不存在')]),403)
    assert not api('recycle',operator)['items']
    api('recycle',operator,dict(action='回收',items=[obj]))
    assert relocate_one(sc,move)
    assert api('files/'+first['file'],operator)==payload
    api('recycle',operator,dict(action='回收',items=[other]))
    assert relocate_one(sc,move)
    api('files/'+first['file'],operator,code=404)
    post(operator,name,expected=409)
    api('recycle',operator,dict(action='恢复',items=[obj,other]))
    assert relocate_one(sc,move) and relocate_one(sc,move)
    assert api('files/'+first['file'],operator)==payload
    assert not api('recycle',operator)['items']
    assert c.execute("select count(*) n from desk.removal where status='已恢复' and not remote").fetchone()['n']==2
    print('PASS owner only, atomic removal, alias retention, body denial and verified restore')
