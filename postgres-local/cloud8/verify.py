from pathlib import Path
import hashlib
s=Path('seed.sql').read_text().split('copy desk.research_source from stdin;\n')[1].split('\\.')[0]
n=0
for line in s.splitlines():
 sha,title,_=line.split('\t')
 x=Path(title)
 assert x.resolve().is_relative_to(Path('outputs').resolve())
 assert hashlib.sha256(x.read_bytes()).hexdigest()==sha
 assert (Path('index/outputs/产品调查证据库')/(sha+'.gz')).is_file()
 n+=1
print('verified',n)
