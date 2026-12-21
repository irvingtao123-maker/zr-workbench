import { build } from 'vite'
import fs from 'node:fs'
import { Script } from 'node:vm'
import { fileURLToPath } from 'node:url'
import { resolve } from 'node:path'
process.chdir(fileURLToPath(new URL('.',import.meta.url)))
const check=process.argv.includes('--check')
const chunks=await build({configFile:false,envFile:false,logLevel:'error',publicDir:false,
  define:{'process.env.NODE_ENV':'"production"'},
  build:{write:false,target:'es2022',lib:{entry:resolve('src/archive.ts'),name:'DeskArchive',formats:['iife']}}})
const license=fs.readFileSync('node_modules/vue/LICENSE','utf8')
const ui='/*! Vue.js\n'+license+'*/\n'+chunks[0].output[0].code
for (const name of ['desk','cloud']) {
  const dir='src/'+name
  const source=fs.readdirSync(dir).filter(x=>x.endsWith('.js')).sort().map(x=>fs.readFileSync(dir+'/'+x,'utf8')).join('')
  const code=source+(name==='cloud'?'\n'+ui:'')
  new Script(code)
  const file='../'+name+'.js'
  if(check){
    if (fs.readFileSync(file,'utf8')!==code) throw Error(file+' 与源码不一致')
  } else {
    fs.writeFileSync(file+'.tmp',code,{mode:0o600})
    fs.renameSync(file+'.tmp',file)
  }
  console.log(name,Buffer.byteLength(code),'bytes')
}
