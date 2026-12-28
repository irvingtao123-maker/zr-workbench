import {readFileSync} from 'node:fs';
import {runInNewContext} from 'node:vm';
import {test} from 'node:test';
import assert from 'node:assert/strict';

const read = filename => readFileSync(new URL('../src/desk/'+filename+'.js', import.meta.url),'utf8');
const session=read('00-session'),milestones=read('02-milestones'),follow=read('04-follow');
test('refresh restores only the selected contract, inner scroll and open lists, never file menus',()=>{
  const summary=(number,text='证据明细')=>({
    textContent:text,closest:()=>number?{dataset:{originNumber:number}}:null,
    parentElement:{matches:()=>false,open:false}
  });
  const same=summary('A'),other=summary('B'),list=summary(null,'试算规则');
  const selectors=[];
  let restored;
  const ctx={setInterval(){},document:{querySelectorAll:s=>{
    selectors.push(s);
    return s.includes('[open]')?[summary('A'),summary(null,'试算规则')]:[other,same,list];
  }},$:s=>s==='.checkOrigin>.scroll'?{scrollTop:450,scrollTo:(x,y)=>{restored=y}}:null};
  runInNewContext(read('14-live')+'\nkeepReadingPosition()()',ctx);
  assert.deepEqual([same,other,list].map(s=>s.parentElement.open),[true,false,true]);
  assert.ok(selectors.every(s=>s.includes(':not(.fileExtra)')));
  assert.equal(restored,450);
});
test('overview distinguishes draft principal from filed totals and preserves role-specific progress actions',()=>{
  const html=[
    session.slice(session.indexOf('const esc='),session.indexOf('const roles=')),
    session.slice(session.indexOf('const button='),session.indexOf('const input=')),
    read('01-navigation'),milestones,'overview(h)'
  ].join('\n');
  const h={stats:{total:'6789.01',lines:0,docs:7,pending:1},drafts:{n:2,principal:'12345.60'},
    progress:{},issues:[],milestones:[{id:'M21',name:'原件建档',phase:'s2',tasks:[],updates:[]}],
    project:{phase:'s2',stage:'preparation',registered:true},events:[]};
  const render=level=>runInNewContext(html,{user:{level},activeTask:()=>false,h});
  const draft=render('operator');
  assert.match(draft,/原件本金小计.*12,345\.60.*申报草稿（待核）/);
  assert.doesNotMatch(draft,/申报明细合计/);
  assert.match(draft,/data-phase="s2"[^>]*aria-current="step"/);
  assert.equal((draft.match(/aria-current="step"/g)||[]).length,1);
  assert.match(draft,/id="msEdit"/);
  h.project.advice={phase:'s3',stage:'preparation',reason:'已核对<原件>',change:true};
  assert.match(render('operator'),/已核对&lt;原件&gt;.*msSuggest.*资产核查与处置/);
  assert.doesNotMatch(render('reader'),/msSuggest|已核对/);
  h.stats.lines=3;
  const filed=render('lawyer');
  assert.match(filed,/申报明细合计.*6,789\.01.*申报记录/);
  assert.doesNotMatch(filed,/原件本金小计|msEdit/);
  assert.match(filed,/id="msHistory"/);
  assert.doesNotMatch(render('reader'),/msHistory|msEdit/);
});

test('the first refresh sees a commit made before the first polling interval',async()=>{
  const visits=[];
  const ctx={navigationCount:0,token:'t',user:{independent:true},catalog:{},selectedProject:'p',generation:1,
    current:'checks',document:{querySelectorAll:()=>[]},window:{scrollTo(){}},dialog:{open:false},
    $:()=>null,api:async()=>({rev:'12'}),nav:async key=>{ctx.generation++;visits.push(key)},setInterval(){},say:assert.fail};
  runInNewContext(read('14-live')+"\nliveRevision='11';liveProject='p';",ctx);
  await ctx.pollBusiness();await ctx.pollBusiness();
  assert.deepEqual(visits,['checks']);
  ctx.api=async()=>{ctx.generation++;ctx.selectedProject='q';return {rev:'13'}};
  await ctx.pollBusiness();
  assert.deepEqual(visits,['checks']);
});
const source=[
  session.slice(session.indexOf('const esc='),session.indexOf('const roles=')),
  session.slice(session.indexOf('const button='),session.indexOf('const input=')),
  milestones.slice(0,milestones.indexOf('function nodeList(')),
  milestones.slice(milestones.indexOf('function progressRegistrations('),milestones.indexOf('function progressBrief(')),follow,
].join('\n');

test('a picked applicant stays selected during live refresh and download',async()=>{
  let reload=0,notify=0;
  const ctx={navigationCount:0,token:'t',user:{independent:true},catalog:{},selectedProject:'p',generation:1,
    current:'checks',document:{querySelectorAll:()=>[]},window:{scrollTo(){}},dialog:{open:false},
    esc:String,$:s=>s==='main [data-household]'?{value:'A',options:[{},{}]}:s==='.pageHead'?{insertAdjacentHTML(){notify++}}:null,
    api:async()=>({rev:'12'}),nav:async()=>reload++,setInterval(){},say:assert.fail};
  runInNewContext(read('14-live')+"\nliveRevision='11';liveProject='p';",ctx);
  await ctx.pollBusiness();
  assert.equal(reload,0);assert.equal(notify,1);
});

test('ZR24 reader sees the task without inaccessible source and history buttons',()=>{
  for(const readable of [false,true]){
    const main={},h={items:[{id:'t',title:'核对回单',status:'待办理',file:'f'}],
      milestones:[],events:[],changes:[],registrations:[],schedule:[]};
    const context={h,$:s=>s==='main'?main:{querySelectorAll:()=>[]},filters:new Map(),
      canReadFile:()=>readable,canEdit:()=>false,projectPath:()=>'',pageHead:()=>'',bindProjectPath(){}};
    runInNewContext(source+'\nrenderTasks(h)',context);
    assert.match(main.innerHTML,/核对回单/);
    for(const word of ['bizChanges','查看依据'])assert.equal(main.innerHTML.includes(word),readable);
  }
});

test('filenames are encoded once for HTML text and cannot create markup',()=>{
  const file={title:'A&B<2>.pdf',edition:1,file:'test',kind:'合同',status:'待核'};
  const html=runInNewContext(source+'\nsupplementList([file])',{file});
  assert.match(html,/A&amp;B&lt;2&gt;.pdf/);
  assert.doesNotMatch(html,/&amp;amp;|<2>/);
});

test('meeting dates and unverified items have their own counters and clickable lists',()=>{
  const buttons=[0,1,2].map(i=>({dataset:{workList:String(i)},setAttribute(k,v){this[k]=v}}));
  const main={},feed={},els={'main':main,'#currentWork':{querySelectorAll:()=>buttons},'#currentWork .followFeed':feed};
  const h={items:[{id:'task',status:'预置待核',title:'核实通知'}],
    milestones:[{id:'claim-meeting',updates:[],steps:[],records:[],intake:[]}],
    schedule:[{id:'notice',due:'2025-09-30',title:'会议安排'}],changes:[],registrations:[],events:[]};
  const context={h,$:s=>els[s],filters:new Map(),canEdit:()=>true,canReadFile:()=>true,projectPath:()=>'',pageHead:()=>'',bindProjectPath(){}};
  runInNewContext(source+'\nrenderTasks(h)',context);
  assert.match(main.innerHTML,/当前待办 · 1/);
  assert.match(main.innerHTML,/项目期限 · 1/);
  assert.match(main.innerHTML,/其中待核实 · 1/);
  assert.match(main.innerHTML,/核实通知.*核实并办理/);
  assert.doesNotMatch(main.innerHTML,/会议安排/);
  buttons[1].onclick();
  assert.match(feed.innerHTML,/会议安排/);
  assert.equal(buttons[1]['aria-pressed'],'true');
  buttons[2].onclick();
  assert.match(feed.innerHTML,/核实通知/);
  assert.equal(buttons[1]['aria-pressed'],'false');
  buttons[0].onclick();
  assert.match(feed.innerHTML,/核实通知/);
});

test('follow evidence, closed, waiting and unconfirmed counts agree on every filter',()=>{
  const main={},filters=new Map(),user={login:'case1',level:'operator'};
  const t={id:'a',status:'办理中',feedbackState:'等待',title:'核对收件',assignee:'case1',available:true,
    feedback:['反馈甲'],feedbackFiles:[{file:'x',edition:1,title:'会议记录'},{file:'x'},{file:'y',edition:1,title:'旧依据'}]};
  const h={items:[t,{id:'b',status:'预置待核',title:'核对委托范围'},{id:'c',title:'已办事项',status:'已完成'}],
    milestones:[],events:[],changes:[],registrations:[],schedule:[]};
  const ctx={h,user,displayTerm:n=>n==='case1'?'张律师':n,$:s=>s==='main'?main:{querySelectorAll:()=>[]},filters,canReadFile:()=>true,canEdit:()=>true,
    pageHead:()=>'',projectPath:()=>'',bindProjectPath(){}};
  function render(){runInNewContext(source+'\nrenderTasks(h)',{...ctx});return main.innerHTML}
  const html=render();
  assert.match(html,/张律师（我）/);assert.match(html,/当前待办 · 2/);assert.match(html,/其中待核实 · 1/);assert.match(html,/其他依据 · 1 份/);
  assert.match(html,/等待反馈/);assert.doesNotMatch(html,/已办事项/);
  filters.set('tasks',{range:'我的待办'});
  assert.match(render(),/当前待办 · 1/);assert.doesNotMatch(render(),/核对委托范围/);
  filters.set('tasks',{range:'待分派'});
  assert.match(render(),/其中待核实 · 1/);assert.doesNotMatch(render(),/核对收件/);
  filters.clear();ctx.canReadFile=()=>false;ctx.canEdit=()=>false;
  assert.doesNotMatch(render(),/旧依据|最新依据|反馈甲|bizChanges/);
});

test('clicking an evidence entry selects the exact event and does not scroll to an unrelated item',()=>{
  const visited=[],link={dataset:{followEntry:'wanted'},setAttribute(){},focus(){visited.push('focus')},scrollIntoView(){visited.push('matched')}};
  const history={querySelectorAll:()=>[{dataset:{followEntry:'earlier'}},link],scrollIntoView(){visited.push('top')}};
  const h={items:[],events:[],milestones:[],changes:[],registrations:[],schedule:[]};
  const ctx={h,$:s=>s==='#followHistory'?history:{querySelectorAll:()=>[]},filters:new Map([['tasks',{tab:'log',entry:'wanted'}]]),
    canReadFile:()=>true,canEdit:()=>false,pageHead:()=>'',projectPath:()=>'',bindProjectPath(){}};
  runInNewContext(source+'\nrenderTasks(h)',ctx);
  assert.deepEqual(visited,['focus','matched']);
});

test('a repeated automatic phase stays one line, keeping human entries and changes in sequence',()=>{
  const row={actor:'system_auto',phase:'s2',stage:'preparation',note:'建档'};
  const entries=[row,{...row},{...row,actor:'经办人'},{...row,actor:'经办人'},row,{...row,phase:'s3'}];
  const items=runInNewContext(source+'\nprogressRegistrations(entries)',{entries});
  assert.deepEqual(Array.from(items,x=>x.actor),['system_auto','经办人','经办人','system_auto','system_auto']);
});

test('meeting date beats automatic entry time and both conflicting sources remain accessible',()=>{
  const doc=(file,title)=>({actor:'system_auto',day:'2025-05-01',title,conflict:true,files:[{file,title:file,edition:1}]});
  const h={events:[],project:{note:'待核正式递交',at:'2025-05-12',registered:true},
    milestones:[{id:'M21',progressBasis:[{}],updates:[doc('a','收到回执'),doc('b','未收到回执')]}]};
  const render=()=>runInNewContext(source+'\n'+milestones.slice(milestones.indexOf('function filingEvidence('),milestones.indexOf('function projectPath('))+'\nprogressBrief(h,false)',{h,canReadFile:()=>true});
  const view=render();
  assert.match(view,/2025-05-01.*收到回执；未收到回执（反馈冲突，需核实）/);
  assert.match(view,/查看依据 · 2 份.*data-id="a".*data-id="b"/);
  assert.match(view,/待核正式递交/);
  h.milestones[0].progressBasis=[];
  assert.match(render(),/2025-05-12.*待核正式递交.*2025-05-01/);
});
