import { useEffect, useRef, useState } from "react";

import { t } from "../i18n";
import { copyToClipboard } from "./shortcuts";

/** 同一按钮只反馈最后一次复制结果，卸载时忽略仍在等浏览器授权的操作。 */
export function useCopyFeedback({ allowLegacy = true } = {}) {
  const [state, setState] = useState<"idle" | "ok" | "fail">("idle");
  const attempt = useRef(0);
  const timer = useRef<number | undefined>(undefined);
  useEffect(() => () => {
    attempt.current++;
    window.clearTimeout(timer.current);
  }, []);
  const copy = async (text: string, onCopied?: () => void) => {
    const id = ++attempt.current;
    const ok = await copyToClipboard(text, { allowLegacy });
    if (id !== attempt.current) return;
    window.clearTimeout(timer.current);
    setState(ok ? "ok" : "fail");
    timer.current = window.setTimeout(() => setState("idle"), 1800);
    if (ok) onCopied?.();
  };
  const feedback = state === "ok" ? t("已复制") : state === "fail" ? t("复制失败，请手动选择") : "";
  return { copy, feedback, copied: state === "ok" };
}
