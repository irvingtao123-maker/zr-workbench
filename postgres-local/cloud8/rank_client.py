import socket,json
def answer(prompt):
    body=json.loads(prompt[prompt.index('{'):])
    with socket.socket(socket.AF_UNIX) as client:
        client.settimeout(70)
        client.connect('/rank/rank.sock')
        client.sendall(json.dumps(body,ensure_ascii=False).encode()+b'\n')
        return json.loads(client.makefile('rb').read(16384))
