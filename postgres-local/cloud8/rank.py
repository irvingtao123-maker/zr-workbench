"""Only public plan abbreviations, fixed instructions, no access to the case database."""
import json,re,socketserver,os,time
from deepseek_local import answer
PREFIX='仅在给定的公开产品简称候选中为每个入口挑选最多三个值得继续查上下层持仓的词，不推断资产归属。只返回 JSON 对象，键为入口，值为候选词数组。'
last=0
class Ranking(socketserver.StreamRequestHandler):
    def handle(self):
        global last
        self.request.settimeout(5)
        try:
            body=json.loads(self.rfile.readline(16384))
            if not isinstance(body,dict) or not 1<=len(body)<=10:return
            for seed,words in body.items():
                if not re.fullmatch('[一-龥]{2,6}(?:[0-9]{1,4}号)?',seed):return
                if not isinstance(words,list) or len(words)>24 or not all(re.fullmatch('[一-龥]{2,4}[0-9]{1,4}号',w) for w in words):return
            if time.monotonic()-last<60:return
            last=time.monotonic()
            result=answer(PREFIX+json.dumps(body,ensure_ascii=False))
            out={k:[w for w in result.get(k,[])[:3] if w in v] for k,v in body.items()}
            self.wfile.write(json.dumps(out).encode())
        except Exception as exc:print(type(exc).__name__,flush=True)
path='/rank/rank.sock'
if os.path.exists(path):os.unlink(path)
with socketserver.UnixStreamServer(path,Ranking) as server:
    os.chmod(path,0o660)
    server.serve_forever()
