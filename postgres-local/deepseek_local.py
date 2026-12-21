"""No document text, party names, source keys or monetary values in external prompts."""
from pathlib import Path
import re,http.client,json
def request(path,payload=None):
    import os
    from deployment import private_bytes
    key=private_bytes(os.environ['ZR_DEEPSEEK_KEY_FILE'],512).decode('ascii').strip()
    if not re.fullmatch(r'sk-[a-zA-Z0-9]{32,128}',key):
        raise ValueError('模型配置待核')
    conn=http.client.HTTPSConnection('api.deepseek.com',timeout=60)
    try:
        conn.request('POST' if payload else 'GET',path,json.dumps(payload) if payload else None,
          {'Authorization':'Bearer '+key,'Content-Type':'application/json'})
        r=conn.getresponse()
        if r.status!=200:raise RuntimeError('DeepSeek HTTP '+str(r.status))
        return json.loads(r.read())
    finally:conn.close()
if __name__=='__main__':
    print([x['id'] for x in request('/models')['data']])
MODEL='deepseek-v4-pro'
def answer(prompt):
    response=request('/chat/completions',dict(model=MODEL,messages=[{'role':'user','content':prompt}],
        thinking={'type':'disabled'},max_tokens=3000,response_format={'type':'json_object'}))
    return json.loads(response['choices'][0]['message']['content'])
