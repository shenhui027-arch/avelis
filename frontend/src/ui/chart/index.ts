// 商业图表基础件：轻量、不依赖 ECharts（ECharts 画布仍在 components/charts/EChart，按需懒加载）。
export { Sparkline, type SparklineProps, type SparklineTone } from "./Sparkline";
export { KpiCard, type KpiCardProps, type KpiDelta, type KpiTarget } from "./KpiCard";
export { ChartFrame, type ChartFrameProps, type ChartFrameType } from "./ChartFrame";
export { deltaTone, sparkGeometry, type DeltaTone, type KpiPolarity, type SparkGeometry } from "./geometry";
export type { BrushRange, ChartEvent } from "../../components/charts/chartOption";
