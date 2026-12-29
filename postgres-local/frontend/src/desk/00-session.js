'use strict';
let govData=null,govPage=0,govMode='申报',govQ='';
let centerData=null,centerMode='申报核对',centerPage=0,centerSearch='',centerState='';
const $=s=>document.querySelector(s), app=$('#app'), dialog=$('dialog');
const esc=x=>String(x??'—').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const roles={lawyer:'复核律师',guest:'共享访客',admin:'管理员',reader:'内部只读',operator:'经办人'};
const labels={candidate:'候选',conflict:'冲突',confirmed:'已确认',rejected:'排除',reversed:'已撤销',failed:'失败',completed:'已完成',success:'已完成',cninfo:'巨潮资讯'};
let revealTrials=false;
let selectedProject='',catalog=null;
function projectHeaders(){return selectedProject?{'X-Desk-Project':selectedProject}:{}}
async function switchProject(id){
 if(id===selectedProject)return;
 const login=token;
 resetView();token=login;selectedProject=id;
 app.textContent='正在打开项目…';
 try{await nav('home')}catch(e){
   if(!token) return;
   selectedProject='';user=null;await nav('home');say(e.message)
 }
}
let token='', user, current='', generation=0, timer, setup=false;
function say(text){
  const box=dialog.open?dialog.querySelector('.error'):$('#msg');
  box.textContent=displayTerm(text);clearTimeout(timer);timer=setTimeout(()=>box.textContent='',5000);
}
async function api(path,data,blob=false,localOnly=false,retry=2,signal,background=false){
  const done=typeof foregroundRead==='function'&&!background&&foregroundRead(path,!!data);
  try{return await requestApi(path,data,blob,localOnly,retry,signal,background)}
  finally{if(done)done()}
}
async function requestApi(path,data,blob,localOnly,retry,signal,background){
  const start=token,scope=authEpoch,project=selectedProject;
  const res=await fetch(deskPrefix+'/api/'+path,{signal,priority:background?'low':'auto',headers:{...projectHeaders(),...(localOnly?{'X-Desk-Local-Minutes':'1'}:{}),Authorization:'Bearer '+token,...(data instanceof FormData?{}:{'Content-Type':'application/json'})},method:data?'POST':'GET',body:data instanceof FormData?data:data?JSON.stringify(data):undefined,cache:'no-store',credentials:'same-origin'});
  if(start!==token||scope!==authEpoch) throw Error('会话已变化');
  if((res.status===401||res.status===403)&&project===selectedProject&&typeof clearIdleReads==='function')clearIdleReads();
  const safeReplay=['upload','login','admin/login'].includes(path)&&res.headers.get('X-Desk-Retry')==='lock-rollback';
  if((!data||safeReplay)&&!blob&&retry>0&&res.status===503&&res.headers.get('Retry-After')==='1'){
    await new Promise(resolve=>setTimeout(resolve,retry===2?1000:2000));
    if(start!==token||scope!==authEpoch||project!==selectedProject)throw Error('会话已变化');
    signal?.throwIfAborted();
    return requestApi(path,data,blob,localOnly,retry-1,signal,background)
  }
  if(res.status===401&&token)signIn();
  if(!res.ok)throw Error((await res.json()).error);
  return blob?res:res.json();
}
const button=(text,action,cls='',id='')=>'<button type="button" class="'+cls+'" data-action="'+action+'" data-id="'+esc(id)+'">'+esc(text)+'</button>';
function uiIcon(name,size=16){
  return '<svg class="uiIcon" aria-hidden="true" width="'+size+'" height="'+size+'" viewBox="0 0 24 24"><use href="#i-'+esc(name)+'"/></svg>';
}
function iconButton(icon,text,action,cls='',id=''){
  return '<button type="button" class="'+cls+'" data-action="'+action+'" data-id="'+esc(id)+'">'+uiIcon(icon)+esc(text)+'</button>';
}
const input=(name,label,type='text',props='required')=>'<label>'+label+'<input name="'+name+'" type="'+type+'" '+props+'></label>';
const pass=input('password','新密码 · 至少 12 个字符','password','required minlength="12" maxlength="128" autocomplete="new-password"');
const account=input('login','账号','text','required pattern="[a-z][a-z0-9_]{2,31}" autocomplete="username" placeholder="3 至 32 位小写字母、数字或下划线"');
const deskPrefix=location.pathname.match(/^\/(workbench|project-desk)(?:\/|$)/)?.[0].replace(/\/$/,'')||'';
const themedLogin=location.origin+deskPrefix==='https://localhost:19200/project-desk'||
  location.origin+deskPrefix==='https://8.160.173.196/workbench';
const entry=location.pathname.slice(deskPrefix.length);
const adminEntry=entry==='/admin',passwordEntry=adminEntry||entry==='/local';
let authEpoch=0;
function resetView(){
  clearIdleReads();
  navigationRequest?.abort();
  unmountPerson?.();unmountPerson=null;
  selectedProject='';catalog=null;revealTrials=false;
  filters.clear();claimDrafts.clear();reviewRows=[];checkSearch='';checkFilter='全部';authEpoch++;clearTimeout(cloudTimer);clearTimeout(timer);$('#msg').textContent='';
  if(typeof clearPractice==='function')clearPractice();
  govData=null;govPage=0;govMode='申报';govQ='';centerSearch=centerState='';centerPage=0;centerMode='申报核对';centerData=null;
  generation++;traced=null;ledger=null;token='';items=[];user=null;current='';dialog.close();dialog.innerHTML='';
}
function signIn(first=false){
  resetView();
  if(!passwordEntry){
    history.replaceState(null,'',deskPrefix+'/signed-out');
    cloudNotice('已退出工作台','请重新登录。','再次登录');
    return;
  }
  setup=first&&adminEntry;
  const title=setup?'启用本地管理员':adminEntry?'本地管理员登录':'本地账号登录';
  document.title=title+' · 中融信托';
  app.innerHTML='<form class="login card" data-form="login"><small>中融信托　/　项目工作台</small><h1>'+title+'</h1>'+
    (setup?'<p>使用本机生成的一次性设置码，为 admin 设置独立密码。</p>'+input('code','首次设置码','password','required autocomplete="off"')+pass:
      '<p>'+(adminEntry?'仅供本地管理员使用，请输入独立的管理密码。':'仅供已分配本地账号的成员及访客使用。')+'</p>'+
      (adminEntry?input('login','管理员账号','text','required value="admin" autocomplete="username"'):account)+input('password','密码','password','required autocomplete="current-password"'))+
    '<button class="primary">'+(setup?'启用管理员账号':'登录')+'</button>'+
    (adminEntry?button(setup?'返回登录':'首次使用 · 启用管理员','toggle','link'):'')+
    '<div class="authLinks"><a href="'+deskPrefix+'/">重新登录</a></div></form>';
}
function cloudNotice(title,message,retry='重新登录'){
  document.title=title+' · 中融信托';
  app.innerHTML='<section class="login card" aria-live="polite"><small>中融信托　/　项目工作台</small><h1>'+esc(title)+'</h1><p>'+esc(displayTerm(message))+'</p>'+
    (retry?button(retry,'loginCloud','primary'):'')+
    (retry&&themedLogin?button('忘记密码','teamRecover','link'):'')+
    (themedLogin?'':'<div class="authLinks"><a href="'+deskPrefix+'/local">本地成员登录</a></div>')+'</section>';
}
function releaseSession(){
  if(!token)return;
  fetch(deskPrefix+'/api/logout',{method:'POST',headers:{Authorization:'Bearer '+token,'Content-Type':'application/json'},body:'{}',keepalive:true,credentials:'same-origin'}).catch(()=>{});
}
async function explicitLogout(confirmed=null){
  if(signingOut)return;
  signingOut=true;
  navigationRequest?.abort();
  const isCloud=user?.cloud===true;
  try{
    if(isCloud)sessionStorage.setItem('zr-reauth','1');
    const result=confirmed||await api('logout',{cloud:isCloud});
    if(isCloud){
      // The cloud web client has its own OIDC ID token when the cloud UI was opened.
      const storageKey='oc_oAuth.user:'+location.origin+':web';
      let hint;
      try{hint=JSON.parse(localStorage.getItem(storageKey)||'null')?.id_token}catch(e){}
      localStorage.removeItem(storageKey);
      if(result.redirect){
        const target=typeof hint==='string'&&hint.length<=16384&&/^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$/.test(hint)
          ?location.origin+'/signin/v1/identifier/_/endsession?'+new URLSearchParams({id_token_hint:hint,post_logout_redirect_uri:location.origin+'/'})
          :result.redirect;
        if(new URL(target,location.href).origin!==location.origin){resetView();location.replace(target);return}
        signIn();cloudNotice('正在退出','请稍候。','');
        const reply=await fetch(target,{credentials:'same-origin',redirect:'follow',cache:'no-store',signal:AbortSignal.timeout(10000)});
        if(!reply.ok)throw Error('云盘注销未确认');
        if(themedLogin)return enterCloud();
        cloudNotice('已退出','请重新登录。','再次登录');return
      }
      signIn();cloudNotice('已退出工作台','退出尚未确认，请关闭浏览器后重试。','再次登录');return;
    }
    signIn();
  }catch(e){signIn();if(isCloud)cloudNotice('已退出工作台','退出尚未确认，请关闭浏览器后重试。','再次登录')}
  finally{signingOut=false}
}
async function enterCloud(){
  const stamp=++authEpoch;
  cloudNotice('项目工作台','正在连接…','');
  try{
    const res=await fetch(deskPrefix+'/api/opencloud/ready',{cache:'no-store',credentials:'omit',signal:AbortSignal.timeout(8000)});
    const ready=res.ok&&(await res.json()).ready===true;
    if(stamp!==authEpoch)return;
    if(ready){location.replace(deskPrefix+'/oidc/start?parallel=1'+(sessionStorage.getItem('zr-reauth')==='1'?'&reauth=1':''));return}
    cloudNotice('暂时无法登录','项目服务暂时不可用，请稍后重试。','重试');
  }catch(e){
    if(stamp===authEpoch)cloudNotice('工作台连接中断','请检查网络后重试。','重试');
  }
}
const views={
  home:['工作概览','申报金额以原件为准，差异需逐笔核实。'],
  tasks:['项目跟进','预置任务尚未核实。新建任务时可指定经办人和期限，完成时须记录结果。','title 事项|assignee 经办|status 状态|due 到期日|outcome 办理结果|minutes 工时（分）|rev 版本'],
  files:['项目资料','批注绑定文件版本，项目内部可见。点击文件名称可查看版本和归档记录。','title 文件标题|state 归档状态|category 归档目录|edition 版次|ocr 已识别|citations 引证|notes 批注|batch 来源'],
  evidence:['证据索引','定位信息保留原件版本。请结合原文复核。','title 原件|edition 版次|locator 定位|target 对应事项|target_rev 关联修订|rev 当前修订|purpose 用途|status 核验'],
  checks:['申报核对','按原件重读，核算结果不修改申报原值。'],
  claims:['债权申报','按说明书保留原序号和费用原文。金额单位为元。','seq 序号|label 产品|amount 申报金额|principal 本金|interest 利息|fee_raw 费用原文|line_delta 行差额'],
  calcs:['计算底稿','两份参考表并列，空序号保持空白。','seq 申报行|source_seq 来源序号|cell 位置|start 起息日|cutoff 截止日|days 天数|rate 年率|rounded 利息（元）|match_state 对应状态'],
  trace:['资金穿透','按当前产品和合同核对资金去向'],
  contracts:['合同与份额','按合同核对取得日期和份额变动。尚未复核入账的合同不显示申报行。','seq 申报行|raw_label 期类|number 合同号|acquired 取得日|price 金额（元）|opening 期初份额|change 变动|closing 期末份额|status 核验'],
  payments:['资金核对','付款影像仅反映去账。候选匹配和用途冲突均未确认为到账。','day 交易时间|memo 用途原文|amount 付款额（元）|stage 阶段|number 候选合同|portion 匹配额|status 匹配状态|reason 依据'],
  holdings:['产品投向','披露数据属于计划整体，未分摊到本户。','name 信托计划|start 期初|end 期末|as_of 文内时点|status 核验|category 类别|amount 金额（元）|percent 比例（%）'],
  runs:['调查记录','仅保留历史检索。缺失的取回数量保持空白。','day 检索时间|provider 渠道|terms 查询词|status 运行状态|new_count 新增|fetched 取回|total 来源总数|coverage 覆盖情况'],
  shares:['脱敏共享','仅在本机查阅。撤销或过期后不能再次打开，已经复制的内容无法收回。','title 来源|edition 版次|recipient 接收账号|expires 有效期至|status 状态'],
  procedure:['程序办理','回执、反馈与到账'],
  board:['交付材料','内部核对'],
  govern:['金额核对','证据与口径'],
  center:['资料核验','复核中心'],
  cloud:['云盘资料','检查新增案卷和版本记录。','path 云盘路径|rev 版次|match 本地原卷'],
  accounts:['团队管理','项目成员可以办理和复核他人的事项。全卷只读成员可查看全部项目资料。']
};
// Original project navigation. Detail views use the same business entry and permissions.
const projectGroups=[
 ['日常工作',[['home','工作概览','layout-dashboard'],['claims','项目台账','book-open'],['tasks','项目跟进','list-checks'],['files','项目资料','folder-closed']]],
 ['资产与资金',[['trace','产品投向追踪','network'],['disposal','资产处置','layers'],['valuation','资产估值','chart-no-axes-combined']]],
 ['债权与法务',[['checks','债权申报','files'],['procedure','法律行动','scale'],['opinion','初步法律判断','notebook-pen'],['review','审查与复核','clipboard-check']]]
];
const sections={
 claims:[['claims','申报明细'],['board','交付材料']],
 tasks:[['tasks','任务'],['log','办理记录']],
 files:[['files','全部资料'],['cloud','云盘资料'],['center','资料核验'],['evidence','证据索引'],['shares','脱敏共享']],
 trace:[['trace','资金穿透'],['contracts','合同与份额'],['payments','资金核对'],['holdings','披露明细'],['runs','调查记录']],
 checks:[['checks','逐笔核对'],['govern','金额核对'],['calcs','计算底稿'],['filing','递交与回执']]
};
const sectionOf=key=>user.level==='guest'?'shares':Object.keys(sections).find(root=>sections[root].some(([id])=>id===key))||key;
const canVisit=key=>{
 if(user.independent&&key==='cloud')return false;
 if(user.level==='guest')return key==='shares';
 if(key==='accounts'||key==='shares')return user.level==='admin'||user.teamOwner===true;
 if(['board','log','cloud','center','govern','filing','disposal','valuation','procedure','opinion','review'].includes(key))return canReadFile();
 return Object.hasOwn(views,key);
};
