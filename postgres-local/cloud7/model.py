import json,socketserver,os,re
from deepseek_local import answer
from minute_prompt import request_events,BLOCK,DATE
class Handler(socketserver.StreamRequestHandler):
 def handle(self):
    self.request.settimeout(8)
    try:
        text,retry=json.loads(self.rfile.readline(120000))
        if not isinstance(text,str) or not 25<=len(text)<=30000 or BLOCK.search(DATE.sub('日期',text)):return
        if type(retry)!=bool:return
        result=request_events(answer,text,retry)
        self.wfile.write(json.dumps(result,ensure_ascii=False).encode())
    except Exception as e:print(type(e).__name__,flush=True)
path='/minute/analyze.sock'
if os.path.exists(path):os.unlink(path)
with socketserver.UnixStreamServer(path,Handler) as server:
 os.chmod(path,0o660)
 server.serve_forever()
