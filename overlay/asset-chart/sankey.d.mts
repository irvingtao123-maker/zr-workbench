type ChartHit = {dataType?: "node" | "edge"; data?: {id?: string}; name?: string};
type Chart = {
  setOption: (option: object, replace?: boolean) => void;
  on: (event: "click", handler: (params: ChartHit) => void) => void;
  off: (event: "click") => void;
  resize: () => void;
  dispose: () => void;
};
export function init(dom: HTMLElement, theme: undefined, options: {renderer: "svg"}): Chart;
