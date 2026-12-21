"""Build a research overlay against an exported Linux release, preserving ingress and SSO."""
from pathlib import Path
import sys,shutil,ast,hashlib,json
src=Path(__file__).resolve().parent.parent
base,out=map(Path,sys.argv[1:])
out.mkdir(parents=True,exist_ok=True)
def replace(path,old,new):
 s=(base/path).read_text()
 assert s.count(old)==1
 (out/path).write_text(s.replace(old,new))
for f in 'investigation public_pages public_cn probe8 regional8 depth_worker asset_depth liquidation8'.split():
 shutil.copy(src/(f+'.py'),out)
replace('service.py',"if __name__=='__main__':",'''import investigation
@app.route('/api/investigation',methods=['GET','POST'])
def product_investigation():
    return investigation.api(cloud=True)

if __name__=='__main__':''')
(out/'public_pages.py').write_text((out/'public_pages.py').read_text().replace("Path(__file__).resolve().parent.parent","'/state/public8'"))
desk=Path('frontend/src/desk')
(out/desk).mkdir(exist_ok=True,parents=True)
replace(desk/'09-trace.js','  renderSankey(h,state);',"""  renderSankey(h,state);
  if(['operator','admin'].includes(user.level)){
    $('main').insertAdjacentHTML('afterbegin','<section class="card" id="productResearch">正在读取产品调查…</section>');
    const panel=$('#productResearch');
    api('investigation').then(research=>{
      if(panel.isConnected){
        if(!research.rows.length){panel.textContent='尚无登记产品';return}
        bindResearch({research,rows:research.rows,reports:{}})
      }
    }).catch(e=>{if(panel.isConnected)panel.textContent=e.message})
  }""")
js=(src/desk/'13-origins.js').read_text()
(out/desk/'13-research.js').write_text(js[js.index('function bindResearch'):].replace(' 笔合同 · 本金 ',' 笔申报 · 本金 '))
def privacy(s):
 return s.replace('专户全号','专户（本机核对）').replace('收款全号','收款账号（本机核对）')
trace=out/desk/'09-trace.js'
trace.write_text(privacy(trace.read_text()))
parts=sorted((base/desk).glob('*.js'))
assert privacy(''.join(p.read_text() for p in parts))==(base/'desk.js').read_text()
(out/'desk.js').write_text(''.join(((out/desk/p.name) if (out/desk/p.name).exists() else p).read_text() for p in parts)+(out/desk/'13-research.js').read_text())
def ddl(file):
 tree=ast.parse((src/file).read_text())
 fn=next(x for x in tree.body if isinstance(x,ast.FunctionDef) and x.name=='prepare')
 return fn.body[-1].value.args[0].value
q=ddl('investigation.py')
(out.parent/'schema.sql').write_text(q[:q.index('create or replace function')]+q[q.index('grant select'):]+ ';\n'+ddl('depth_worker.py')+';\n'+(src/'cloud8/access.sql').read_text())
