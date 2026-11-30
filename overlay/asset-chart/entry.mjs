import { init, use } from "echarts/core";
import { SankeyChart } from "echarts/charts";
import { SVGRenderer } from "echarts/renderers";

use([SankeyChart, SVGRenderer]);
export { init };
