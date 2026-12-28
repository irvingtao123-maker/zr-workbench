import { createApp, h, onMounted, ref } from 'vue'
import { confirmation, type Preview, type Result, type Source } from './archive-plan'

type ArchiveApi = {
  read:()=>Promise<Preview>
  send:(request:ReturnType<typeof confirmation>)=>Promise<Result>
}
export function mount(el:HTMLElement, source:Source, api:ArchiveApi) {
  const app = createApp({
    setup(){
      const preview = ref<Preview>()
      const result = ref<Result>()
      const busy = ref(false)
      const error = ref('')
      async function load() {
        if(busy.value) return
        busy.value = true
        error.value = ''
        preview.value = undefined
        try {
          const view = await api.read()
          if(view.allowed) confirmation(source,view)
          if(view.file && view.edition){
            if(view.rev!==source.rev || view.sha!==source.sha) throw Error('请刷新结果，核对当前版本。')
            result.value={file:view.file,edition:view.edition,superseded:view.superseded}
          }
          preview.value = view
        } catch(e) {
          error.value = e instanceof Error ? e.message : '未能核验原件，请稍后重试。'
        } finally { busy.value = false }
      }
      async function submit(){
        if (!preview.value || busy.value) return
        busy.value = true
        try {
          const request = confirmation(source,preview.value)
          result.value = await api.send(request)
        } catch(e) {
          preview.value = undefined
          error.value = (e instanceof Error ? e.message+' ' : '')+'请重新核对归档结果。'
        } finally { busy.value=false }
      }
      onMounted(load)
      return () => {
        const v=preview.value, r=result.value
        if(r) return h('div',{class:'row'},[
          h('b','已归档 · 第 '+r.edition+' 版'+(r.superseded?'（已有新版）':'')),
          h('button',{type:'button','data-action':'history','data-id':r.file},'查看归档与依据')
        ])
        if(error.value) return h('p',{role:'alert'},[error.value,
          h('button',{type:'button',onClick:load},'重新核对')])
        if(!v) return h('small','正在核对归档条件…')
        if(!v.allowed || !v.mode) return h('small',v.reason)
        const hint={new:'将存为项目正式资料',reuse:'关联已有档案，不重复保存',version:'将归为第 '+v.edition+' 版，保留旧版及其引用'}
        return [
          h('p',[h('b',v.title+'　'),hint[v.mode]]),
          h('p',{class:'note'},'项目内部成员可查阅。云盘移除文件或撤销权限后，归档仍保留。新入卷资料会重新分析，可能产生费用。金额须另行核验，云盘意见不自动沿用。'),
          h('button',{type:'button',class:'primary',disabled:busy.value,onClick:submit},
            busy.value?'正在核对原件…':v.mode==='reuse'?'确认关联已有档案':v.mode==='version'?'确认归为新版':'确认归档')
        ]
      }
    }
  })
  app.mount(el)
  return () => app.unmount()
}

import { Menu, MenuButton, MenuItems, MenuItem } from '@headlessui/vue'

export function profile(el:HTMLElement, name:string, role:string, links:string[][], run:(action:string,id:string)=>void){
  const app=createApp({render:()=>h(Menu,{as:'div',class:'person'},()=>[
    h(MenuButton,{class:'personToggle','aria-label':'个人菜单 · '+name},()=>[
      h('span',{class:'monogram','aria-hidden':true},name[0]),h('span',{id:'teamName'},name),
      h('svg',{width:14,height:14,viewBox:'0 0 16 16','aria-hidden':'true'},[h('path',{d:'M3 6l5 5 5-5',stroke:'currentColor',fill:'none','stroke-width':1.6})])]),
    h(MenuItems,{class:'personList'},()=>[
      h('div',{class:'personCaption'},[h('b',name),h('small',role)]),
      ...links.map(([title,action,id])=>h(MenuItem as import('vue').Component,{as:'template',key:action},
        {default:({active}:{active:boolean})=>h('button',{type:'button',class:{highlight:active},onClick:()=>run(action,id||'')},title)}))
    ])
  ])})
  app.mount(el)
  return ()=>app.unmount()
}
