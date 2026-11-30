export type AssetView = "flow" | "asset" | "valuation";

export type RegisterRow = {
  id: string;
  projectId: string;
  type: string;
  title: string;
  status: string;
  date: string;
  fromParty: string;
  toParty: string;
  amount: string;
  auctionAmount: string;
  transferRef: string;
  cashDirection: string;
  source: string;
  notes: string;
  aiDraft?: boolean;
  cashConflict?: boolean;
  cashReviewReason?: string;
};

export type FlowKind = "expense" | "income";
export type GraphNode = {id: string; label: string; depth: number};
export type Movement = {
  id: string; from: GraphNode; to: GraphNode; amount: bigint;
  direction: FlowKind; source: string; date: string; title: string; rowId?: string; assetId?: string;
};
export type FlowEdge = {id: string; from: GraphNode; to: GraphNode; amount: bigint; movements: Movement[]};
export type PendingFlow = {id: string; title: string; reason: string};

export function cents(value: string): bigint | null {
  const parts = /^\+?(\d{1,18})(?:\.(\d{1,2}))?$/.exec(value.trim());
  if (!parts) return null;
  return BigInt(parts[1]) * 100n + BigInt((parts[2] || "").padEnd(2, "0"));
}

export function yuan(value: bigint): string {
  const fraction = value % 100n;
  return (value / 100n).toLocaleString("zh-CN") + (fraction ? "." + String(fraction).padStart(2, "0") : "");
}

export function registerFlows(rows: RegisterRow[]) {
  const movements: Movement[] = [];
  const pending: PendingFlow[] = [];
  const uniqueRows = Array.from(new Map(rows.filter(row => row.type === "flow" && !row.aiDraft)
    .map(row => [row.id, row])).values());
  const counts = new Map<string, number>();
  const key = (row: RegisterRow) => JSON.stringify([row.projectId, row.transferRef.trim() || [
    row.date, row.fromParty.trim(), row.toParty.trim(), cents(row.amount)?.toString(), row.status,
  ]]);
  for (const row of uniqueRows) counts.set(key(row), (counts.get(key(row)) || 0) + 1);
  for (const row of uniqueRows) {
    const amount = cents(row.amount);
    const direction = row.status === "实付" ? "expense" : row.status === "实收" ? "income" : null;
    const from = row.fromParty.trim();
    const to = row.toParty.trim();
    let reason = row.cashReviewReason || "";
    if (!reason && (row.cashConflict || (direction && row.cashDirection && row.cashDirection !== direction))) reason = "收付口径有冲突";
    if (!reason && !direction) reason = "收付状态待核";
    if (!reason && (!from || !to)) reason = "交易主体待补";
    if (!reason && (amount === null || amount <= 0n)) reason = "交易金额待核";
    if (!reason && (counts.get(key(row)) || 0) > 1) reason = row.transferRef.trim() ? "流水编号重复" : "同日同额，待核流水编号";
    if (reason || !direction || amount === null) {
      pending.push({id: row.id, title: row.title, reason});
      continue;
    }
    // Payer and recipient are distinct roles. Two ledger legs do not alone prove a downstream investment.
    movements.push({id: row.id, rowId: row.id, title: row.title, source: row.source, date: row.date, direction, amount,
      from: {id: "payer:" + from, label: from, depth: 0}, to: {id: "payee:" + to, label: to, depth: 1}});
  }
  return {movements, pending};
}

export function groupEdges(items: Movement[], direction: FlowKind): FlowEdge[] {
  const byPair = new Map<string, FlowEdge>();
  for (const item of items) {
    if (item.direction !== direction) continue;
    const id = JSON.stringify([item.from.id, item.to.id]);
    const group = byPair.get(id) || {id, from: item.from, to: item.to, amount: 0n, movements: []};
    group.amount += item.amount;
    group.movements.push(item);
    byPair.set(id, group);
  }
  return Array.from(byPair.values()).sort((a,b) => a.from.depth - b.from.depth || a.from.label.localeCompare(b.from.label,"zh-CN")
    || a.to.label.localeCompare(b.to.label,"zh-CN"));
}

export type AssetEvent = {date: string; name: string; source: string; detail?: string; rowId?: string};
export type Price = {name: string; amount: bigint | null; date: string; source: string; rowId?: string};
export type AssetObject = {
  id: string; name: string; status: string; events: AssetEvent[]; prices: Price[]; notes?: string;
  recovery?: {projected: bigint; received: bigint; basis: string; receipt: string};
};
type DemoProduct = {id: string; name: string; assets: AssetObject[]; movements: Movement[]; pending: PendingFlow[]};

function samplePayment(id: string, from: GraphNode, to: GraphNode, amount: number, date: string,
  source: string, assetId?: string, direction: FlowKind = "expense"): Movement {
  return {id, from, to, amount: BigInt(amount) * 100n, date, source, assetId, direction, title: source};
}
const node = (id: string, label: string, depth: number): GraphNode => ({id, label, depth});
const product = node("trust", "南湾产业一号", 0);
const pool = node("pool", "南湾投资计划", 1);
const company = node("projectco", "景河项目公司", 2);
const warehouse = node("warehouse", "一号仓储园", 3);
const shops = node("shops", "东区商铺", 3);
const plant = node("plant", "北岸厂房", 2);
const haicheng = node("haicheng", "海城更新二号", 0);
const renewal = node("renewal", "北岸更新公司", 1);
const demoPrice = (name: string, amount: number, date: string, source: string): Price => (
  {name, amount: BigInt(amount) * 100n, date, source});
const missingPrice = (name: string): Price => ({name, amount: null, date: "", source: ""});

export const demoProducts: DemoProduct[] = [{
  id: "demo-nanwan", name: "南湾产业一号", movements: [
    samplePayment("tr-1", product, pool, 10000000, "2022-04-15", "投资划款回单 NW-01"),
    samplePayment("tr-2", pool, company, 8000000, "2022-04-21", "项目公司收款回单 NW-02"),
    samplePayment("tr-3", company, warehouse, 5000000, "2022-04-25", "仓储项目工程付款回单 NW-03", "warehouse"),
    samplePayment("tr-4", company, shops, 3000000, "2022-04-28", "商铺购置付款回单 NW-04", "shops"),
    samplePayment("tr-5", node("buyer", "仓储园买受人", 0), node("custody", "处置款监管账户", 1),
      700000, "2026-10-13", "成交首期款回单 NW-05", "warehouse", "income"),
  ], pending: [{id: "sample-unresolved", title: "投资计划后续投向", reason: "尚缺受托支付明细"}],
  assets: [{
    id: "warehouse", name: "一号仓储园", status: "分期收款", events: [
      {name: "资产披露", date: "2026-06-16", source: "资产清单第 4 项"},
      {name: "评估完成", date: "2026-07-24", source: "仓储园评估报告，基准日 6 月 30 日"},
      {name: "挂牌拍卖", date: "2026-08-20", source: "第一次拍卖公告"},
      {name: "成交", date: "2026-09-25", source: "成交确认书"},
      {name: "首期款到账", date: "2026-10-13", source: "监管账户回单 NW-05", detail: "到账 700,000 元。剩余价款待收。"},
    ], recovery: {
      projected: 310000000n, received: 70000000n,
      basis: "按成交价 350 万元扣预计处置费用 40 万元测算，尚未作受偿分配。",
      receipt: "监管账户首期款回单 NW-05",
    }, prices: [demoPrice("评估参考价",4600000,"2026-06-30","仓储园评估报告"),demoPrice("起拍价",3200000,"2026-08-20","第一次拍卖公告"),
      demoPrice("成交价",3500000,"2026-09-25","成交确认书")],
  }, {
    id: "shops", name: "东区商铺", status: "待核权属", events: [
      {name: "资产披露", date: "2026-06-16", source: "资产清单第 5 项"},
      {name: "申请调取权属材料", date: "2026-07-02", source: "材料调取函"},
    ], prices: [missingPrice("评估参考价"),missingPrice("起拍价"),missingPrice("成交价")],
  }],
}, {
  id: "demo-haicheng", name: "海城更新二号", movements: [
    samplePayment("hc-1", haicheng, renewal, 6800000, "2023-03-07", "投资付款回单 HC-01"),
    samplePayment("hc-2", renewal, plant, 4200000, "2023-04-11", "厂房改造支付回单 HC-02", "plant"),
  ], pending: [], assets: [{id:"plant",name:"北岸厂房",status:"已挂牌",events:[
    {name:"评估完成",date:"2026-08-10",source:"厂房评估报告"},
    {name:"挂牌拍卖",date:"2026-09-15",source:"拍卖公告"},
  ],prices:[demoPrice("评估参考价",5000000,"2026-07-31","厂房评估报告"),demoPrice("起拍价",3500000,"2026-09-15","拍卖公告"),missingPrice("成交价")]}],
}];
