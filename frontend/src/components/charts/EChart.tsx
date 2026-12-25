// ECharts 画布（按需引入、单独分块懒加载）：主题从设计令牌读，注册为 avelis-light / avelis-dark，深浅切换时重新 init；导出 PNG 用同一实例。
// 可选：横轴类目 / 时间的区间框选（onBrush）与事件标注（events）。
import {
  BarChart, CustomChart, FunnelChart, GaugeChart, HeatmapChart, LineChart, PieChart, RadarChart,
  SankeyChart, ScatterChart, SunburstChart, TreemapChart,
} from "echarts/charts";
import {
  AriaComponent, BrushComponent, CalendarComponent, DataZoomComponent, GridComponent, LegendComponent,
  MarkLineComponent, MarkPointComponent, RadarComponent, TitleComponent, ToolboxComponent, TooltipComponent, VisualMapComponent,
} from "echarts/components";
import * as echarts from "echarts/core";
import { LabelLayout, UniversalTransition } from "echarts/features";
import { CanvasRenderer } from "echarts/renderers";
import { forwardRef, useEffect, useEffectEvent, useImperativeHandle, useMemo, useRef, useState } from "react";

import {
  brushRange, chartHeight, chartOption, echartsTheme,
  type BrushRange, type ChartEvent, type ChartSpec, type ChartTheme,
} from "./chartOption";
import { echartsLocale } from "./echartsLocale";
import { currentLanguage } from "../../i18n";
import type { NumberStyle } from "../../numbers";

echarts.use([
  BarChart, CustomChart, FunnelChart, GaugeChart, HeatmapChart, LineChart, PieChart, RadarChart,
  SankeyChart, ScatterChart, SunburstChart, TreemapChart, AriaComponent, BrushComponent, CalendarComponent, DataZoomComponent,
  GridComponent, LegendComponent, MarkLineComponent, MarkPointComponent,
  RadarComponent, TitleComponent, ToolboxComponent, TooltipComponent, VisualMapComponent, LabelLayout, UniversalTransition, CanvasRenderer,
]);

function readTheme(): ChartTheme {
  const root = document.documentElement;
  const css = getComputedStyle(root);
  const v = (name: string) => css.getPropertyValue(name).trim();
  return {
    mode: root.dataset.theme === "light" ? "light" : "dark",
    series: [1, 2, 3, 4, 5, 6, 7, 8].map((i) => v(`--viz-${i}`)),
    seq: [1, 2, 3, 4, 5, 6].map((i) => v(`--viz-seq-${i}`)),
    div: { neg: v("--viz-div-neg"), negSoft: v("--viz-div-neg-soft"), mid: v("--viz-div-mid"),
      posSoft: v("--viz-div-pos-soft"), pos: v("--viz-div-pos") },
    treeText: v("--text-primary"), neutral: v("--viz-neutral"), good: v("--ok"), bad: v("--danger"),
    warn: v("--warn"), accent: v("--accent"),
    grid: v("--viz-grid"), axis: v("--viz-axis"), text: v("--text-secondary"), muted: v("--text-tertiary"),
    surface: v("--bg-overlay"), raised: v("--bg-raised"), shadow: v("--shadow-overlay"),
    font: v("--font-sans"), mono: v("--font-mono"),
  };
}

/** 读令牌并把当前深浅模式注册成 ECharts 主题（每次重新注册，保证取到的是最新的令牌值）。 */
function loadTheme(): ChartTheme {
  const theme = readTheme();
  echarts.registerTheme(themeName(theme), echartsTheme(theme));
  return theme;
}

function themeName(theme: ChartTheme): "avelis-light" | "avelis-dark" {
  return theme.mode === "light" ? "avelis-light" : "avelis-dark";
}

/** 主题跟随 <html data-theme> 变化。 */
function useTheme(): ChartTheme {
  const [theme, setTheme] = useState(loadTheme);
  useEffect(() => {
    const observer = new MutationObserver(() => setTheme(loadTheme()));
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
// onBrush：传入后开启 x 轴区间框选（也可用 brush={false} 暂时关闭）；只对横轴为类目 / 时间的图生效，清除框选不回调。
// events：时间序列上的上游变更（warn 色）/ 口径发布（accent 色）标注，虚线 + 顶部小标记。
const EChart = forwardRef<EChartHandle, {
  spec: ChartSpec;
  style: NumberStyle;
  label: string;
  fill?: boolean;
  onSelectIndex?: (index: number) => void;
  brush?: boolean;
  onBrush?: (range: BrushRange) => void;
  events?: ChartEvent[];
}>(function EChart({ spec, style, label, fill = false, onSelectIndex, brush, onBrush, events }, ref) {
  const host = useRef<HTMLDivElement>(null);
  const chart = useRef<echarts.ECharts | null>(null);
  const [size, setSize] = useState<{ width: number; height: number }>();
  const theme = useTheme();
  const name = themeName(theme);
  const reducedMotion = useReducedMotion();
  const reducedMotionRef = useRef(reducedMotion);
  reducedMotionRef.current = reducedMotion;
  const brushing = brush !== false && !!onBrush;
  // 调用方常内联传入数组：按内容而不是引用判断是否重画。
  const eventKey = JSON.stringify(events ?? []);
  const marks = useMemo(() => JSON.parse(eventKey) as ChartEvent[], [eventKey]);
  const cursor = useRef(false);
  const selectIndex = useEffectEvent(({ componentType, dataIndex }: echarts.ECElementEvent) => {
    if (componentType === "series" && Number.isInteger(dataIndex) && dataIndex >= 0) {
      onSelectIndex?.(dataIndex);
    }
  });
  const brushEnd = useEffectEvent((event: unknown) => {
    const areas = (event as { areas?: { coordRange?: unknown }[] }).areas;
    const raw = areas?.[0]?.coordRange;
    if (!onBrush || !Array.isArray(raw)) return;
    const pair = (Array.isArray(raw[0]) ? raw[0] : raw) as unknown[];
    const range = brushRange(spec, Number(pair[0]), Number(pair[1]));
    if (range) onBrush(range);
  });

  useEffect(() => {
    if (!host.current) return;
    // 主题名变化（深 ↔ 浅）时重新 init，让未在配置里写明的组件也用上新主题。
    const instance = echarts.init(host.current, name, { renderer: "canvas", locale: echartsLocale(currentLanguage()) });
    chart.current = instance;
    cursor.current = false;
    instance.on("click", selectIndex);
    instance.on("brushEnd", brushEnd);
    setSize({ width: instance.getWidth(), height: instance.getHeight() });
    let timer: ReturnType<typeof setTimeout> | undefined;
    let rafId = 0;
    let pendingSize: { width: number; height: number } | null = null;
    const isSameSize = (width: number, height: number) =>
      Math.abs(width - instance.getWidth()) < 0.5 && Math.abs(height - instance.getHeight()) < 0.5;
    const clearPending = () => {
      if (timer !== undefined) {
        clearTimeout(timer);
        timer = undefined;
      }
      if (rafId) {
        cancelAnimationFrame(rafId);
        rafId = 0;
      }
    };
    const applyResize = (target: { width: number; height: number }, animate: boolean) => {
      if (instance.isDisposed() || target.width <= 0 || target.height <= 0) return;
      if (isSameSize(target.width, target.height)) return;
      instance.resize({
        width: target.width,
        height: target.height,
        ...(animate && !reducedMotionRef.current ? { animation: { duration: 150 } } : {}),
      });
      setSize({ width: target.width, height: target.height });
    };
    const onLayoutSettled = () => {
      clearPending();
      const rect = host.current?.getBoundingClientRect();
      const target = rect && rect.width > 0 && rect.height > 0
        ? { width: rect.width, height: rect.height }
        : pendingSize;
      pendingSize = null;
      if (target) applyResize(target, true);
    };
    window.addEventListener("avelis:layout-settled", onLayoutSettled);
    const resize = new ResizeObserver(([entry]) => {
      const { width, height } = entry.contentRect;
      if (isSameSize(width, height)) {
        pendingSize = null;
        return;
      }
      pendingSize = { width, height };
      if (document.documentElement.dataset.dockTransitioning === "true") {
        // 抽屉/侧栏过渡期间暂缓逐帧 resize，120ms 尾随防抖兜底，过渡结束由 avelis:layout-settled 立即触发一次重绘。
        if (rafId) {
          cancelAnimationFrame(rafId);
          rafId = 0;
        }
        if (timer !== undefined) clearTimeout(timer);
        timer = setTimeout(() => {
          timer = undefined;
          const next = pendingSize;
          pendingSize = null;
          if (next) applyResize(next, true);
        }, 120);
        return;
      }
      if (timer !== undefined) {
        clearTimeout(timer);
        timer = undefined;
      }
      if (rafId) cancelAnimationFrame(rafId);
      rafId = requestAnimationFrame(() => {
        rafId = 0;
        const next = pendingSize;
        pendingSize = null;
        if (next) applyResize(next, false);
      });
    });
    resize.observe(host.current);
    return () => {
      clearPending();
      window.removeEventListener("avelis:layout-settled", onLayoutSettled);
      resize.disconnect();
      instance.off("click", selectIndex);
      instance.off("brushEnd", brushEnd);
      instance.dispose();
      chart.current = null;
    };
  }, [name]);

  useEffect(() => {
    const instance = chart.current;
    if (!instance || !size) return;
    const opt = chartOption(spec, style, theme, size, { brush: brushing, events: marks });
    if (reducedMotion) {
      opt.animation = false;
      // 矩形树图等系列自带动画默认值，需同时覆盖系列。
      for (const series of opt.series) series.animation = false;
    }
    // 保留画布上的上一帧以便切图形变，同时移除新规格里用不到的轴、图例和坐标系。
    instance.setOption(opt, { replaceMerge: [
      "series", "grid", "xAxis", "yAxis", "legend", "tooltip", "title", "visualMap",
      "calendar", "radar", "dataZoom", "axisPointer", "brush",
    ] });
    // 没有工具栏时由代码取得全局框选光标；关闭时释放，拖动重新用于平移。
    const take = !!opt.brush;
    if (take !== cursor.current) {
      instance.dispatchAction(take
        ? { type: "takeGlobalCursor", key: "brush", brushOption: { brushType: "lineX", brushMode: "single" } }
        : { type: "takeGlobalCursor" });
      cursor.current = take;
    }
  }, [spec, style, theme, reducedMotion, size, brushing, marks]);

  useImperativeHandle(ref, () => ({
    png: async (note?: string) => {
      const background = getComputedStyle(document.documentElement).getPropertyValue("--bg-base").trim();
      const url = chart.current?.getDataURL({ type: "png", pixelRatio: RATIO, backgroundColor: background }) ?? null;
      return url && note ? withNote(url, note, background, theme) : url;
    },
  }), [theme]);

  const hostStyle = {
    ...(fill ? {} : { height: chartHeight(spec) }),
    ...(brushing ? { touchAction: "none" as const } : {}),
  };

  return <div ref={host} className={`av-echart${fill ? " av-echart--fill" : ""}`} role="img" aria-label={label}
    data-brushing={brushing ? "true" : undefined}
    style={Object.keys(hostStyle).length ? hostStyle : undefined} />;
});

export default EChart;
