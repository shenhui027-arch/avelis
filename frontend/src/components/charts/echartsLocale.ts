// ECharts 的界面文字（读屏用的图表描述、图例全选、图种名、月份星期）按界面语言选语言包。
// ECharts 只带简体与英文：繁体界面用下面这份正体文字，缺的键由 ECharts 回退到英文；工具箱没有用到，不译。
import type { EChartsInitOpts } from "echarts/core";

import type { Language } from "../../i18n";

const ZH_TW = {
  time: {
    month: ["一月", "二月", "三月", "四月", "五月", "六月", "七月", "八月", "九月", "十月", "十一月", "十二月"],
    monthAbbr: ["1月", "2月", "3月", "4月", "5月", "6月", "7月", "8月", "9月", "10月", "11月", "12月"],
    dayOfWeek: ["星期日", "星期一", "星期二", "星期三", "星期四", "星期五", "星期六"],
    dayOfWeekAbbr: ["日", "一", "二", "三", "四", "五", "六"],
  },
  legend: { selector: { all: "全選", inverse: "反選" } },
  series: {
    typeNames: {
      pie: "圓餅圖", bar: "長條圖", line: "折線圖", scatter: "散佈圖", effectScatter: "漣漪散佈圖", radar: "雷達圖",
      tree: "樹狀圖", treemap: "矩形樹狀圖", boxplot: "箱形圖", candlestick: "K 線圖", k: "K 線圖", heatmap: "熱力圖",
      map: "地圖", parallel: "平行座標圖", lines: "線圖", graph: "關係圖", sankey: "桑基圖", funnel: "漏斗圖",
      gauge: "儀表圖", pictorialBar: "象形長條圖", themeRiver: "主題河流圖", sunburst: "旭日圖", custom: "自訂圖表", chart: "圖表",
    },
  },
  aria: {
    general: { withTitle: "這是一個關於「{title}」的圖表。", withoutTitle: "這是一個圖表，" },
    series: {
      single: { prefix: "", withName: "圖表類型是{seriesType}，表示{seriesName}。", withoutName: "圖表類型是{seriesType}。" },
      multiple: {
        prefix: "它由{seriesCount}個圖表系列組成。",
        withName: "第{seriesId}個系列是一個表示{seriesName}的{seriesType}，",
        withoutName: "第{seriesId}個系列是一個{seriesType}，",
        separator: { middle: "；", end: "。" },
      },
    },
    data: {
      allData: "其資料是——",
      partialData: "其中，前{displayCnt}項是——",
      withName: "{name}的資料是{value}",
      withoutName: "{value}",
      separator: { middle: "，", end: "" },
    },
  },
};

/** 初始化图表时显式指定语言，不依赖 ECharts 模块加载那一刻的 <html lang>。 */
export function echartsLocale(language: Language): EChartsInitOpts["locale"] {
  if (language === "en") return "EN";
  return language === "zh-TW" ? (ZH_TW as unknown as EChartsInitOpts["locale"]) : "ZH";
}
