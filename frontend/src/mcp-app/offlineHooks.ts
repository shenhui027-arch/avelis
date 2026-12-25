// Offline hooks shim for MCP App runtime: provides number style from host/server context with zero HTTP requests.

import { createContext, useContext } from "react";

import { ApiError } from "./offlineApi";
import { currentLanguage, t } from "./offlineI18n";

export const McpNumberStyleContext = createContext<"cn" | "intl">("cn");

export function useNumberStyle(): "cn" | "intl" {
  const configured = useContext(McpNumberStyleContext);
  return currentLanguage() === "en" ? "intl" : configured;
}

export function errorText(e: unknown): string {
  if (e instanceof ApiError) {
    const body = e.body as { blockers?: string[] } | undefined;
    return body?.blockers?.length
      ? t("{{message}}：{{reasons}}", { message: e.message, reasons: body.blockers.join(t("；")) })
      : e.message;
  }
  return e instanceof Error ? e.message : t("操作失败");
}

export type Answer = Record<string, unknown>;
