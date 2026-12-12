import type { Schemas } from "../../api/client";
import type { Tone } from "../../components/ui";
import { t } from "../../i18n";

export const CARD_STATE: Record<Schemas["CardImpactOut"]["state"], { label: string; tone: Tone }> = {
  blocked: { label: t("待复核"), tone: "danger" },
  pending_refresh: { label: t("待重新取数"), tone: "warn" },
  retired: { label: t("已停用"), tone: "" },
  refreshed: { label: t("已重新取数"), tone: "ok" },
  error: { label: t("取数失败"), tone: "danger" },
};
