import {confirmation} from '../src/archive-plan.ts'
import test from 'node:test'
import assert from 'node:assert/strict'
const source={rev:3,sha:'0'.repeat(64)}
const sample={...source,allowed:true,mode:'new',file:null,edition:1,prior:null,superseded:false}
test('仅提交经核验的版本，不回传文件名、正文或可见范围',()=>{
  assert.deepEqual(confirmation(source,sample),{...source,prior:null,confirm:true})
  for(const mode of ['version','reuse'])assert.equal(confirmation(source,{...sample,mode,prior:'base'}).prior,'base')
})
test('换版、撤权、来源缺失以及重复提交必须重新核对',()=>{
  for(const change of [{sha:'9'.repeat(64)},{rev:4},{allowed:false},{file:'file'},{superseded:true},{mode:'version'},{mode:'reuse'}])
    assert.throws(()=>confirmation(source,{...sample,...change}))
})