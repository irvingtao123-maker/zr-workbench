"""Internal investigation records. Every fact is anchored to an existing readable file note."""
import hashlib
import json
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import business
import case_nodes
import managed_space
from managed_workflow import project_cloud
from server import ApiError, same_version


ENTITY_KINDS = ("产品", "主体", "账户", "资产")
EDGE_KINDS = ("合同拟投", "实际付款", "权属", "担保", "关联", "处置", "评估", "起拍", "成交", "回款")
CONTRACT_AMOUNT_BASES = {"unknown":"口径待核", "committed":"指定标的约定额", "ceiling":"合同额度上限"}
STATES = ("待核", "已核", "有争议", "已排除")
OWNERSHIPS = ("归属待核", "公司固有", "信托项下")
MATCH_STATES = ("确认", "驳回", "暂缓", "撤销")
PAGE = 20


def init(db):
    statements = (
        """CREATE TABLE IF NOT EXISTS inv_entities (
            id TEXT PRIMARY KEY, project TEXT NOT NULL REFERENCES biz_projects(id), kind TEXT NOT NULL,
            name TEXT NOT NULL, ident TEXT NOT NULL, alias TEXT NOT NULL, noteId TEXT NOT NULL REFERENCES case_file_notes(id))""",
        """CREATE TABLE IF NOT EXISTS inv_edges (
            id TEXT PRIMARY KEY, project TEXT NOT NULL REFERENCES biz_projects(id), leftId TEXT NOT NULL REFERENCES inv_entities(id),
            rightId TEXT NOT NULL REFERENCES inv_entities(id), kind TEXT NOT NULL, state TEXT NOT NULL, summary TEXT NOT NULL,
            start TEXT NOT NULL, end TEXT NOT NULL, amount TEXT NOT NULL, currency TEXT NOT NULL,
            contractReference TEXT NOT NULL DEFAULT '', amountBasis TEXT NOT NULL DEFAULT 'unknown',
            ownership TEXT NOT NULL, gap TEXT NOT NULL, taskId TEXT REFERENCES case_actions(id),
            actorName TEXT NOT NULL, at TEXT NOT NULL, version INTEGER NOT NULL DEFAULT 1)""",
        """CREATE TABLE IF NOT EXISTS inv_evidence (
            edge TEXT NOT NULL REFERENCES inv_edges(id), noteId TEXT NOT NULL REFERENCES case_file_notes(id),
            counter INTEGER NOT NULL, PRIMARY KEY(edge,noteId))""",
        """CREATE TABLE IF NOT EXISTS inv_matches (
            project TEXT NOT NULL REFERENCES biz_projects(id), leftId TEXT NOT NULL REFERENCES inv_entities(id),
            rightId TEXT NOT NULL REFERENCES inv_entities(id), state TEXT NOT NULL,reason TEXT NOT NULL,
            actorName TEXT NOT NULL,at TEXT NOT NULL,version INTEGER NOT NULL,PRIMARY KEY(project,leftId,rightId))""",
        """CREATE TABLE IF NOT EXISTS inv_views (
            id TEXT PRIMARY KEY, project TEXT NOT NULL REFERENCES biz_projects(id), title TEXT NOT NULL, root TEXT NOT NULL
            REFERENCES inv_entities(id), selection TEXT NOT NULL, filters TEXT NOT NULL, selected TEXT NOT NULL,
            at TEXT NOT NULL, actorName TEXT NOT NULL)""",
        """CREATE TABLE IF NOT EXISTS inv_requests (
            project TEXT NOT NULL, actor TEXT NOT NULL, key TEXT NOT NULL, digest TEXT NOT NULL, response TEXT NOT NULL,
            PRIMARY KEY(project,actor,key))""",
        """CREATE TABLE IF NOT EXISTS inv_changes (
            seq INTEGER PRIMARY KEY, project TEXT NOT NULL, objectId TEXT NOT NULL,
            actor TEXT NOT NULL, at TEXT NOT NULL, action TEXT NOT NULL, detail TEXT NOT NULL,
            sourceIds TEXT NOT NULL)""",
        "CREATE INDEX IF NOT EXISTS inv_entity_project ON inv_entities(project,name)",
        "CREATE INDEX IF NOT EXISTS inv_edges_left ON inv_edges(project,leftId)",
        "CREATE INDEX IF NOT EXISTS inv_edges_right ON inv_edges(project,rightId)",
    )
    for stmt in statements:
        db.execute(stmt)
    columns = {row[1] for row in db.execute("PRAGMA table_info(inv_edges)")}
    if "contractReference" not in columns:
        db.execute("ALTER TABLE inv_edges ADD COLUMN contractReference TEXT NOT NULL DEFAULT ''")
    if "amountBasis" not in columns:
        db.execute("ALTER TABLE inv_edges ADD COLUMN amountBasis TEXT NOT NULL DEFAULT 'unknown'")


def _json(x):
    return json.dumps(x, sort_keys=True, ensure_ascii=False, separators=(",",":"))


def _text(data, key, limit=300, required=True):
    return business._string(data.get(key,""),key,limit,required)


def _list(data, key, limit=50):
    items = data.get(key, [])
    if not isinstance(items,list) or len(items)>limit:
        raise ApiError(400,"选择项过多或格式无效")
    return list(dict.fromkeys(business._string(i,"记录",100,True) for i in items))


def _internal(db, user, project, write=False):
    scope = business.require_project(db,user,project,write)
    actor = business.session(db,user)
    if actor["role"] == "client" or not managed_space.managed_project(db,project):
        raise ApiError(403,"调查底稿仅限获准的项目组成员")
    return scope, actor


def _files(db, project, actor):
    from case_catalog import scope_files
    allowed=scope_files(db,project)
    ids=[row[0] for row in db.execute("SELECT DISTINCT file FROM case_file_notes WHERE project=?",(project,))
         if (allowed is None or row[0] in allowed) and managed_space.can_reference(db,actor,project,row[0])]
    files={}
    if ids:
        cloud=project_cloud(db,project,None)
        for file in ids:
            try:
                files[file]=cloud.check_read(file)
            except (ApiError,business.BusinessError) as exc:
                if exc.status not in (403,404):
                    raise
    return files


def _note_cards(db, actor, project, files):
    result = {}
    for row in db.execute("SELECT * FROM case_file_notes WHERE project=? ORDER BY at DESC,id",(project,)):
        file = files.get(row["file"])
        if not file or not managed_space.can_reference(db,actor,project,row["file"]):
            continue
        meta = managed_space.display_metadata(db,project,row["file"],file)
        anchor = json.loads(row["anchor"]) if "anchor" in row.keys() and row["anchor"] else {}
        result[row["id"]] = dict(id=row["id"],fileId=row["file"],etag=row["etag"],location=row["location"],
                                 name=meta["name"],quote=anchor.get("quote",""),note=row["note"],
                                 stale=not same_version(row["etag"],file["etag"]))
    return result


def _require(mapping, key):
    if not isinstance(key,str) or key not in mapping:
        raise ApiError(404,"记录不存在或无权查看")
    return mapping[key]


def _filters(d):
    kind = business._choice(d["kind"],EDGE_KINDS,"关系") if d.get("kind") else ""
    state = business._choice(d["state"],STATES,"状态") if d.get("state") else ""
    return {"kind":kind,"state":state,"asOf":business._date(d.get("asOf",""))}


class Investigation:
    def __init__(self, db, actor, project, files):
        self.db, self.actor, self.project = db,actor,project
        self.cards = _note_cards(db,actor,project,files)
        self.entities = {r["id"]:dict(r) for r in db.execute(
            "SELECT * FROM inv_entities WHERE project=? ORDER BY name,id",(project,)) if r["noteId"] in self.cards}
        refs = {}
        for r in db.execute("""SELECT r.* FROM inv_evidence r JOIN inv_edges e ON r.edge=e.id
                               WHERE e.project=? ORDER BY r.counter,r.noteId""",(project,)):
            refs.setdefault(r["edge"],[]).append((r["noteId"],r["counter"]))
        self.edges = {}
        for record in db.execute("SELECT * FROM inv_edges WHERE project=? ORDER BY start DESC,id",(project,)):
            rid = record["id"]
            evidence = refs.get(rid,[])
            if (record["leftId"] not in self.entities or record["rightId"] not in self.entities or
                    not evidence or any(n not in self.cards for n,_ in evidence)):
                continue
            stale_ids = [self.entities[record[col]]["noteId"] for col in ("leftId","rightId")]
            stale_ids.extend(n for n,_ in evidence)
            self.edges[rid] = dict(record,refs=[dict(self.cards[n],counter=bool(c)) for n,c in evidence],
                                   stale=any(self.cards[n]["stale"] for n in stale_ids))
        self.matches = [dict(r) for r in db.execute("SELECT * FROM inv_matches WHERE project=?", (project,))
                        if r["leftId"] in self.entities and r["rightId"] in self.entities]
        # Equivalence is derived from readable decisions; raw endpoints are never rewritten.
        parent = {eid:eid for eid in self.entities}
        def representative(eid):
            while parent[eid] != eid:
                parent[eid] = parent[parent[eid]]
                eid = parent[eid]
            return eid
        for match in self.matches:
            if match["state"] == "确认" and not any(self.cards[self.entities[match[k]]["noteId"]]["stale"]
                                                   for k in ("leftId","rightId")):
                left,right = (representative(match[k]) for k in ("leftId","rightId"))
                parent[max(left,right)] = min(left,right)
        self.canonical = {eid:representative(eid) for eid in parent}
        self.views = {}
        for row in db.execute("SELECT * FROM inv_views WHERE project=? ORDER BY at DESC,id",(project,)):
            selection = json.loads(row["selection"])
            # The saved question itself can reveal withheld information. Hide an incomplete view.
            if row["root"] in self.entities and all(e in self.edges for e in selection):
                self.views[row["id"]] = dict(row,selection=selection,filters=json.loads(row["filters"]))

    def card(self, id_, fresh=True):
        card = _require(self.cards,id_)
        if fresh and card["stale"]:
            raise ApiError(409,"原件已换版，请先对新版留下阅卷依据")
        return card

    def asset_rows(self, day, group, page):
        day=day or datetime.now(timezone(timedelta(hours=8))).date().isoformat()
        by_asset={}
        for edge in self.edges.values():
            if edge["state"]!="已核" or edge["stale"] or (day and edge["start"] and edge["start"]>day):
                continue
            if edge["kind"]=="权属" and day and edge["end"] and edge["end"]<day:
                continue
            by_asset.setdefault(edge["rightId"],[]).append(edge)
        rows=[]
        for entity in self.entities.values():
            if entity["kind"]!="资产":
                continue
            edges=sorted(by_asset.get(entity["id"],[]),key=lambda e:(e["start"],e["at"],e["id"]))
            holdings=[{"owner":self.entities[e["leftId"]]["name"],"group":e["ownership"],"id":e["id"]}
                      for e in edges if e["kind"]=="权属" and e["ownership"]!="归属待核"]
            groups={h["group"] for h in holdings}
            category=next(iter(groups)) if len(groups)==1 else "归属待核"
            if group and group!=category:
                continue
            prices={e["kind"]:{"id":e["id"],"day":e["start"],"amount":e["amount"],"currency":e["currency"]}
                    for e in edges if e["kind"] in ("评估","起拍","成交","回款") and e["amount"]}
            rows.append({"id":entity["id"],"name":entity["name"],"ownership":category,
                         "holdings":holdings,"latest":prices})
        return {"items":rows[page*PAGE:(page+1)*PAGE],"total":len(rows)}

    def relation_network(self):
        """Project structural links with authorized evidence; payments belong to the funds ledger."""
        edges = []
        used = set()
        notes = set()
        for edge in self.edges.values():
            if edge["kind"] not in ("合同拟投", "权属", "担保", "关联") or edge["state"] == "已排除":
                continue
            left, right = edge["leftId"], edge["rightId"]
            record = {k:edge[k] for k in ("id","kind","state","summary","start","end","stale",
                                          "amount","currency","contractReference","amountBasis")}
            record.update(leftId=self.canonical[left], rightId=self.canonical[right],
                          rawLeftId=left, rawRightId=right,
                          support=[r["id"] for r in edge["refs"] if not r["counter"]],
                          counter=[r["id"] for r in edge["refs"] if r["counter"]])
            edges.append(record)
            used.update((self.canonical[left], self.canonical[right]))
            notes.update(r["id"] for r in edge["refs"])
        entities = []
        for eid, entity in self.entities.items():
            if self.canonical[eid] in used:
                entities.append({k:entity[k] for k in ("id","name","kind","ident","noteId")} |
                                {"canonical":self.canonical[eid]})
                notes.add(entity["noteId"])
        cards = {n:{k:self.cards[n][k] for k in ("id","name","fileId","etag","location","quote","note","stale")}
                 for n in notes}
        return dict(actorId=self.actor["id"], entities=entities, edges=edges, cards=cards)

    def snapshot(self, scope, data):
        if data.get("view") == "relation-network":
            return self.relation_network()
        root = data.get("root","")
        file = data.get("file","")
        filters = _filters(data)
        if root:
            _require(self.entities,root)
        try:
            page = int(data.get("page",0))
            if not 0 <= page <= 100000: raise ValueError()
        except (ValueError,TypeError):
            raise ApiError(400,"无效页码") from None
        choices = list(self.edges.values())
        if root:
            target = self.canonical[root]
            choices = [e for e in choices if target in (self.canonical[e["leftId"]],self.canonical[e["rightId"]])]
        elif not file:
            choices = []
        if file:
            choices = [e for e in choices if any(r["fileId"]==file for r in e["refs"])]
        for key in ("kind","state"):
            if filters[key]:
                choices = [e for e in choices if e[key]==filters[key]]
        day = filters["asOf"]
        if day:
            choices = [e for e in choices if (not e["start"] or e["start"]<=day) and (not e["end"] or day<=e["end"])]
        view = _require(self.views,data["viewId"]) if data.get("viewId") else None
        selected = _require(self.edges,data["edgeId"]) if data.get("edgeId") else None
        history=[]
        if selected:
            for h in self.db.execute("SELECT * FROM inv_changes WHERE project=? AND objectId=? ORDER BY seq DESC",
                                     (self.project,selected["id"])):
                if all(n in self.cards for n in json.loads(h["sourceIds"])):
                    history.append({k:h[k] for k in ("actor","at","action","detail")})
        assets=None
        if data.get("includeAssets")=="1":
            group=business._choice(data["assetGroup"],OWNERSHIPS,"归属类别") if data.get("assetGroup") else ""
            assets=self.asset_rows(day,group,page)
        return dict(actorId=self.actor["id"],canManage=case_nodes._manage(scope), entities=list(self.entities.values()),
                    assets=assets,
                    cards=list(self.cards.values()),matches=self.matches,views=list(self.views.values()),
                    selected=selected,history=history,viewEdges=[self.edges[e] for e in view["selection"]] if view else [],
                    edges=choices[page*PAGE:(page+1)*PAGE],total=len(choices),pageSize=PAGE,
                    assignees=[r for r in case_nodes._members(self.db,self.project,self.actor).values() if r["role"]!="client"])

    def write(self, d):
        db,p,actor = self.db,self.project,self.actor
        action = d.get("action")
        now = business._now()
        rid = str(uuid4())
        if action == "entity":
            card = self.card(d.get("noteId"))
            kind = business._choice(d.get("kind"),ENTITY_KINDS,"对象类型")
            db.execute("INSERT INTO inv_entities VALUES(?,?,?,?,?,?,?)",
                       (rid,p,kind,_text(d,"name"),_text(d,"ident",200,False),_text(d,"alias",400,False),card["id"]))
        elif action in ("edge","revise"):
            left = _require(self.entities,d.get("leftId")); right = _require(self.entities,d.get("rightId"))
            if left["id"] == right["id"]: raise ApiError(400,"关系两端不能相同")
            kind = business._choice(d.get("kind"),EDGE_KINDS,"关系类型")
            state = business._choice(d.get("state"),STATES,"状态")
            summary = _text(d,"summary",1000)
            start,end = (business._date(d.get(k,"")) for k in ("start","end"))
            if start and end and start>end: raise ApiError(400,"结束日早于开始日")
            ownership = business._choice(d.get("ownership","归属待核"),OWNERSHIPS,"资产归属")
            if ownership != "归属待核" and (kind!="权属" or state!="已核" or right["kind"]!="资产"
                                          or (ownership=="信托项下" and left["kind"]!="产品")
                                          or (ownership=="公司固有" and left["kind"]!="主体")):
                raise ApiError(400,"已核权属关系需指定权利主体及资产")
            amount = business._amount(d.get("amount",""))
            currency = business._choice(d.get("currency"),("CNY","USD","HKD","EUR"),"币种") if amount else ""
            if kind in ("起拍","成交","回款","评估") and (right["kind"]!="资产" or not start):
                raise ApiError(400,"资产事项需指定资产和日期")
            support,counter = _list(d,"support"),_list(d,"counter")
            if not support or set(support)&set(counter): raise ApiError(400,"请选择依据，并区分支持材料和反证")
            for n in support+counter: self.card(n)
            if state=="已核":
                self.card(left["noteId"]); self.card(right["noteId"])
            previous=None
            if action=="revise":
                previous=_require(self.edges,d.get("id"))
                rid=previous["id"]
                business._check_version(d,previous["version"])
            contract_ref=""
            basis="unknown"
            if kind=="合同拟投":
                if "contractReference" in d:
                    contract_ref=_text(d,"contractReference",200,False)
                elif previous and previous["kind"]==kind:
                    contract_ref=previous["contractReference"]
                if "amountBasis" in d:
                    basis=business._choice(d["amountBasis"],CONTRACT_AMOUNT_BASES,"合同金额口径")
                    if basis!="unknown" and not amount:
                        raise ApiError(400,"请填写对应口径的合同金额")
                elif (previous and previous["kind"]==kind and not previous["stale"] and
                      set(support)=={r["id"] for r in previous["refs"] if not r["counter"]} and
                      set(counter)=={r["id"] for r in previous["refs"] if r["counter"]} and
                      (left["id"],right["id"],amount,currency,contract_ref)==tuple(
                          previous[k] for k in ("leftId","rightId","amount","currency","contractReference"))):
                    basis=previous["amountBasis"]
            values=(left["id"],right["id"],kind,state,summary,start,end,amount,currency,contract_ref,basis,ownership,
                    _text(d,"gap",200,False),actor["name"],now)
            if action=="edge":
                db.execute("""INSERT INTO inv_edges(id,project,leftId,rightId,kind,state,summary,start,end,amount,currency,
                              contractReference,amountBasis,ownership,gap,actorName,at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (rid,p,*values))
            else:
                db.execute("""UPDATE inv_edges SET leftId=?,rightId=?,kind=?,state=?,summary=?,start=?,end=?,
                           amount=?,currency=?,contractReference=?,amountBasis=?,ownership=?,gap=?,actorName=?,at=?,version=version+1 WHERE id=?""", (*values,rid))
                db.execute("DELETE FROM inv_evidence WHERE edge=?",(rid,))
            db.executemany("INSERT INTO inv_evidence(edge,noteId,counter) VALUES(?,?,?)",
                           [(rid,n,int(n in counter)) for n in support+counter])
        elif action=="match":
            left,right=sorted((_require(self.entities,d.get("leftId"))["id"],_require(self.entities,d.get("rightId"))["id"]))
            a,b=self.entities[left],self.entities[right]
            if left==right or a["kind"]!=b["kind"]: raise ApiError(400,"请选择两个同类型的不同对象")
            state=business._choice(d.get("decision"),MATCH_STATES,"认定")
            if state=="确认":
                self.card(a["noteId"]); self.card(b["noteId"])
                group_ids={self.canonical[left],self.canonical[right]}
                identifiers={e["ident"].casefold() for e in self.entities.values()
                             if self.canonical[e["id"]] in group_ids and e["ident"]}
                if len(identifiers)>1: raise ApiError(409,"识别号冲突，不能确认为同一主体")
            reason=_text(d,"reason",1000)
            current=db.execute("SELECT version FROM inv_matches WHERE project=? AND leftId=? AND rightId=?",(p,left,right)).fetchone()
            business._check_version(d,current[0] if current else 0)
            db.execute("""INSERT INTO inv_matches VALUES(?,?,?,?,?,?,?,1)
                          ON CONFLICT(project,leftId,rightId) DO UPDATE SET state=excluded.state,reason=excluded.reason,
                          actorName=excluded.actorName,at=excluded.at,version=inv_matches.version+1""",
                       (p,left,right,state,reason,actor["name"],now))
            rid=left+"|"+right
        elif action=="save-view":
            root=_require(self.entities,d.get("root"))["id"]
            selection=_list(d,"selection",100)
            if not selection: raise ApiError(400,"请先加入至少一段关系")
            for edge in selection: _require(self.edges,edge)
            selected=d.get("selected") or selection[0]
            if selected not in selection: raise ApiError(400,"选中关系需位于专题")
            db.execute("INSERT INTO inv_views VALUES(?,?,?,?,?,?,?,?,?)",
                       (rid,p,_text(d,"title",200),root,_json(selection),_json(_filters(d)),selected,now,actor["name"]))
        elif action=="task":
            edge=_require(self.edges,d.get("id")); rid=edge["id"]
            if edge["taskId"]: return {"id":rid,"taskId":edge["taskId"]}
            business._check_version(d,edge["version"])
            if not edge["gap"]: raise ApiError(400,"先登记需要补查的问题")
            primary=next(ref for ref in edge["refs"] if not ref["counter"])
            self.card(primary["id"])
            # Link via the source note so case/journal visibility checks remain in force.
            job=case_nodes._create_note_task(db,p,actor,primary["id"],primary["fileId"],"inv-"+rid,
                  {"title":"核对调查断点并补充材料","dueDate":d.get("dueDate"),"nodeTitle":"调查补证",
                   "assigneeId":d.get("assigneeId")})
            db.execute("UPDATE inv_edges SET taskId=?,version=version+1 WHERE id=?",(job["taskId"],rid))
            return dict(job,id=rid)
        else:
            raise ApiError(400,"未知调查操作")
        if action in ("edge","revise","match"):
            detail=(state+" · "+reason) if action=="match" else (kind+" · "+state+" · "+summary)
            if action!="match" and kind=="合同拟投":
                if contract_ref:
                    detail+=" · "+contract_ref
                if amount:
                    detail+=" · "+CONTRACT_AMOUNT_BASES[basis]+" "+amount+" "+currency
            sources=([a["noteId"],b["noteId"]] if action=="match"
                     else support+counter+[left["noteId"],right["noteId"]])
            db.execute("INSERT INTO inv_changes(project,objectId,actor,at,action,detail,sourceIds) VALUES(?,?,?,?,?,?,?)",
                       (p,rid,actor["name"],now,action,detail,_json(sources)))
        business.append_audit(db,actor,"investigation."+action,p,rid)
        return {"id":rid}

    def report(self, view_id):
        v=_require(self.views,view_id)
        findings=[]; gaps=[];versions=[]
        for eid in v["selection"]:
            e=self.edges[eid]
            a,b=self.entities[e["leftId"]],self.entities[e["rightId"]]
            refs=[dict({k:r[k] for k in ("fileId","etag","location","quote","counter","stale")},noteId=r["id"])
                  for r in e["refs"]]
            for subj in (a,b):
                card=self.cards[subj["noteId"]]
                ref={k:card[k] for k in ("fileId","etag","location","quote","stale")}
                if not any(all(x.get(k)==value for k,value in ref.items()) for x in refs):
                    refs.append(dict(ref,counter=False,noteId=card["id"]))
            status="需重核" if e["stale"] else e["state"]
            findings.append({"text":f"{a['name']} → {b['name']} · {e['kind']}：{e['summary']}",
                             "refs":refs,"status":status,"edgeId":eid})
            versions.append([eid,e["version"],self.canonical[a["id"]],self.canonical[b["id"]]])
            if e["gap"]: gaps.append(e["gap"])
        revision=hashlib.sha256(_json([v,findings,gaps,versions]).encode()).hexdigest()
        return dict(title=v["title"],findings=findings,gaps=gaps,revision=revision)


def report_sources(db, actor, project, view_id):
    _,current=_internal(db,actor,project)
    files=_files(db,project,current)
    with business._transaction(db):
        _,current=_internal(db,actor,project)
        return Investigation(db,current,project,files).report(view_id)


def task_edges(db, actor, project, files):
    """Links for the already-authorized case board, using its current folder snapshot."""
    if actor["role"]=="client" or not db.execute(
            "SELECT 1 FROM inv_edges WHERE project=? AND taskId IS NOT NULL LIMIT 1",(project,)).fetchone():
        return {}
    return {edge["taskId"]:edge["id"] for edge in Investigation(db,actor,project,files).edges.values()
            if edge["taskId"]}


def dispatch(db, user, method, data):
    project=_text(data,"projectId",128)
    if method not in ("GET","POST"): raise ApiError(405,"请求方式无效")
    write=method=="POST"
    with business._transaction(db):
        _,initial=_internal(db,user,project,write)
    files=_files(db,project,initial)
    with business._transaction(db,write):
        scope,actor=_internal(db,user,project,write)
        if (write or "expectedActorId" in data) and data.get("expectedActorId")!=actor["id"]:
            raise ApiError(409,"账号已切换，请刷新")
        graph=Investigation(db,actor,project,files)
        if not write:
            return graph.snapshot(scope,data)
        request=_text(data,"requestId",100)
        digest=hashlib.sha256(_json(data).encode()).hexdigest()
        replay=db.execute("SELECT * FROM inv_requests WHERE project=? AND actor=? AND key=?",
                          (project,actor["id"],request)).fetchone()
        if replay:
            if replay["digest"]!=digest: raise ApiError(409,"请求编号已用于另一项操作")
            return json.loads(replay["response"])
        result=graph.write(data)
        db.execute("INSERT INTO inv_requests VALUES(?,?,?,?,?)",(project,actor["id"],request,digest,_json(result)))
        return result
