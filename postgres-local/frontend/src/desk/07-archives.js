const archiveActions=['history','upload','category','link','preview','readShare','revoke'];
const fileApi=(id,path)=>'files/'+id+'/'+path;
async function archiveAction(a,id,origin){
  if(a==='upload'){
    modal(id?'上传新版本':'上传案卷',a,'<p class="muted">单件上限 50 MiB。支持 PDF、Word、Excel、PPTX、图片、ZIP、UTF-8 文本。超过 32 MiB 或无可读文字时请人工归档。</p><label>选择本机文件<input type="file" name="file" required accept=".pdf,.doc,.docx,.xlsx,.xls,.pptx,.jpg,.jpeg,.png,.zip,.txt"></label>'+(id?'<p>保留原版本、原批注及原引证。新版本需重新核对。</p>':''),id,'上传并分类');return;
  }
  if(a==='history'||a==='category'){
    const stamp=generation;
    const [h,related]=await Promise.all([api(fileApi(id,'history')),
      a==='history'&&canReadFile()?api(fileApi(id,'related')):null]);
    if(stamp!==generation)return;
    const r=h.versions.find(v=>v.file===id),c=r.classification||{};
    const candidates=(c.candidates||[]).map(k=>h.names[k]).join('、');
    const info='<p><b>'+esc(r.filename)+'</b> · 第 '+r.edition+' 版</p><details><summary>查看文件校验值</summary><small>'+esc(r.sha256)+'</small></details><article>'+esc(displayTerm(c.reason))+'<small>候选目录　'+esc(candidates||'暂无')+'</small>'+esc(c.excerpt||'')+'</article>';
    if(a==='category'){
      modal('确认归档目录',a,info+'<input type="hidden" name="revision" value="'+h.changes.length+'"><label>归档目录<select name="code" required><option value="">请选择</option>'+Object.entries(h.names).sort().map(([k,n])=>'<option value="'+esc(k)+'">'+esc(k+'　'+n)+'</option>').join('')+'</select></label>',id,'确认归档');return;
    }
    const latest=h.versions[0].file===id;
    const controls=latest?(
      (canReadFile()?button('核对本版文字与金额','centerFile','link',id):'')+
      (canEdit()?button('人工归档','category','',id)+button('关联证据','link','',id)+
       button('建立跟进任务','newFromFile','link',id)+button('上传新版本','upload','',id):'')+
      (user.level==='admin'?button('脱敏预览','preview','primary',id):'')):
      '<p class="note">正在查阅历史版本。旧版引证和批注保留在原版，请核对现版后再操作。'+button('查看现版','history','link',h.versions[0].file)+'</p>';
    const refs=[...(related?.tasks||[]).map(t=>button(t.title,'bizTask','link',t.id)+(t.cited?' · 原始引证':'')+' · '+esc(t.status)),
       ...(related?.progress||[]).map(t=>button(t.title,'followEntry','link',t.id)+' · 跟进记录 · '+esc(t.kind)+' · '+esc(t.day)),
       ...(related?.actions||[]).map(t=>button(t.title,'openSchedule','link',t.id)+' · '+esc(t.kind)+' · '+esc(t.state)+' · '+esc(t.locator)),
       ...(related?.materials||[]).map(t=>button(t.title,'openSchedule','link',t.id)+' · 事项'+esc(t.state)+' · 辅助材料 · '+esc(t.purpose)+' · '+esc(t.locator)+(t.newer?' · 已换版待核':''))];
    const follow=refs.length?'<h3>本版关联的跟进与办理</h3>'+refs.map(s=>'<article>'+s+'</article>').join(''):'';
    const reference=l=>{
      const seq=archiveClaimSeq(l.target);
      return seq?button('核对第 '+seq+' 笔','openClaim','link',seq):'';
    };
    modal('版本与归档','',info+'<div class="row">'+controls+'</div><h3>版本记录</h3>'+h.versions.map(v=>'<article>第 '+v.edition+' 版　'+esc(v.filename)+'<small>'+esc(v.created)+' · '+v.citations+' 条引证</small>'+(id===v.file?'当前查看':button('查看该版','history','link',v.file))+button('批注','notes','link',v.file)+(canReadFile()?button('下载','download','link',v.file):'')+'</article>').join('')+
      '<h3>本版人工归档记录</h3>'+h.changes.map(x=>'<article>'+esc(h.names[x.code])+' · '+esc(displayTerm(x.author))+' · '+esc(x.at)+'</article>').join('')+
      follow+'<h3>本版证据关联</h3>'+table('target 事项|locator 定位|purpose 用途',h.links,canReadFile()&&h.links.some(l=>archiveClaimSeq(l.target))?reference:null),id,'');return;
  }
  if(a==='link'){
    const form=dialog.querySelector('form'),version=generation;
    const h=await api('targets');
    if(!form?.isConnected||!dialog.open||version!==generation)return;
    const source=origin?.source||(form.dataset.id===id?form.querySelector('p b')?.textContent:'');
    modal('关联本版证据',a,(source?'<p>'+esc(source)+'</p>':'')+
      '<label>筛选业务记录<input id="archiveTarget" type="search" placeholder="输入 #23、合同号、任务或付款用途"></label>'+
      '<label>业务记录<select name="target" required>'+archiveTargetOptions(h.items,'')+'</select></label>'+
      input('locator','定位 · 页码、段落或单元格','text','required maxlength="160"')+
      '<label>凭证类别<select name="proofKind"><option value="">其他</option>'+['合同','付款','份额','费用','受让'].map(x=>'<option>'+x+'</option>').join('')+'</select></label>'+
      input('purpose','证明事项','text','required maxlength="240"')+'<small>按当前版本登记，换版后保留原引证。</small>',id,'登记引证');
    $('#archiveTarget').oninput=e=>{
      dialog.querySelector('[name=target]').innerHTML=archiveTargetOptions(h.items,e.target.value);
    };
    if(origin){
      dialog.querySelector('[name=locator]').value=origin.locator;
      if(origin.seq){
        $('#archiveTarget').value='#'+origin.seq;
        $('#archiveTarget').dispatchEvent(new Event('input'));
      }
    }
    dialog.querySelector('[name=proofKind]').onchange=e=>{
      const field=dialog.querySelector('[name=purpose]');
      field.maxLength=240-(e.target.value?e.target.value.length+2:0);
    };
    return;
  }
  if(a==='preview'){
    const h=await api(fileApi(id,'preview'));
    const extra=h.guests.length?'<label>接收访客<select name="guest" required><option value="">请选择账号</option>'+h.guests.map(x=>'<option>'+esc(x.login)+'</option>').join('')+'</select></label><label>有效期<select name="days"><option value="1">1 天</option><option value="7">7 天</option><option value="30">30 天</option></select></label><label><input type="checkbox" name="confirmed" required>我已逐段核对内容和接收人，并确认有权共享</label>':'<p>请在账号与权限中创建并启用共享访客。</p>';
    modal('脱敏文字副本',a,'<p class="note">仅分享下方文字，不含附件。自动遮盖可能遗漏姓名、地址和交易信息，请逐段删改。'+esc(displayTerm(h.warnings.join(' ')))+'</p><label>待共享文字<textarea rows="11" name="text" required maxlength="80000">'+esc(h.text)+'</textarea></label>'+extra,id,h.guests.length?'送交律师审稿':'');return;
  }
  if(a==='readShare'){
    const h=await api('shares/'+id);
    modal('脱敏文字副本','', '<article>'+esc(h.text)+'</article>',id,'');
    if(user.level==='guest'){
      const timer=setInterval(async()=>{
        try{
          const fresh=await api('shares');
          if(!fresh.items.some(x=>x.id===id)){dialog.close();await nav('shares');say('副本已失效')}
        }catch{dialog.close()}
      },15000);
      dialog.addEventListener('close',()=>{clearInterval(timer);dialog.innerHTML=''},{once:true});
    }
    return;
  }
  if(a==='revoke')modal('撤销访问',a,'<p>撤销后访客不能再次打开此副本。</p>',id,'确认撤销');
}
async function archiveSave(f,a,id,d){
  if(a==='upload'){
    if(!d.file.size||d.file.size>52428800)throw Error('请选择不超过 50 MiB 的非空文件');
    const data=new FormData(f);if(id)data.append('prior',id);
    const h=await api('upload',data);id=h.file;
  }
  if(a==='category')await api(fileApi(id,'category'),{...d,revision:Number(d.revision)});
  if(a==='link'){
    if(!d.locator.trim()||!d.purpose.trim())throw Error('请填写原件位置和证明事项');
    const purpose=(d.proofKind?'【'+d.proofKind+'】':'')+d.purpose.trim();
    if(purpose.length>240)throw Error('类别和证明事项合计最多 240 个字');
    await api(fileApi(id,'link'),{...d,locator:d.locator.trim(),purpose,rev:Number(f.elements.target.selectedOptions[0].dataset.rev)});
  }
  if(a==='preview')await api(fileApi(id,'share'),{...d,days:Number(d.days),confirmed:d.confirmed==='on'});
  if(a==='revoke')await api('shares/'+id+'/revoke',{});
  dialog.close();dialog.innerHTML='';
  if(a==='preview'){await nav('board');say('已送审。请在交付材料中查看审批进度。');return}
  if(a==='revoke'){await nav('shares');say('已撤销');return}
  await nav(current);await archiveAction('history',id);
}
