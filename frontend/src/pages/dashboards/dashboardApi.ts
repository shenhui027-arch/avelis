// 共享看板（ADR 0025）的类型、查询与通用文案。卡片数据永远按当前读者自己的权限现查，不在读者之间共用。
import { useQuery } from "@tanstack/react-query";

import { api, unwrap, type Schemas } from "../../api/client";
import { t } from "../../i18n";

const fetchDashboard = (id: string, signal?: AbortSignal) =>
  unwrap(api.GET("/api/dashboards/{dashboard_id}", { params: { path: { dashboard_id: id } }, signal }));
export type CardFilters = Schemas["DashboardFiltersIn"];
const fetchCardData = (dashboardId: string, cardId: string, filters?: CardFilters, signal?: AbortSignal) => {
  const params = { path: { dashboard_id: dashboardId, card_id: cardId } };
  return filters
    ? unwrap(api.POST("/api/dashboards/{dashboard_id}/cards/{card_id}/data", { params, body: filters, signal }))
    : unwrap(api.GET("/api/dashboards/{dashboard_id}/cards/{card_id}/data", { params, signal }));
};

export type Dashboard = Awaited<ReturnType<typeof fetchDashboard>>;
export type DashboardSummary = Schemas["DashboardSummaryOut"];
export type DashboardCard = NonNullable<Dashboard["cards"]>[number];
export type CardData = Awaited<ReturnType<typeof fetchCardData>>;
export type DashboardScope = "all" | "mine" | "shared";
export type CardKind = "chart" | "kpi" | "table" | "text";

export const ROLE_LABEL: Record<Dashboard["role"], string> = {
  owner: t("创建人"), editor: t("可编辑"), viewer: t("只读"), admin: t("管理员只读"),
};
export const SHARE_ROLE_LABEL: Record<"viewer" | "editor", string> = { viewer: t("可查看"), editor: t("可编辑") };
export const REFRESH_LABEL: Record<"succeeded" | "partial" | "failed", string> = {
  succeeded: t("刷新成功"), partial: t("部分失败"), failed: t("刷新失败"),
};
export const KIND_OPTIONS: { value: Exclude<CardKind, "text">; label: string }[] = [
  { value: "chart", label: t("图表") }, { value: "kpi", label: t("关键数字") }, { value: "table", label: t("表格") },
];
// 画布以网格为单位：12 栏宽、行高约 40px；这里只是设置面板里的快捷尺寸，拖动可以得到任意宽高
export const WIDTH_OPTIONS: { value: string; label: string }[] = [
  { value: "3", label: "1/4" }, { value: "4", label: "1/3" }, { value: "6", label: "1/2" }, { value: "8", label: "2/3" },
  { value: "12", label: t("整行") },
];
export const HEIGHT_OPTIONS: { value: string; label: string }[] = [
  { value: "3", label: t("矮") }, { value: "6", label: t("中") }, { value: "9", label: t("高") }, { value: "12", label: t("特高") },
];
// 关键数字卡片最矮 4 行（与后端默认一致）：3 行放不下数值名、数值和涨跌对比
export const KPI_HEIGHT_OPTIONS: { value: string; label: string }[] = [
  { value: "4", label: t("矮") }, ...HEIGHT_OPTIONS.slice(1),
];
// 文字卡片还可以只占一行（小节标题、分隔线）
export const TEXT_HEIGHT_OPTIONS: { value: string; label: string }[] = [
  { value: "1", label: t("单行") }, ...HEIGHT_OPTIONS.slice(0, 3),
];

export const canEdit = (role: Dashboard["role"] | undefined) => role === "owner" || role === "editor";

export const useDashboards = (scope: DashboardScope) => useQuery({
  queryKey: ["dashboards", scope],
  queryFn: ({ signal }) => unwrap(api.GET("/api/dashboards", { params: { query: { scope } }, signal })),
});

/** live：页面在前台时每分钟同步一次看板状态，定时刷新完成后读者不用重新打开（见 DashboardPage 的卡片重取）。 */
export const useDashboard = (id: string | undefined, { live = false }: { live?: boolean } = {}) => useQuery({
  queryKey: ["dashboard", id], enabled: !!id,
  queryFn: ({ signal }) => fetchDashboard(id!, signal),
  refetchInterval: live ? 60_000 : false,
  retry: (count, error) => (error as { status?: number }).status !== 404 && count < 2,
});

/** 只共享当前挂载的相同请求。更换条件时撤销旧请求，返回时也要经服务端复核当前权限。 */
export const useCardData = (dashboardId: string, cardId: string, version: number, enabled: boolean, filters?: CardFilters) => useQuery({
  queryKey: ["dashboard-card", dashboardId, cardId, version, filters], enabled, gcTime: 0, staleTime: 0, retry: false,
  queryFn: ({ signal }) => fetchCardData(dashboardId, cardId, filters, signal),
});
