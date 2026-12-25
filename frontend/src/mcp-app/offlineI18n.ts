// Lightweight synchronous i18n shim for the standalone MCP App bundle (zero external fonts, zero browser storage).

export const LANGUAGES = [
  { code: "zh-CN", label: "简体中文" },
  { code: "zh-TW", label: "繁體中文" },
  { code: "en", label: "English" },
] as const;

export type Language = (typeof LANGUAGES)[number]["code"];
export const DEFAULT_LANGUAGE: Language = "zh-CN";

export function normalizeLanguage(tag: string | null | undefined): Language | undefined {
  const lower = (tag ?? "").toLowerCase();
  if (!lower) return undefined;
  if (/^zh-(tw|hk|mo)\b|^zh-hant\b/.test(lower)) return "zh-TW";
  if (lower === "zh" || lower.startsWith("zh-")) return "zh-CN";
  if (lower === "en" || lower.startsWith("en-")) return "en";
  return undefined;
}

let activeLanguage: Language =
  typeof navigator !== "undefined" ? (normalizeLanguage(navigator.language) ?? DEFAULT_LANGUAGE) : DEFAULT_LANGUAGE;

export function setHostLanguage(locale: string | null | undefined): void {
  const normalized = normalizeLanguage(locale);
  if (normalized) {
    activeLanguage = normalized;
    if (typeof document !== "undefined") {
      document.documentElement.lang = normalized;
    }
  }
}

export function currentLanguage(): Language {
  return activeLanguage;
}

export function useLanguage(): Language {
  return activeLanguage;
}

export function setLanguage(next: Language): void {
  activeLanguage = next;
  if (typeof document !== "undefined") {
    document.documentElement.lang = next;
  }
}

export function t(key: string, options?: Record<string, unknown>): string {
  if (!options) return key;
  return key.replace(/\{\{\s*([A-Za-z0-9_]+)\s*\}\}/g, (_match, name: string) => {
    const val = options[name];
    return val === undefined || val === null ? "" : String(val);
  });
}

export default { t, currentLanguage, normalizeLanguage, setLanguage, useLanguage };
