import { t } from "../i18n";

export type SettingsTabKey = "datasources" | "models" | "users" | "calendar" | "webhooks" | "mcp" | "auth" | "audit" | "system";

export function settingsLabel(key: SettingsTabKey): string {
  return {
    datasources: t("数据源"), models: t("模型配置"), users: t("用户"), calendar: t("业务日历"), webhooks: t("通知订阅"),
    mcp: t("MCP 接入"), auth: t("认证与品牌"), audit: t("审计与验真"), system: t("系统状态"),
  }[key];
}

export const SETTINGS_GROUPS: { label: string; keys: SettingsTabKey[] }[] = [
  { label: t("数据与模型"), keys: ["datasources", "models", "calendar"] },
  { label: t("账号与安全"), keys: ["users", "auth", "audit"] },
  { label: t("集成与运维"), keys: ["webhooks", "mcp", "system"] },
];

/** 命令面板和设置页使用同一组可见入口。数据访问权限仍由服务端校验。 */
export function visibleSettingsGroups(roles: ReadonlySet<string>) {
  const isAdmin = roles.has("admin");
  const canManage = isAdmin || roles.has("steward");
  const allowed: Record<SettingsTabKey, boolean> = {
    datasources: true, models: canManage, calendar: true, users: canManage || roles.has("reviewer"),
    auth: isAdmin, audit: isAdmin, webhooks: isAdmin, mcp: true, system: isAdmin,
  };
  return SETTINGS_GROUPS.map((group) => ({
    label: group.label, keys: group.keys.filter((key) => allowed[key]),
  })).filter((group) => group.keys.length);
}
