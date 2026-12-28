import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';

const script=readFileSync(new URL('../entry.js',import.meta.url),'utf8');
function page(){
  const origin='https://localhost:19200', events={}, requests=[], redirects=[];
  const state='a'.repeat(24)+'.'+'b'.repeat(43);
  const params=new URLSearchParams({state,client_id:'zr-local-pg',redirect_uri:origin+'/project-desk/oidc/callback'});
  let now=100000000, status=204, clicks=0;
  const form={
    isConnected:true,
    querySelector(key){
      if(key==='#oc-login-password')return {};
      if(key==='button[type=submit]')return {click(){clicks++}};
    },
    append(){},
  };
  const addEventListener=(type,fn)=>{events[type]=fn};
  const ctx={
    location:{origin,search:'?'+params,replace:url=>redirects.push(url)},
    window:{addEventListener},addEventListener,
    document:{addEventListener,querySelector:()=>null,createElement:()=>({setAttribute(){}})},
    MutationObserver:class{observe(){}},Date:{now:()=>now},setInterval(){},
    URLSearchParams,AbortSignal,
    fetch:async(url,options)=>{requests.push([url,options]);return {status}},
  };
  vm.runInNewContext(script,ctx);
  const submit=type=>events[type]({type,key:'Enter',target:{closest:()=>form,matches:()=>true},
    preventDefault(){},stopImmediatePropagation(){}});
  return {requests,redirects,submit,get clicks(){return clicks},
    wait(code=204){now+=720000;status=code}};
}
for(const type of ['click','keydown','submit']){
  test('恢复后台登录 '+type,async()=>{
    const p=page();
    await new Promise(setImmediate);
    p.wait();
    await Promise.all([p.submit(type),p.submit(type)]);
    assert.equal(p.requests.length,2);
    assert.equal(p.clicks,1);
    for(const [url,opt] of p.requests){
      assert.equal(url,'/project-desk/oidc/renew');
      assert.equal(opt.method,'POST');
      assert.equal(opt.body,undefined);
      assert.deepEqual(Object.keys(opt.headers),['X-Desk-Login']);
    }
  });
}
test('退出后废弃旧页，拒绝旧登录提交',async()=>{
  const p=page();
  await new Promise(setImmediate);
  p.wait(409);
  await p.submit('click');
  assert.equal(p.clicks,0);
  assert.deepEqual(p.redirects,['/project-desk/oidc/start?parallel=1&reauth=1']);
});
test('网络故障时不发送凭据，重试成功后仅提交一次',async()=>{
  const p=page();
  await new Promise(setImmediate);
  p.wait(503);
  await p.submit('click');
  assert.equal(p.clicks,0);
  p.wait();
  await p.submit('keydown');
  assert.equal(p.clicks,1);
});
