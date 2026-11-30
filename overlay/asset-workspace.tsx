"use client";

import { useId, useMemo, useState } from "react";
import type { ReactNode } from "react";
import { ArrowRight, ChevronLeft, ChevronRight, FileText, GitFork } from "lucide-react";
import AssetSankey from "./asset-sankey";
import { cents, demoProducts, groupEdges, registerFlows, yuan } from "./asset-register";
import type { AssetObject, AssetView, FlowEdge, FlowKind, Movement, PendingFlow, RegisterRow } from "./asset-register";
import "./asset-workspace.css";

type WorkspaceProps<T extends RegisterRow> = {
  view: AssetView; projectId: string; entries: T[]; demo: boolean;
  onInspect: (entry: T) => void; children?: ReactNode;
};
const PAGE_SIZE = 8;

function Evidence({source, rowId, open}: {source: string; rowId?: string; open: (id: string) => void}) {
  return rowId
    ? <button type="button" className="aw-evidence" onClick={() => open(rowId)}><FileText size={14} aria-hidden="true"/>{source || "查看台账记录"}</button>
    : <span className="aw-source"><FileText size={14} aria-hidden="true"/>{source || "未附凭证"}</span>;
}

function Flow({movements, pending, sample, open, focusAsset}: {
  movements: Movement[]; pending: PendingFlow[]; sample: boolean;
  open: (id: string) => void; focusAsset: (id: string) => void;
}) {
  const [preferredDirection, setDirection] = useState<FlowKind>("expense");
  const directions = useMemo(() => new Set(movements.map(item => item.direction)), [movements]);
  const direction = directions.has(preferredDirection) ? preferredDirection : directions.has("income") ? "income" : "expense";
  const [rawPage, setPage] = useState(0);
  const [selection, setSelection] = useState("");
  const [query, setQuery] = useState("");
  const searchId = useId();
  const routes = useMemo(() => groupEdges(movements, direction), [movements, direction]);
  const search = query.trim().toLowerCase();
  const matches = useMemo(() => routes.filter(edge => !search ||
    [edge.from.label, edge.to.label, ...edge.movements.map(item => item.title)].some(label => label.toLowerCase().includes(search))),
  [routes, search]);
  const pageCount = Math.ceil(matches.length / PAGE_SIZE);
  const page = Math.min(rawPage, Math.max(0, pageCount - 1));
  const pageRoutes = useMemo(() => matches.slice(page*PAGE_SIZE,(page+1)*PAGE_SIZE), [matches, page]);
  const active = pageRoutes.find(edge => edge.id === selection) || pageRoutes[0];
  function choose(edge: FlowEdge) {
    setSelection(edge.id);
    const assetIds = new Set(edge.movements.map(item => item.assetId).filter((id):id is string => !!id));
    if (assetIds.size === 1) focusAsset([...assetIds][0]);
  }
  function switchDirection(value: FlowKind) {
    setDirection(value); setPage(0); setSelection(""); setQuery("");
  }
  return <>
    <div className="aw-heading"><h2>资金流向</h2>{directions.size > 0 && <div className="aw-switch" role="group" aria-label="收付方向">
      {(["expense","income"] as const).map(value => <button type="button" key={value}
        disabled={!directions.has(value)} aria-pressed={value === direction} onClick={() => switchDirection(value)}>{value === "expense" ? "实付" : "实收"}</button>)}
    </div>}</div>
    {routes.length > PAGE_SIZE || (routes.length > 0 && query) ? <div className="aw-find"><label htmlFor={searchId}>查交易路径</label>
      <input type="search" id={searchId} value={query} onChange={e => {setQuery(e.target.value);setPage(0);}} placeholder="主体或交易摘要"/>
    </div> : null}
    {active ? <>
      <div className="aw-chart-caption"><span>{sample && direction === "expense" ? "产品投向" : "付款方 → 收款方"}</span>
        <span>线宽按金额 · 元</span></div>
      <AssetSankey edges={pageRoutes} selected={active.id} onChoose={choose}/>
      <div className="aw-flow-bottom">
        <div className="aw-paths"><h3>交易路径 <small>{matches.length}</small></h3>
          {pageRoutes.map(edge => <button type="button" key={edge.id} className="aw-path"
            aria-pressed={edge.id === active.id} onClick={() => choose(edge)}>
            <span>{edge.from.label} <ArrowRight size={12} aria-hidden="true"/> {edge.to.label}</span>
            <strong>{yuan(edge.amount)}</strong></button>)}
          {pageCount>1 && <div className="aw-pages">
            <button type="button" aria-label="上一页路径" disabled={page===0} onClick={() => setPage(page-1)}><ChevronLeft size={16}/></button>
            <span>{page + 1} / {pageCount}</span>
            <button type="button" aria-label="下一页路径" disabled={page===pageCount-1} onClick={() => setPage(page+1)}><ChevronRight size={16}/></button>
          </div>}
        </div>
        <section className="aw-proof"><h3>交易依据 <small>{active.movements.length} 笔</small></h3>
          <div className="aw-pair">{active.from.label}<ArrowRight size={13} aria-hidden="true"/>{active.to.label}</div>
          <ul>{active.movements.map(item => <li key={item.id}>
            <div><time>{item.date || "日期待补"}</time><b>{yuan(item.amount)} 元</b></div>
            <Evidence rowId={item.rowId} source={item.source} open={open}/>
          </li>)}</ul>
        </section>
      </div>
    </> : <div className="aw-flow-empty" role="status">
      <GitFork size={36} strokeWidth={1.35} aria-hidden="true"/>
      <span>{routes.length ? "未找到匹配的交易路径" : "暂无已核实的资金流向"}</span>
    </div>}
    {pending.length>0 && <details className="aw-pending"><summary>待核线索 <span>{pending.length}</span></summary>
      <ul>{pending.map(item => <li key={item.id}>{sample ? item.title :
        <button type="button" className="pw-link" onClick={() => open(item.id)}>{item.title}</button>}<span>{item.reason}</span></li>)}</ul>
    </details>}
  </>;
}

function AssetDetails({view, item, open}: {view: "asset" | "valuation"; item: AssetObject; open: (id: string) => void}) {
  const maximum = item.prices.reduce((largest, price) => price.amount !== null && price.amount > largest ? price.amount : largest, 0n);
  return view === "asset" ? <section>
    <div className="aw-heading"><h2>处置进度</h2><span className="aw-status">{item.status}</span></div>
    <ol className="aw-timeline">{item.events.map((event, index) => <li key={index}>
      <time>{event.date || "日期待补"}</time><div><h3>{event.name}</h3>
      <Evidence source={event.source} rowId={event.rowId} open={open}/>
      {event.detail && <p>{event.detail}</p>}</div></li>)}</ol>
  </section> : <section>
    <div className="aw-heading"><h2>价格对比</h2><small>人民币元</small></div>
    <ul className="aw-prices">{item.prices.map((price,i) => <li key={price.name}>
      <div className="aw-price-title"><h3>{price.name}</h3><strong>{price.amount === null ? "未登记" : yuan(price.amount)}</strong></div>
      <div className="aw-bar" aria-hidden="true"><i data-tone={i}
        style={{width: (maximum && price.amount !== null ? Number(price.amount*10000n/maximum)/100 : 0) + "%"}}/></div>
      {price.amount !== null && <div className="aw-price-source">{price.date && <time>{price.date}</time>}<Evidence source={price.source} rowId={price.rowId} open={open}/></div>}
    </li>)}</ul>
    {item.notes && <p className="aw-notes">{item.notes}</p>}
    {item.recovery && <dl className="aw-recovery"><div><dt>预计处置净额</dt>
      <dd>{yuan(item.recovery.projected)} 元<small>{item.recovery.basis}</small></dd></div>
      <div><dt>实际到账</dt><dd>{yuan(item.recovery.received)} 元<small>{item.recovery.receipt}</small></dd></div></dl>}
  </section>;
}

function recordedAsset(row: RegisterRow): AssetObject {
  const price = (name: string, value: string, date = "") => ({name, amount: cents(value), date, source: row.source, rowId: row.id});
  return {
    id: row.id, name: row.title, status: row.status || "待核实",
    events: [{name: row.status || "已登记", date: row.date, source: row.source, detail: row.notes, rowId:row.id}],
    prices: [price("评估参考价",row.amount,row.date),price("起拍价",row.auctionAmount),price("成交价","")], notes: row.notes,
  };
}

export default function AssetWorkspace<T extends RegisterRow>({view, projectId, entries, demo, onInspect, children}: WorkspaceProps<T>) {
  const [productKey,setProductKey] = useState(demoProducts[0].id);
  const [exampleAsset,setExampleAsset] = useState("");
  const [actualAsset,setActualAsset] = useState("");
  const product = demoProducts.find(item => item.id === productKey) || demoProducts[0];
  const scoped = useMemo(() => entries.filter(row => projectId && row.projectId === projectId && !row.aiDraft), [entries,projectId]);
  const flowModel = useMemo(() => registerFlows(scoped), [scoped]);
  const objects = useMemo(() => demo ? product.assets : scoped.filter(row => row.type === view).map(recordedAsset),
    [demo, product, scoped, view]);
  const active = objects.find(item => item.id === (demo ? exampleAsset : actualAsset)) || objects[0];
  const open = (id:string) => { const row = scoped.find(item => item.id === id); if (row) onInspect(row); };
  return <div className="pw-stack">
    <section className="pw-panel aw-workspace">
      {(demo || (view !== "flow" && active)) && <div className="aw-toolbar">
        {demo && <label>示例产品<select value={product.id} onChange={e => {setProductKey(e.target.value);setExampleAsset("");}}>
          {demoProducts.map(p => <option key={p.id} value={p.id}>{p.name}（虚构）</option>)}</select></label>}
        {view !== "flow" && active && <label>{view === "valuation" && !demo ? "估值记录" : "资产"}<select
          value={active.id} onChange={e => (demo ? setExampleAsset : setActualAsset)(e.target.value)}>
          {objects.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}</select></label>}
      </div>}
      {view === "flow" ? <Flow
        key={demo ? "demo:" + product.id : "project:" + projectId} movements={demo ? product.movements : flowModel.movements}
        pending={demo ? product.pending : flowModel.pending} open={open} sample={demo} focusAsset={setExampleAsset}/>
        : active ? <AssetDetails view={view} item={active} open={open}/> : <p className="aw-empty">
          {view === "asset" ? "暂无资产处置记录" : "暂无估值记录"}</p>}
    </section>
    {!demo && children}
  </div>;
}
