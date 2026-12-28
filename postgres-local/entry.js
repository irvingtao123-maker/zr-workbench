// Native sign-in. OpenCloud owns both inputs, submission, validation and the OIDC flow.
(() => {
  const params = new URLSearchParams(location.search);
  const target = new Map([
    ['https://localhost:19200', ['zr-local-pg', '/project-desk']],
    ['https://8.160.173.196', ['zr-phase6-pg', '/workbench']]
  ]).get(location.origin);
  if (!target || params.get('client_id') !== target[0] ||
      params.get('redirect_uri') !== location.origin + target[1] + '/oidc/callback') return;
  const state = params.get('state');
  if (/^[a-f0-9]{24}\.[A-Za-z0-9_-]{43}$/.test(state)) {
    let last = 0, pending;
    function renew() {
      if (!pending) pending = fetch(target[1]+'/oidc/renew', {
        method:'POST', credentials:'same-origin', cache:'no-store', redirect:'error',
        headers:{'X-Desk-Login':state}, signal:AbortSignal.timeout(8000)
      }).then(r => {
        if (r.status===204) last=Date.now();
        return r.status;
      }).catch(()=>0).finally(()=>{pending=null});
      return pending;
    }
    function resume(){
      if (!document.hidden && Date.now()-last>=90000) void renew();
    }
    addEventListener('pageshow',resume);
    addEventListener('focus',resume);
    document.addEventListener('visibilitychange',resume);
    setInterval(resume,120000);
    resume();
    let busy=false;
    async function beforeLogin(event){
      const form=event.target.closest?.('.oc-login-form');
      if (!form || !form.querySelector('#oc-login-password')) return;
      if (event.type==='click' && !event.target.closest('button[type=submit]')) return;
      if (event.type==='keydown' && (event.key!=='Enter' || event.isComposing ||
          !event.target.matches('#oc-login-username,#oc-login-password'))) return;
      if (!busy && Date.now()-last>=0 && Date.now()-last<180000) return;
      event.preventDefault();
      event.stopImmediatePropagation();
      if (busy) return;
      busy=true;
      const status=await renew();
      busy=false;
      if (!form.isConnected) return;
      if (status===204) {
        form.querySelector('.desk-retry')?.remove();
        form.querySelector('button[type=submit]')?.click();
      }
      else if (status===409) location.replace(target[1]+'/oidc/start?parallel=1&reauth=1');
      else {
        let message=form.querySelector('.desk-retry');
        if (!message) {
          message=document.createElement('p');
          message.className='desk-error desk-retry';
          message.setAttribute('role','alert');
          form.append(message);
        }
        message.textContent='连接中断，请检查网络后再次点击登录。';
      }
    }
    // The native provider also handles button clicks before form submission.
    for (const type of ['click','keydown','submit']) window.addEventListener(type,beforeLogin,true);
  }
  function decorate() {
    const form = document.querySelector('.oc-login-form');
    const password = form?.querySelector('#oc-login-password');
    const account = form?.querySelector('#oc-login-username');
    const submit = form?.querySelector('button[type=submit] .MuiButton-label');
    if (!password || !account || !submit) return;
    for (const el of form.querySelectorAll('div,span,p')) {
      if (!el.childElementCount && el.textContent.trim() === 'Logon failed. Please verify your credentials and try again.') {
        el.classList.add('desk-error');
        el.setAttribute('role','alert');
        el.textContent = '登录失败，请检查账号和密码后重试。';
      }
    }
    if (!form.querySelector('.desk-eye')) {
      document.documentElement.lang = 'zh-CN';
      document.title = '登录 · 中融信托项目工作台';
      form.closest('.oc-card')?.querySelector('h1')?.replaceChildren('登录工作台');
      for (const [input,label,hint] of [[account,'账号','请输入登录账号'],[password,'密码','请输入密码']]) {
        const el = form.querySelector('label[for="'+input.id+'"]');
        if (el) el.textContent = label;
        input.placeholder = hint;
      }
      submit.textContent = '登录';
      const eye = document.createElement('button');
      eye.type = 'button';
      eye.className = 'desk-eye';
      eye.setAttribute('aria-controls',password.id);
      eye.textContent = '显示';
      eye.setAttribute('aria-label','显示密码');
      eye.onclick = () => {
        const show = password.type === 'password';
        password.type = show ? 'text' : 'password';
        eye.textContent = show ? '隐藏' : '显示';
        eye.setAttribute('aria-label',eye.textContent+'密码');
      };
      password.parentElement.append(eye);
      const link = document.createElement('a');
      link.href = target[1] + '/recover';
      link.className = 'desk-recover';
      link.textContent = '忘记密码？';
      form.append(link);
      document.documentElement.classList.add('desk-signin');
    }
  }
  new MutationObserver(decorate).observe(document.body,{childList:true,subtree:true});
  decorate();
})();
