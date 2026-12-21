"""DeepSeek receives only closed-vocabulary category evidence. No source text."""
import json,hashlib
from scan_local import BASE
from support.archive_classification import NAMES,RULE_BY_TERM
from deepseek_local import MODEL,answer
def suggest(text,cache=True):
    words=sorted({w for w in RULE_BY_TERM if len(w)>1 and w in text[:1600]})[:24]
    if not words:return ''
    folder=BASE/'ds-class';folder.mkdir(mode=0o700,exist_ok=True)
    path=folder/hashlib.sha256(json.dumps([MODEL,words,NAMES]).encode()).hexdigest()
    if path.is_file():return path.read_text()
    if cache:return ''
    prompt='依据以下固定文书术语选一个分类，不能判定时选空串。仅返回 JSON {"code":"四位分类码"}。'+json.dumps([words,NAMES],ensure_ascii=False)
    code=answer(prompt).get('code')
    if code not in NAMES:code=''
    path.write_text(code)
    return code
