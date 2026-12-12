import { t } from "../../i18n";

const DAY = 86400000;

export function templateDateError(start: string, end: string, mode: "fixed" | "rolling", today: string) {
  if (!start || !end) return "";
  if (start > end) return t("开始日期不能晚于结束日期");
  // 区间长度含首尾两天，滚动偏移则按结束日到今天的天数差计算。
  if (Date.parse(end) - Date.parse(start) >= 3660 * DAY) return t("时间窗口最多为 3660 天");
  if (mode === "rolling") {
    if (end > today) return t("滚动窗口的结束日期不能晚于今天");
    if (Date.parse(today) - Date.parse(end) > 3660 * DAY) return t("滚动窗口的结束日期距今天不能超过 3660 天");
  }
  return "";
}
