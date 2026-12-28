async function openCloudJob(id,offset=0,focus){
 const version=generation;
 const doc=await api('cloud/input/'+id+'?offset='+offset);
 if(!user||generation!==version||current!=='cloud')return;
 const s=doc.summary;
 const controls=(offset>0?button('前 40 条','ocPage','',id+'/'+(offset-40)):'')+
  (offset+40<s.count?button('后 40 条','ocPage','',id+'/'+(offset+40)):'');
 let body='<div class="cloudDoc" data-uid="'+doc.id+'"><h3>'+esc(doc.path)+'</h3>'+
  '<div class="row"><b>第 '+doc.rev+' 版 · '+esc(doc.state)+'</b>'+button('下载现版原件','ocDownload','',id)+button('刷新结果','ocPage','',id+'/'+offset)+'</div>'+
  '<p>'+esc(s.category||'待识别')+'　'+esc(cloudAnalysisLabel(s.policy||doc.stage))+(s.ocrPages?'　已识别扫描件 '+s.ocrPages+' 页':'')+'</p>'+
  (user.cloud&&(user.level==='operator'||user.teamWork===true)&&doc.editable?'<div data-archive-panel aria-live="polite"></div>':'')+
  '<details><summary>文件校验值</summary><small>'+esc(doc.sha)+'</small></details>'+
  (doc.detail?'<p class="note">'+esc(displayTerm(doc.detail))+'</p>':'')+
  (s.issues?.length?scanWarnings(s.issues,doc.geometry,id,true):'<p class="note">请核实产品、主体、币种和收付方向，金额相同只能作为线索。</p>')+
  (doc.sample.length?'<details><summary>查看文首与原文位置</summary>'+doc.sample.map(p=>'<p><b>'+esc(displayTerm(p.loc))+'</b>　'+esc(p.text)+'</p>').join('')+'</details>':'')+
  '<div class="row"><h3>金额核验 · '+(s.count||0)+' 条</h3>'+(s.count?'<small>点金额查看原件位置</small>':'')+controls+'</div>'+
  (!doc.editable?'<p class="note">当前云盘权限只允许查看。</p>':'')+
  (s.reused?'<p>同一版本已有 '+s.reused+' 条核查建议。</p>':'')+
  doc.items.map(a=>cloudPoint(a,doc)).join('')+controls+'</div>';
 if(dialog.open)dialog.close();
 modal('云盘案卷核验','',body,'','');
 const panel=dialog.querySelector('[data-archive-panel]');
 if(panel){
   const path='cloud/input/'+id+'/archive';
   const dispose=DeskArchive.mount(panel,{rev:doc.rev,sha:doc.sha},{
      read:()=>api(path),
      send:body=>{
        if(!panel.isConnected||!dialog.open||generation!==version)throw Error('请重新打开该文件。');
        return api(path,body);
      }
   });
   function dismiss(){
     if(dialog.open&&panel.isConnected)return;
     dialog.removeEventListener('close',dismiss);
     dispose();
   }
   dialog.addEventListener('close',dismiss);
 }
 dialog.scrollTop=0;
 if(focus!=null)dialog.querySelector('[data-idx="'+focus+'"]')?.scrollIntoView({block:'center'});
}
