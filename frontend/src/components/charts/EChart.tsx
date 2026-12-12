// ECharts 画布（按需引入、单独分块懒加载）：主题从设计令牌读，深浅切换时重画；导出 PNG 用同一实例。
import {
  BarChart, CustomChart, FunnelChart, GaugeChart, HeatmapChart, LineChart, PieChart, RadarChart,
  SankeyChart, ScatterChart, SunburstChart, TreemapChart,
} from "echarts/charts";
import {
  AriaComponent, CalendarComponent, DataZoomComponent, GridComponent, LegendComponent,
  MarkLineComponent, MarkPointComponent, RadarComponent, TitleComponent, TooltipComponent, VisualMapComponent,
} from "echarts/components";
import * as echarts from "echarts/core";
import { LabelLayout, UniversalTransition } from "echarts/features";
import { CanvasRenderer } from "echarts/renderers";
import { forwardRef, useEffect, useEffectEvent, useImperativeHandle, useRef, useState } from "react";

import { chartHeight, chartOption, type ChartSpec, type ChartTheme } from "./chartOption";
import { echartsLocale } from "./echartsLocale";
import { currentLanguage } from "../../i18n";
import type { NumberStyle } from "../../numbers";

echarts.use([
  BarChart, CustomChart, FunnelChart, GaugeChart, HeatmapChart, LineChart, PieChart, RadarChart,
  SankeyChart, ScatterChart, SunburstChart, TreemapChart, AriaComponent, CalendarComponent, DataZoomComponent,
  GridComponent, LegendComponent, MarkLineComponent, MarkPointComponent,
  RadarComponent, TitleComponent, TooltipComponent, VisualMapComponent, LabelLayout, UniversalTransition, CanvasRenderer,
]);

function readTheme(): ChartTheme {
  const css = getComputedStyle(document.documentElement);
  const v = (name: string) => css.getPropertyValue(name).trim();
  // 不透明色阶能让父、子矩形的底色保持一致，标签对比度不随嵌套层数变化。
  const treeRamp = [v("--bg-overlay"), v("--viz-1")];
  return {
    treeColors: [echarts.color.lerp(0.12, treeRamp), echarts.color.lerp(0.52, treeRamp)], treeText: v("--text-primary"),
    series: [1, 2, 3, 4, 5, 6, 7, 8].map((i) => v(`--viz-${i}`)), neutral: v("--viz-neutral"), good: v("--ok"), bad: v("--danger"),
    grid: v("--viz-grid"), axis: v("--viz-axis"), text: v("--text-secondary"), muted: v("--text-tertiary"),
    surface: v("--bg-overlay"), raised: v("--bg-raised"), font: v("--font-sans"), mono: v("--font-mono"),
  };
}

/** 主题跟随 <html data-theme> 变化。 */
function useTheme(): ChartTheme {
  const [theme, setTheme] = useState(readTheme);
  useEffect(() => {
    const observer = new MutationObserver(() => setTheme(readTheme()));
    observer.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme", "class"] });
    return () => observer.disconnect();
  }, []);
  return theme;
}

/** 跟随系统“减少动态效果”偏好关闭图表动画。 */
function useReducedMotion(): boolean {
  const [reduced, setReduced] = useState(() =>
    typeof window !== "undefined" && typeof window.matchMedia === "function"
      ? window.matchMedia("(prefers-reduced-motion: reduce)").matches
      : false,
  );
  useEffect(() => {
    if (typeof window === "undefined" || typeof window.matchMedia !== "function") return;
    const mq = window.matchMedia("(prefers-reduced-motion: reduce)");
    const onChange = (e: MediaQueryListEvent) => setReduced(e.matches);
    setReduced(mq.matches);
    mq.addEventListener("change", onChange);
    return () => mq.removeEventListener("change", onChange);
  }, []);
  return reduced;
}

/** note：图上画不出、只在图下以文字给出的标注；下载 PNG 时一并画进图片底部，图片单独拿出去也不丢信息。 */
export type EChartHandle = { png: (note?: string) => Promise<string | null> };

const RATIO = 2;

/** 把文字说明按宽度折行后画在图片底部。 */
async function withNote(url: string, note: string, background: string, theme: ChartTheme): Promise<string> {
  const image = new Image();
  await new Promise<void>((resolve, reject) => { image.onload = () => resolve(); image.onerror = reject; image.src = url; });
  const size = 12 * RATIO, line = 18 * RATIO, pad = 12 * RATIO;
  const probe = document.createElement("canvas").getContext("2d")!;
  probe.font = `${size}px ${theme.font}`;
  const lines: string[] = [];
  let current = "";
  for (const char of note) {
    if (current && probe.measureText(current + char).width > image.width - pad * 2) { lines.push(current); current = ""; }
    current += char;
  }
  if (current) lines.push(current);
  const canvas = document.createElement("canvas");
  canvas.width = image.width;
  canvas.height = image.height + pad + lines.length * line;
  const ctx = canvas.getContext("2d")!;
  ctx.fillStyle = background;
  ctx.fillRect(0, 0, canvas.width, canvas.height);
  ctx.drawImage(image, 0, 0);
  ctx.fillStyle = theme.text;
  ctx.font = `${size}px ${theme.font}`;
  ctx.textBaseline = "top";
  lines.forEach((text, i) => ctx.fillText(text, pad, image.height + pad / 2 + i * line));
  return canvas.toDataURL("image/png");
}

// fill：高度由容器决定（看板卡片、放大查看），否则按规格的推荐高度
const EChart = forwardRef<EChartHandle, {
  spec: ChartSpec;
  style: NumberStyle;
  label: string;
  fill?: boolean;
  onSelectIndex?: (index: number) => void;
}>(function EChart({ spec, style, label, fill = false, onSelectIndex }, ref) {
  const host = useRef<HTMLDivElement>(null);
  const chart = useRef<echarts.ECharts | null>(null);
  const [size, setSize] = useState<{ width: number; height: number }>();
  const theme = useTheme();
  const reducedMotion = useReducedMotion();
  const selectIndex = useEffectEvent(({ componentType, dataIndex }: echarts.ECElementEvent) => {
    if (componentType === "series" && Number.isInteger(dataIndex) && dataIndex >= 0) {
      onSelectIndex?.(dataIndex);
    }
  });

  useEffect(() => {
    if (!host.current) return;
    const instance = echarts.init(host.current, undefined, { renderer: "canvas", locale: echartsLocale(currentLanguage()) });
    chart.current = instance;
    instance.on("click", selectIndex);
    setSize({ width: instance.getWidth(), height: instance.getHeight() });
    let timer: ReturnType<typeof setTimeout>;
    const resize = new ResizeObserver(([entry]) => {
      clearTimeout(timer);
      const { width, height } = entry.contentRect;
      if (width === instance.getWidth() && height === instance.getHeight()) return;
      timer = setTimeout(() => {
        instance.resize({ width, height });
        setSize({ width, height });
      }, 80);
    });
    resize.observe(host.current);
    return () => {
      clearTimeout(timer);
      resize.disconnect();
      instance.off("click", selectIndex);
      instance.dispose();
      chart.current = null;
    };
  }, []);

  useEffect(() => {
    const instance = chart.current;
    if (!instance || !size) return;
    const opt = chartOption(spec, style, theme, size);
    if (reducedMotion) {
      opt.animation = false;
      // 矩形树图等系列自带动画默认值，需同时覆盖系列。
      for (const series of opt.series) series.animation = false;
    }
    // 保留画布上的上一帧以便切图形变，同时移除新规格里用不到的轴、图例和坐标系。
    instance.setOption(opt, { replaceMerge: [
      "series", "grid", "xAxis", "yAxis", "legend", "tooltip", "title", "visualMap",
      "calendar", "radar", "dataZoom", "axisPointer",
    ] });
  }, [spec, style, theme, reducedMotion, size]);

  useImperativeHandle(ref, () => ({
    png: async (note?: string) => {
      const background = getComputedStyle(document.documentElement).getPropertyValue("--bg-base").trim();
      const url = chart.current?.getDataURL({ type: "png", pixelRatio: RATIO, backgroundColor: background }) ?? null;
      return url && note ? withNote(url, note, background, theme) : url;
    },
  }), [theme]);

  return <div ref={host} className={`av-echart${fill ? " av-echart--fill" : ""}`} role="img" aria-label={label}
    style={fill ? undefined : { height: chartHeight(spec) }} />;
});

export default EChart;
