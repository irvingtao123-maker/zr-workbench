import json,socket
def extract(body,retry=False):
    with socket.socket(socket.AF_UNIX) as s:
        s.settimeout(95)
        s.connect('/minute/analyze.sock')
        s.sendall(json.dumps([body,retry],ensure_ascii=False).encode()+b'\n')
        return json.loads(s.makefile('rb').read(65536))
