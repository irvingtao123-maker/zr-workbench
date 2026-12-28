import {readFileSync} from 'node:fs';
import {runInNewContext} from 'node:vm';
import {test} from 'node:test';
import assert from 'node:assert/strict';

const source=path=>readFileSync(new URL('../src/'+path+'.js',import.meta.url),'utf8');
const session=source('desk/00-session'),cloud=source('cloud/02-actions');
const code=[
  session.slice(session.indexOf('const esc='),session.indexOf('const roles=')),
  source('cloud/00-queue').split('function cloudQueue(')[0],
  source('desk/07-archives'),
  source('desk/14-live'),
  cloud.slice(cloud.indexOf('function cabButton('),cloud.indexOf("document.addEventListener('click',async e=>{",cloud.indexOf('function showMoves('))),
].join('\n');
function app(user={}){
  const transitions=[],notifications=[],requests=[],timers=[];
  const ctx={user:{cloud:true,cloudBound:true,cloudRoot:'space!folder',level:'operator',...user},selectedProject:'P1',
    authEpoch:1,generation:4,current:'files',token:'t',location:{protocol:'https:'},
    items:[{file:'F1',sync:'同名冲突',sources:[{source:'A&B<1>.pdf',sync:'同名冲突'},{source:'别名.pdf',sync:'已同步'}]}],
    canReadFile:()=>true,canEdit:()=>['operator','admin'].includes(ctx.user.level),
    api:async path=>{requests.push(path);return {ok:true}},
    nav:async key=>transitions.push(key),say:text=>notifications.push(text),
    catalog:{},navigationCount:0,setInterval(){},dialog:{open:false,querySelectorAll:()=>[]},document:{hidden:false},$:()=>({}),
    setTimeout:fn=>timers.push(fn),modal:(_t,_a,html)=>{ctx.html=html},
  };
  runInNewContext(code,ctx);
  return {ctx,transitions,notifications,requests,timers};
}
test('local-only project suppresses cloud messages and retry in files and recycle bin',async()=>{
  const {ctx,requests}=app({independent:true});
  assert.equal(ctx.projectLink(),'');
  assert.equal(ctx.deliveryLabel('已同步'),'本地保存');
  assert.equal(ctx.deliveryLabel('包内原件'),'包内原件');
  assert.equal(ctx.deliveryDetails('F1'),'');
  assert.match(ctx.analysisNotice(),/仅在本机保存/);
  ctx.showMoves([{path:'old',removed:'2020-01-01',status:'需处理'}],true);
  assert.doesNotMatch(ctx.html,/重试同步|云盘/);
  await assert.rejects(ctx.retryDelivery('F1'),/当前项目/);
  assert.deepEqual(requests,[]);
});
test('binding, permission, current file and server-confirmed retry status are mandatory',async()=>{
  for(const flags of [{cloudBound:false},{cloud:false},{level:'lawyer'}]){
    const {ctx,requests}=app(flags);
    await assert.rejects(ctx.retryDelivery('F1'),/当前项目/);
    assert.equal(requests.length,0);
  }
  const {ctx,requests,transitions,notifications}=app();
  await assert.rejects(ctx.retryDelivery('old-project'));
  const html=ctx.deliveryDetails('F1');
  assert.match(html,/A&amp;B&lt;1&gt;\.pdf/);
  assert.match(html,/云盘已同步/);
  assert.match(html,/未覆盖/);
  await Promise.all([ctx.retryDelivery('F1'),ctx.retryDelivery('F1')]);
  assert.deepEqual(requests,['files/F1/retry-sync']);
  assert.deepEqual(transitions,['files']);
  assert.match(notifications[0],/同名文件/);
  ctx.api=async()=>({ok:false});
  await assert.rejects(ctx.retryDelivery('F1'),/回执/);
  ctx.api=async()=>{throw Error('该文件当前无需重试')};
  await assert.rejects(ctx.retryDelivery('F1'),/原上传人/);
  ctx.items[0].sync='已同步';
  await assert.rejects(ctx.retryDelivery('F1'),/当前项目/);
});
test('a managed binding supports retries without granting a direct link',async()=>{
  assert.equal(app().ctx.projectLink(),'/f/space!folder');
  assert.equal(app({cloudBound:false}).ctx.projectLink(),'');
  for(const cloudRoot of [null,'../other','..','a!','a!b!c','a!%2F','a!b\n']){
    const {ctx,requests}=app({cloudRoot});
    assert.equal(ctx.projectLink(),'');
    assert.match(ctx.analysisNotice(),/当前项目绑定/);
    await ctx.retryDelivery('F1');
    assert.deepEqual(requests,['files/F1/retry-sync']);
  }
});
test('navigation refreshes the drive grant and clears stale root on revocation',()=>{
  const {ctx}=app();
  ctx.refreshDrive({cloudBound:true,cloudRoot:null});
  assert.equal(ctx.projectLink(),'');
  assert.equal(ctx.deliveryAccess(),true);
  ctx.refreshDrive({cloudBound:true,cloudRoot:'a$b!new'});
  assert.equal(ctx.projectLink(),'/f/a%24b!new');
  ctx.refreshDrive(undefined);
  assert.equal(ctx.projectLink(),'');
  assert.equal(ctx.deliveryAccess(),false);
  ctx.user.independent=true;
  ctx.refreshDrive({cloudBound:true,cloudRoot:'a$b!new'});
  assert.equal(ctx.user.cloudRoot,null);
});
test('stale delivery acknowledgements and old upload polling cannot refresh another project',async()=>{
  const {ctx,requests,transitions,notifications,timers}=app();
  ctx.trackImport('F1');
  const wait=ctx.retryDelivery('F1');
  ctx.selectedProject='P2';
  await wait;
  await timers.shift()();
  assert.deepEqual(requests,['files/F1/retry-sync']);
  assert.deepEqual(transitions,[]);
  assert.deepEqual(notifications,[]);
});
test('intake polling cannot interrupt a route change, a recipient selection, or an active download',async()=>{
  for(const action of ['navigate','switch','pick','download','idle']){
    const {ctx,transitions,timers}=app();
    ctx.current='checks';ctx.$=()=>null;ctx.trackImport('F1');
    ctx.api=async()=>{
      if(action==='navigate')ctx.navigationCount++;
      if(action==='switch')ctx.generation++;
      if(action==='pick')ctx.$=key=>key==='main [data-household]'?{value:'A',options:[{},{}]}:null;
      if(action==='download')ctx.$=key=>key==='main [data-draft]:disabled'?{}:null;
      return {items:[{file:'F1',steps:{关联:{state:'完成'}}}]};
    };
    await timers.shift()();
    assert.deepEqual(transitions,action==='idle'?['checks']:[]);
  }
});
test('team contribution never grants general editing or administration',()=>{
  const roles=source('desk/02-milestones');
  const gates=roles.slice(roles.indexOf('const canDownloadOriginal='),roles.indexOf('function list()'));
  for (const [level,team,contribute,expected] of [
    ['lawyer',true,true,[true,false,true]],['lawyer',false,false,[false,false,true]],
    ['reader',true,false,[false,false,true]],['operator',false,false,[true,true,true]]
  ]){
    const actual=runInNewContext(gates+';[canSubmitCase(),canEdit(),canDownloadOriginal()]',{user:{level,team,contribute}});
    assert.deepEqual(Array.from(actual),expected);
  }
});

test('only project workers get the joint editing and review capabilities',()=>{
  const raw=source('desk/02-milestones'),gates=raw.slice(raw.indexOf('const canDownloadOriginal='),raw.indexOf('function list()'));
  const review=source('cloud/00-queue');
  for(const level of ['operator','lawyer','reader']){
    const member=level!=='reader',user={level,team:true,teamWork:member,login:'me'};
    const ctx={user,other:{actor:'other',decision:'建议关联'},mine:{actor:'me',decision:'建议关联'}};
    const result=runInNewContext(gates+review.slice(review.indexOf('function cloudReviewMode'),review.indexOf('function cloudPoint'))+
      ';[canEdit(),cloudMayAct(null),cloudReviewMode(other),cloudReviewMode(mine),canDownloadOriginal()]',ctx);
    assert.deepEqual(Array.from(result),[member,member,member,false,true]);
  }
});
