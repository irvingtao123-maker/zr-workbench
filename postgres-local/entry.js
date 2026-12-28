// Presentation only. OpenCloud owns both inputs, submission, validation and the OIDC flow.
(() => {
  const params = new URLSearchParams(location.search);
  const target = new Map([
    ['https://localhost:19200', ['zr-local-pg', '/project-desk']],
    ['https://8.160.173.196:18436', ['zr-phase6-pg', '/workbench']]
  ]).get(location.origin);
  if (!target || params.get('client_id') !== target[0] ||
      params.get('redirect_uri') !== location.origin + target[1] + '/oidc/callback') return;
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
      // A cloud project can still be on legacy accounts during a rolling upgrade.
      if (target[1] === '/project-desk') form.append(link);
      else {
        link.href = target[1] + '/local';
        link.textContent = '其他登录方式';
        form.append(link);
      }
      document.documentElement.classList.add('desk-signin');
    }
  }
  new MutationObserver(decorate).observe(document.body,{childList:true,subtree:true});
  decorate();
})();
