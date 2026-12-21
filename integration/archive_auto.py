"""Case filing from a fixed vocabulary. Hosted inference requires a separate site opt-in.

The model receives dictionary words (not text, paths, file identifiers or original bytes).
Its vote cannot invent an archive class, replace a manual choice or change a document.
"""
from collections import Counter
import http.client
import json
import os
from pathlib import Path
import time

import material_intake
from archive_signals import WORDS, words
from file_classification import NAMES, RULES

PROVIDER = os.getenv("WORKBENCH_ARCHIVE_PROVIDER", "ollama")
MODEL = os.getenv("DEEPSEEK_MODEL", "deepseek-flash") if PROVIDER == "deepseek" else "qwen3:4b-instruct-2507-q4_K_M"
BATCH = 12
# Class-specific terms in addition to the general document taxonomy. Some terms
# are shared: a single generic body mention is never sufficient for assignment.
CLUES = {
    "0101":"信托合同 资金信托 信托协议 补充协议 认购书 风险揭示 风险申明 份额确认 信托计划 受益权 认购确认 认购",
    "0102":"投资说明书 产品说明 投资范围 投资标的 资金运用 投资策略 投向 投资清单",
    "0103":"担保 抵押 受让 转让协议 转让申请 股权 借款 交易合同 转让 债权转让",
    "0201":"权证 不动产 产权 登记证书 权属证明",
    "0202":"估价 评估 估值方法 评估结论",
    "0203":"处置 拍卖 挂牌 成交价",
    "0301":"交易明细 账户流水 交易流水 银行流水 交易记录 流水 对账 账户余额 明细表",
    "0302":"电子回单 回单 转账 交易凭证 付款人 收款人 收据 汇款 凭证 付款户名 收款户名 划款 转账成功 回款",
    "0303":"交割 尾款 资金核销表",
    "0401":"申报金额 申报 计息 债权表 债权人会议 债权申报 债权清单 债权确认",
    "0402":"民事起诉状 民事判决书 判决 判决书 起诉状 上诉状 诉状 答辩状 答辩 诉讼证据 立案 质证 质证意见 民初 民终 庭审 保全 法院 证据目录 证据清单 补充证据 原告 被告 诉讼请求 诉讼 执行 证据 证据底稿 证据材料 撤诉 笔录 仲裁 代理词 再审 裁定 异议 诉讼费 案件受理费",
    "0403":"法律意见 代理意见 复核 审查意见 意见书 法律分析 研判",
    "0404":"所函 律师函 回函 函 函件 通知书 传票 送达 签收 邮寄 回执 快递 开庭通知 地址确认 催告 催收",
    "0501":"授权委托 委托代理合同 委托代理 代理合同 授权 委托书 律师执业证 身份证 营业执照 身份证明 身份证件 主体资格 律师证 授权书",
    "0502":"工作交接 项目分工 工作记录 会议纪要",
    "0503":"业务报告 成果 交付 项目进展报告 阶段通报",
}
BY_CODE = {item["code"]:set(item["titles"])|set(item["terms"])|set(CLUES[item["code"]].split()) for item in RULES}
SPECIFIC = {code:set(row["titles"]) for row in RULES for code in (row["code"],)}
for code,terms in {
    "0101":"认购书 风险揭示 风险申明 份额确认 认购确认", "0102":"投资说明书 产品说明",
    "0103":"转让协议 转让申请", "0301":"交易明细 交易流水 银行流水 账户流水",
    "0302":"回单 电子回单 转账成功 交易凭证","0401":"申报金额 债权申报 计息 债权表",
    "0402":"起诉状 答辩状 判决书 诉状 民事起诉状 证据目录 证据清单 庭审 补充证据 保全 质证意见 上诉状 诉讼费",
    "0403":"法律意见 代理意见 法律分析", "0404":"所函 送达 传票 回函 律师函 催告 快递",
    "0501":"身份证 律师证 授权委托 委托代理合同 代理合同 身份证明 营业执照 授权书 委托书 律师执业证",
}.items():
    SPECIFIC[code].update(terms.split())

def profile(name, source_path, terms):
    # Keep metadata local. Only an explicit litigation evidence hierarchy is inherited.
    stem = Path(name).stem
    parent = Path(source_path).parent.name if "/" in source_path else ""
    title=tuple(words(stem,8))
    context=words(parent,5)
    if Path(name).suffix.lower() in {".jpg",".jpeg",".png"} and (set(title)|set(context)) & {
            "聊天","聊天记录","微信聊天","微信截图","截图","微信","交易信息"}:
        tree=set(words(str(Path(source_path).parent),32))
        if ("诉讼证据" in tree or "证据目录" in tree or
                ("证据" in tree and tree & {"诉讼","起诉状","民事起诉状","起诉"})):
            context=list(dict.fromkeys([*context,"诉讼证据"]))
    return (title,tuple(context),tuple(t for t in terms if t in WORDS)[:12])


def model_votes(profiles):
    """One constrained answer per item; no provider fallback or following redirects."""
    if not profiles:
        return {}
    host = os.environ.get("WORKBENCH_ARCHIVE_OLLAMA","")
    if PROVIDER not in {"ollama","deepseek"}:
        return {}
    if PROVIDER=="ollama" and host not in {"host.docker.internal","127.0.0.1"}:
        return {}
    choices = [*NAMES,"0000"]
    ids=[str(i+1) for i in range(len(profiles))]
    schema={"type":"object","properties":{k:{"type":"string","enum":choices} for k in ids},
            "required":ids,"additionalProperties":False}
    lines=[]
    for key, record in zip(ids,profiles):
        if any(term not in WORDS for tokens in record for term in tokens):
            raise ValueError("归档输入须为词表关键词")
        parts=[" ".join(tokens) or "-" for tokens in record]
        lines.append(key+" 题名:"+parts[0]+" 目录:"+parts[1]+" 正文:"+parts[2])
    guide="；".join(k+v for k,v in NAMES.items())
    prompt=("为信托案件文档按主要用途选择目录编号，每行独立。"+guide+"；0000证据不足。"
            "优先文书标题与首段，不能把正文提到的其他合同当成本文件。转账回单0302，诉状、答辩、质证及诉讼证据0402，"
            "受益权转让协议0103，认购及份额确认0101，授权和身份证明0501，律师函及送达0404。"
            "只返回每个序号对应的四位编号。\n"+"\n".join(lines))
    if PROVIDER=="deepseek":
        # This site permits category words only. Do not reuse document extraction inputs.
        import analysis
        try:
            if analysis.provider_id()!="deepseek" or MODEL!=analysis.configured_model():
                return {}
            body={k:line.split(" ",1)[1] for k,line in zip(ids,lines)}
            data=analysis.structured_response(body,MODEL,prompt.split("\n",1)[0],
                    "archive_classification",schema,128+len(ids)*20)
            if not analysis._valid_extraction_json(data,schema):
                return {}
            return {row:data[key] for key,row in zip(ids,profiles)}
        except (analysis.AnalysisError,ValueError,KeyError,TypeError,OSError,http.client.HTTPException):
            return {}
    req={"model":MODEL,"prompt":prompt,"format":schema,"stream":False,
         "options":{"temperature":0,"seed":0,"num_ctx":4096,"num_predict":64+len(ids)*18}}
    conn=http.client.HTTPConnection(host,11434,timeout=60)
    try:
        conn.request("POST","/api/generate",json.dumps(req,ensure_ascii=False).encode(),{"Content-Type":"application/json"})
        res=conn.getresponse()
        if res.status!=200:
            return {}
        out=json.loads(res.read(65536))
        if not out.get("done") or out.get("model")!=MODEL:
            return {}
        data=json.loads(out["response"])
        if not isinstance(data,dict) or set(data)!=set(ids) or any(k not in choices for k in data.values()):
            return {}
        return {row:data[key] for key,row in zip(ids,profiles)}
    except (ValueError,KeyError,TypeError,AttributeError,OSError,http.client.HTTPException):
        return {}
    finally:
        conn.close()


def decide(record, vote=None, source="text", prior=None):
    title,parent,body=record
    t,p,b=map(set,record)
    # Never make a confidence decision from the model alone. Require observable
    # supporting cues, and send incompatible title/body evidence to review.
    scores=Counter()
    strong_title=set()
    strong_body=set()
    for k,signals in BY_CODE.items():
        if t & SPECIFIC[k]:strong_title.add(k)
        if set(body[:4]) & SPECIFIC[k]:strong_body.add(k)
        score=(5 if t&SPECIFIC[k] else 0)+min(7,3*len(t&signals))+min(3,2*len(p&signals))
        score+=min(6,2*len(b&signals))+(3 if k in strong_body else 0)
        if score:scores[k]=score
    # Scans from an explicit receipt directory and unambiguous titles are useful even
    # without a usable text layer. Ambiguous generic file names do not get this boost.
    if p & {"回单","转账","银行回单","转账回单","凭证","电子回单"} and not strong_title and not (strong_body-{"0302"}):
        scores["0302"]+=5
        if p & {"回单","电子回单","银行回单","转账回单"} and t & {"金额","转入","转出","汇款","打款","入账"}:
            scores["0302"]+=3
    if "主体资格" in p and (t|b) & {"法定代表人","营业执照","身份证","身份证明","身份信息","身份证件"}:
        scores["0501"]+=5
    if "风险" in t and "评估" in t and "0202" not in strong_title|strong_body:
        scores.pop("0202",None)  # Investor risk questionnaires are not asset valuations.
    if "合同" in t and ({"合同","信托计划","资金信托","受益人","信托受益权"}&(p|b)) and not strong_title:
        scores["0101"]+=5
    if t&{"聊天","聊天记录","微信聊天","微信截图"} or p&{"聊天","聊天记录","微信聊天","微信截图"}:
        # A conversation on its own could be about any matter. Keep it for review
        # unless there is additional, explicit evidence it belongs in a litigation file.
        scores["0402"]+=2
    if "诉讼证据" in p and (t|p) & {"聊天","聊天记录","微信聊天","微信截图","截图","微信","交易信息"}:
        if not strong_title and not strong_body and not b & {"回单","转账成功","收款人","付款人","交易凭证"}:
            scores["0402"]+=8
    if "说明书" in t and "说明书" in b and b & {"资金信托","信托计划"}:
        scores["0102"]+=6
    if "合同" in p and "资金信托" in b and not t and not strong_body:
        scores["0101"]+=4
    if "份额确认" in t and "转让" in t:
        scores["0103"]+=6
    if ("转让" in t or "转让协议" in t) and t & {"受益权","信托受益权"}:
        scores["0103"]+=6
    if t & {"说明书","收益","份额确认","风险"} and (p|b)&{"合同","信托计划","资金信托","认购","受益权","信托受益权"}:
        scores["0102" if "说明书" in t else "0101"]+=5
    if t & {"身份证","营业执照","律师证","身份证明","授权"}:
        scores["0501"]+=4
    if (t|p)&{"利息","计息"} and (t|p)&{"债权申报","债权表","申报"}:
        scores["0401"]+=6
    if ("通知书" in t and (p|b)&{"送达","签收","回执","邮寄","开庭通知"}):
        scores["0404"]+=5
    if t&{"证据","证据目录","质证","答辩","民初","民终"}:
        scores["0402"]+=4
    if t&{"函","送达","回函","所函"}:
        scores["0404"]+=4
    ranked=[k for k,_ in scores.most_common()]
    top=ranked[0] if ranked else ""
    runner=scores[ranked[1]] if len(ranked)>1 else 0
    suggestions=prior or {}
    conflict=(bool(strong_title and strong_body and not strong_title&strong_body)
              or len(strong_title)>1 or bool(suggestions.get("conflict")))
    method="document" if body else "metadata"
    selected=""
    if not conflict and top and (not strong_title or top in strong_title):
        if vote==top and scores[top]>=5 and (scores[top]>runner or top in strong_title):
            selected,method=top,"model"
        elif (vote in scores and scores[vote]>=6 and scores[top]-scores[vote]<=2
              and vote in (strong_title or strong_body) and not (strong_title-{vote})):
            selected,method=vote,"model"
        elif scores[top]>=7 and scores[top]-runner>=3 and (top in strong_title|strong_body or len(b&BY_CODE[top])>=3 or scores[top]>=9):
            selected=top
    if vote in NAMES and vote in scores:
        ranked=[vote]+[v for v in ranked if v!=vote]
    candidates=list(dict.fromkeys(([selected] if selected else [])+ranked+list(suggestions.get("candidates",[]))))[:3]
    evidence = list(dict.fromkeys([*title,*body,*parent]))
    basis = "、".join(t for t in evidence if t in BY_CODE.get(selected or top,()))[:60]
    if selected:
        reason=(("DeepSeek" if PROVIDER=="deepseek" else "本机模型")+"与材料特征一致" if method=="model" else "材料特征匹配")+"，归入“"+NAMES[selected]+"”。"
        if basis:reason+="依据："+basis+"。"
    else:
        reason=("标题与内容指向不同用途，请核对。" if conflict else "分类依据不足，请核对主要用途。")
    return {"code":selected,"reason":reason,"suggestion":{"candidates":candidates,
            "method":method,"location":("本地 OCR" if source=="ocr" else "正文") if body else "文件信息",
            "excerpt":basis, "model":MODEL if vote in NAMES or vote=="0000" else ""}}


def _targets(db, project):
    import case_catalog
    if not (project and case_catalog.enabled(db,project)
            and db.execute("SELECT 1 FROM biz_projects WHERE id=? AND archived=0",(project,)).fetchone()):
        return {}
    included=case_catalog.scope_files(db,project)
    return {r["file"]:dict(r) for r in db.execute("""
        SELECT p.project,p.file,p.bound_etag AS etag,c.parentId,c.sourcePath,c.sourceKey,c.digest,
               c.name,a.rev,a.suggestion
        FROM project_files p
        LEFT JOIN case_catalog_files c ON p.project=c.project AND p.file=c.file AND p.bound_etag=c.etag
        LEFT JOIN file_archive a ON p.project=a.project AND p.file=a.file AND p.bound_etag=a.etag
        WHERE p.project=? AND (a.rev IS NULL OR (a.manual=0 AND a.category=''))
        ORDER BY a.rev IS NULL, p.rowid DESC""",(project,))
        if r["file"] in included and (r["rev"] is None or json.loads(r["suggestion"]).get("pending"))}


def commit(db,project,results):
    """Each result is bound to a file ID, a version and (for imports) a content hash.
    Re-read the active snapshot in the write transaction. Never clobber user edits.
    """
    import business
    import file_classification
    saved=0
    with business._transaction(db,True):
        current=_targets(db,project)
        for row,result in results:
            live=current.get(row["file"])
            if not live or (live["etag"],live["digest"])!=(row["etag"],row["digest"]):
                continue
            key=project,row["file"],row["etag"]
            if "lease" in row and not material_intake.finish(db,key,"archive",row["lease"],"ready"):
                continue
            if live["rev"] is None:
                file_classification.put_initial(db,*key,result)
            else:
                db.execute("""UPDATE file_archive SET category=?,reason=?,suggestion=?,rev=rev+1
                    WHERE project=? AND file=? AND etag=? AND manual=0 AND category=''""",
                    (result["code"],result["reason"],json.dumps(result["suggestion"],ensure_ascii=False),*key))
            business.append_audit(db,{"id":"local-archive","name":"自动归档"},"archive.index",
                                  project,row["file"],result["code"] or "待核对")
            saved+=1
    return saved


def tick(db,project,offset=0):
    import business
    with business._transaction(db,True):
        jobs=_targets(db,project)
        if not jobs:
            return 0
        ordered=list(jobs.values())
        start_at=offset%len(ordered)
        rows=[]
        for row in ordered[start_at:]+ordered[:start_at]:
            key=project,row["file"],row["etag"]
            token=material_intake.lease(db,key,"archive")
            if token:
                rows.append(dict(row,lease=token))
            if len(rows)==BATCH:
                break
    if not rows:
        return 0
    try:
        return _classify(db,project,rows)
    finally:
        with business._transaction(db,True):
            for row in rows:
                # 已提交的结果在同一事务内释放租约，只有尚未成功的任务会进入退避重试。
                material_intake.finish(db,(project,row["file"],row["etag"]),"archive",row["lease"],"failed")


def _classify(db,project,rows):
    import managed_workflow
    import managed_space
    from archive_signals import MAX_BYTES, sample
    from business import BusinessError
    from server import ApiError, same_version
    jobs={r["file"]:r for r in rows}
    cloud=managed_workflow.project_cloud(db,project,None)
    hints=[(r["file"],r["parentId"],r["sourcePath"]) for r in rows if r["sourcePath"]]
    def checked():
        return {m["id"]:m for m in cloud.find_files_at({r["file"] for r in rows},hints)
                if m["id"] in jobs and same_version(m["etag"],jobs[m["id"]]["etag"])}
    work=[]
    for fid,meta in checked().items():
        row=jobs[fid]
        name=managed_space.display_metadata(db,project,fid,meta)["name"]
        if (meta.get("size") or 0)>MAX_BYTES:
            terms,source=[],"unreadable"
        else:
            try:
                with cloud._open(meta,row["etag"]) as response:
                    body=response.read(MAX_BYTES+1)
            except (ApiError,BusinessError) as exc:
                if exc.status in (403,404,409,412):
                    continue
                raise
            except (OSError,ValueError,http.client.HTTPException):
                continue
            terms,source=sample(Path(name).suffix.lower(),body)
        record=profile(name,meta.get("path") or row["sourcePath"] or "",terms)
        work.append((row,record,source))
    if not work:
        return 0
    # 防止解析过程中移出项目、更新版本、人工纠错或归档的材料继续进入分类服务。
    active=_targets(db,project)
    work=[(row,rec,source) for row,rec,source in work
          if row["file"] in active and all(row[k]==active[row["file"]][k] for k in ("digest","etag"))]
    if not work:
        return 0
    votes=model_votes(list(dict.fromkeys(k for _,k,_ in work if any(k))))
    valid=checked()
    results=[(row,decide(rec,votes.get(rec),source,json.loads(row["suggestion"] or "{}")))
             for row,rec,source in work if row["file"] in valid]
    return commit(db,project,results)


def start(database):
    import logging
    import sqlite3
    import threading
    from contextlib import closing
    import managed_space
    project=managed_space.configured_project()
    if not project:
        return
    def loop():
        offset=0
        while True:
            delay=12
            try:
                with closing(sqlite3.connect(database,timeout=10)) as db:
                    db.row_factory=sqlite3.Row
                    db.execute("PRAGMA foreign_keys=ON")
                    if tick(db,project,offset):
                        delay=1
                        offset=0
                    else:
                        offset+=BATCH
            except Exception as exc:
                # Only log the class; native parser diagnostics can contain document names.
                logging.warning("案卷自动归档稍后重试 (%s)",type(exc).__name__)
                offset+=BATCH
                delay=30
            time.sleep(delay)
    threading.Thread(target=loop,daemon=True,name="case-archive").start()
