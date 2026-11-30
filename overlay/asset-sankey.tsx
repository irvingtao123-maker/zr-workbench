"use client";

import { useEffect, useRef, useState } from "react";
import type { FlowEdge, GraphNode } from "./asset-register";

const tones = ["#285c58", "#467382", "#7f8063", "#987150"];

export default function AssetSankey({edges, selected, onChoose, minorDigits=2}: {
  edges: FlowEdge[]; selected: string; onChoose: (edge: FlowEdge) => void; minorDigits?:number;
}) {
  const host = useRef<HTMLDivElement>(null);
  const [failed, setFailed] = useState(false);
  const click = useRef(onChoose);
  useEffect(() => { click.current = onChoose; }, [onChoose]);
  const chartRef = useRef<ReturnType<typeof import("./asset-chart/sankey.mjs").init> | null>(null);
  const optionRef = useRef<object>({});
  const edgeRef = useRef<FlowEdge[]>([]);
  const nodes = new Map<string, GraphNode>();
  edges.forEach(edge => {nodes.set(edge.from.id, edge.from); nodes.set(edge.to.id, edge.to);});
  const maxDepth = Math.max(1, ...Array.from(nodes.values(), item => item.depth));
  const columnCount = Array.from(nodes.values()).reduce<number[]>((result, item) => {
    result[item.depth] = (result[item.depth] || 0) + 1;
    return result;
  }, []);
  const height = Math.max(190, Math.min(440, Math.max(...columnCount) * 52 + 36));

  useEffect(() => {
    if (!host.current) return;
    const container = host.current;
    let mounted = true;
    let observer: ResizeObserver | undefined;
    void import("./asset-chart/sankey.mjs").then(({init}) => {
      if (!mounted) return;
      const chart = init(container, undefined, {renderer: "svg"});
      chartRef.current = chart;
      chart.setOption(optionRef.current, true);
      chart.on("click", hit => {
        const id = hit.data?.id;
        const currentEdges = edgeRef.current;
        const edge = hit.dataType === "edge" ? currentEdges.find(item => item.id === id)
          : currentEdges.find(item => item.from.id === id || item.to.id === id);
        if (edge) click.current(edge);
      });
      observer = new ResizeObserver(() => chart.resize());
      observer.observe(container);
    }).catch(() => { if (mounted) setFailed(true); });
    return () => {
      mounted = false;
      observer?.disconnect();
      chartRef.current?.dispose();
      chartRef.current = null;
    };
  }, []);

  useEffect(() => {
    const names = new Map<string, GraphNode>();
    edges.forEach(edge => {names.set(edge.from.id, edge.from); names.set(edge.to.id, edge.to);});
    const option = {
      animation: false,
      series: [{
        type: "sankey", left: 12, right: 12, top: 14, bottom: 14,
        nodeWidth: 12, nodeGap: 18, draggable: false, nodeAlign: "justify",
        emphasis: {focus: "adjacency"}, layoutIterations: 48,
        label: {fontSize: 12, fontFamily: "PingFang SC, Microsoft YaHei, sans-serif", color: "#1c393a",
          backgroundColor: "rgba(255,255,255,.9)", padding: [2,3], lineHeight: 16, overflow: "truncate", width: 110,
          formatter: (param: {name: string}) => names.get(param.name)?.label || ""},
        data: Array.from(names.values()).map(node => ({id: node.id, name: node.id, depth: node.depth,
          itemStyle: {color: tones[node.depth % tones.length]}, label: {position: node.depth === maxDepth ? "left" : "right"}})),
        links: edges.map(edge => ({id: edge.id, source: edge.from.id, target: edge.to.id,
          value: Number(edge.amount) / (10 ** minorDigits),
          lineStyle: {color: "source", opacity: edge.id === selected ? 0.7 : 0.26, curveness: 0.5}})),
      }],
    };
    edgeRef.current = edges;
    optionRef.current = option;
    chartRef.current?.setOption(option, true);
  }, [edges, selected, maxDepth, minorDigits]);
  return failed ? <p role="status" className="aw-empty">图形未能加载，可在下方路径明细查看。</p>
    : <div className="aw-graph-scroll" tabIndex={0} role="region" aria-label="资金桑基图，明细见下方交易路径">
      <div ref={host} aria-hidden="true" style={{height, minWidth: (maxDepth+1)*133}}/>
    </div>;
}
