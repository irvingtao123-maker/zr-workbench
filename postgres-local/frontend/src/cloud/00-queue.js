'use strict';
// Cloud evidence must never be rendered from a former user's permission snapshot.
function cloudAnalysisLabel(policy){
 return displayTerm(({'本地处理':'仅在本机核对','等待脱敏判读':'等待分析','无金额':'未发现金额'})[policy]||policy||'—');
}
function refreshDrive(access){
 if(!user)return;
 user.cloudBound=!!user.cloud&&!user.independent&&access?.cloudBound===true;
 user.cloudRoot=user.cloudBound?access.cloudRoot:null;
}
function projectBound(){
 return !!user?.cloud&&user.cloudBound===true&&!user.independent&&location.protocol==='https:';
}
function projectLink(){
 const id=user?.cloudRoot;
 if(!projectBound()||typeof id!=='string'||id.length>512||!/^[A-Za-z0-9_$:.~-]+(?:![A-Za-z0-9_$:.~-]+)?$/.test(id)||id.split('!').some(s=>['.','..'].includes(s)))return '';
 return '/f/'+encodeURIComponent(id);
}
function cloudQueue(tasks){
 const projectUrl=projectLink();
 const rows=tasks;
 const number=tasks.reduce((sum,j)=>sum+(j.summary.count||0),0);
 return '<section class="card cloudQueue"><div class="row"><h2>云盘新增案卷</h2>'+
  (projectUrl?'<a href="'+projectUrl+'" target="_blank" rel="noreferrer noopener">打开项目云盘 ↗</a>':'')+'</div>'+
  (rows.length?'<p><b>'+rows.length+' 份 · '+number+' 条金额线索</b>　仅列当前版本。申报行优先显示人工意见，未核验的金额显示系统提示。处理意见不改变申报合计。</p>'+
  '<div class="row listTools"><input type="search" aria-label="搜索新增案卷" id="ocFind" placeholder="文件、文种或 #申报序号">'+
  '<select aria-label="筛选新增案卷" id="ocStatus"><option value="">全部进度</option><option value="action">需处理或重试</option><option value="matched">有关联线索</option><option value="remaining">尚有未填意见的金额</option><option value="pending">待律师复核</option><option value="returned">待补证或已退回</option><option value="done">已完成识别</option></select></div>'+
  '<div id="ocFound"></div>':
  '<p class="muted">暂无可见的新增案卷。上传到已绑定的项目目录后，处理进度会在这里显示。</p>')+'</section>';
}
const cloudClaimLines=j=>j.effective??j.summary.possible??[];
function bindCloudQueue(jobs){
 const search=$('#ocFind'),filter=$('#ocStatus');
 if(!search||!filter)return;
 const last=filters.get('cloudQueue')||{};
 search.value=last.q||'';filter.value=last.state||'';
 const draw=()=>{
   filters.set('cloudQueue',{q:search.value,state:filter.value});
   const q=search.value.trim().toLowerCase(),s=filter.value;
   const found=jobs.filter(j=>{
     const lines=cloudClaimLines(j);
     if(s==='action'&&!['待重试','需处理'].includes(j.state)||s==='done'&&j.state!=='已完成'||
        s==='matched'&&!lines.length||s==='remaining'&&!(j.summary.count>j.assessed)||
        s==='pending'&&!j.pending||s==='returned'&&!j.returned)return false;
     return /^#\d+$/.test(q)?lines.some(n=>String(n)===q.slice(1)):
       includesValue([j.path,j.summary.category,j.state].join(' '),q);
   }).map(j=>({...j,title:j.path,stageLabel:j.state==='已完成'?'已完成识别':displayTerm(j.stage+' · '+j.state),
     role:j.summary.category||'待识别',count:j.summary.count??'—',policy:cloudAnalysisLabel(j.summary.policy),
     match:cloudClaimLines(j).map(n=>'#'+n).join(' / ')||'—',
     progress:[j.pending?'待复核 '+j.pending:'',j.returned?'补证或退回 '+j.returned:'',
       j.assessed>j.pending+j.returned?'已复核 '+(j.assessed-j.pending-j.returned):''].filter(Boolean).join(' · ')||'—',
     note:displayTerm(j.detail||j.summary.issues?.join(' · ')||'')}));
   $('#ocFound').innerHTML=found.length?table('title 文件|stageLabel 进度|count 金额线索|assessed 已填意见|progress 人工核验|match 相关申报行|role 文种|rev 版本|policy 分析情况|note 提示',found,j=>
     button('查看结果','ocOpen','link',j.id)+(['待重试','需处理'].includes(j.state)&&j.editable&&canEdit()?button('重试','ocRetry','link',j.id):'')):'<p class="empty">未找到符合条件的新增案卷。</p>';
 };
 search.oninput=filter.onchange=draw;draw();
}
function cloudReviewMode(last){
 return (user.level==='lawyer'||user.teamWork===true)&&!!last&&last.actor!==user.login&&['建议关联','待补证','建议排除'].includes(last.decision);
}
function cloudMayAct(last){
 return cloudReviewMode(last)||canEdit()&&(!last||['复核退回','待补证'].includes(last.decision));
}
function cloudPoint(a,doc){
 const id=doc.id+'/'+a.idx, d=a.match, review=a.review,last=a.reviews[0];
 const price=a.amount==null?'待核 · '+a.raw+' '+a.unit:money(a.amount)+' 元';
 const purpose=d.word==='暂合计'?'暂合计':(['资金占用费','保全限额','实际冻结金额'].includes(d.tag)?d.tag:'');
 const active=last?(['建议关联','复核通过'].includes(last.decision)&&last.seq?[last.seq]:[]):d.lines;
 const lines=active.map(n=>button('申报 #'+n,'ocGovern','link','L'+n)).join('');
 const hasRole=cloudMayAct(last);
 return '<article class="cloudPoint" data-idx="'+a.idx+'"><div class="row"><strong>'+
   button(price,'ocLocate','link',id)+'</strong><span>'+esc(purpose||a.kind)+' · '+esc(purpose?'非收付凭证':a.direction)+'</span><span class="badge">'+esc(last?.decision||(a.previous.length?'需重核':'待核验'))+'</span></div>'+
  '<div class="muted">'+esc(displayTerm(a.where))+' · '+esc(displayTerm(a.mode))+' · '+esc(a.role)+'</div>'+
  '<p class="cloudQuote">'+esc(a.before)+'<mark tabindex="-1">'+esc(a.raw)+'</mark>'+esc(a.after)+'</p>'+
  '<p><b>系统提示　'+esc(d.status)+'</b>　'+esc(d.plans.join('、')||'产品未确定')+'　'+esc(d.basis||'')+'</p>'+
  (last?'<p>核验意见　'+esc(last.decision)+'　'+(lines||'暂无关联申报')+'</p>':lines)+
  (d.same.length?'<small>同值申报字段　'+esc(d.same.join('、'))+'</small>':'')+
  (a.checks.length?'<p class="warn">'+esc(displayTerm(a.checks.join(' · ')))+'</p>':'')+
  (review?'<p>核查建议　'+esc([review.kind,review.link,review.next,review.risk].join(' · '))+'</p>':'')+
  '<div class="row">'+button('查同产品同金额','ocPeers','',id)+
   (doc.editable&&hasRole?button(cloudReviewMode(last)?'复核':'填写处理意见','ocEdit','',id):'')+'</div>'+
  '<div class="cloudRelated"></div>'+
  (last?'<details><summary>核验记录 · '+a.reviews.length+' 条</summary>'+a.reviews.map(x=>
    '<p>'+esc(x.time)+'　'+esc(displayTerm(x.actor))+'　'+esc(x.decision)+(x.seq?'　#'+x.seq:'')+'<br>'+esc(x.reason)+'</p>').join('')+'</details>':'')+
  (a.previous.length?'<details class="ocPrevious"><summary>同版历史意见 · '+a.previous.length+' 条</summary><p>文件改名、恢复或权限变动后，请核对本次识别结果。历史意见只供查阅。</p>'+a.previous.map(x=>
    '<p>'+esc(x.time)+'　'+esc(displayTerm(x.actor))+'　'+esc(x.decision)+(x.seq?'　#'+x.seq:'')+'<br>'+esc(x.reason)+'</p>').join('')+'</details>':'')+
  '<div class="cloudMedia"></div></article>';
}
