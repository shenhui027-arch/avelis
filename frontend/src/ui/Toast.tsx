import * as ToastPrimitive from "@radix-ui/react-toast";
import { X } from "lucide-react";
import { createContext, useCallback, useContext, useMemo, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { t } from "../i18n";
import { cn, focusRing } from "./cn";
import { NOTICE_ICON, type NoticeTone } from "./Notice";
import { PortalRoot } from "./PortalRoot";

export interface ToastOptions {
  tone?: NoticeTone;
  title: ReactNode;
  description?: ReactNode;
  /** 毫秒；默认 info/ok 4000，warn/danger 7000；Infinity 不自动关闭。 */
  duration?: number;
  action?: { label: string; onClick: () => void; /** 读屏替代文案，默认同 label。 */ altText?: string };
  /** 同 id 的提示会替换旧的。 */
  id?: string;
}

interface ToastItem extends ToastOptions {
  id: string;
  open: boolean;
}

export interface ToastApi {
  toast: (options: ToastOptions) => string;
  info: (title: ReactNode, options?: Omit<ToastOptions, "title" | "tone">) => string;
  success: (title: ReactNode, options?: Omit<ToastOptions, "title" | "tone">) => string;
  warn: (title: ReactNode, options?: Omit<ToastOptions, "title" | "tone">) => string;
  error: (title: ReactNode, options?: Omit<ToastOptions, "title" | "tone">) => string;
  dismiss: (id?: string) => void;
}

const ToastCtx = createContext<ToastApi | null>(null);

const ICON_TONE: Record<NoticeTone, string> = {
  info: "text-accent-text",
  ok: "text-ok",
  warn: "text-warn",
  danger: "text-danger",
};

export interface ToastProviderProps {
  children: ReactNode;
  /** 同屏最多几条，超出时最早的先关。默认 4。 */
  max?: number;
  /** 视口位置。 */
  position?: "bottom-right" | "top-right" | "bottom-center";
}

/** 全局提示：在应用根部包一次，组件里用 useToast()。 */
export function ToastProvider({ children, max = 4, position = "bottom-right" }: ToastProviderProps) {
  const [items, setItems] = useState<ToastItem[]>([]);
  const seq = useRef(0);

  const close = useCallback((id?: string) => {
    setItems((list) => list.map((x) => (id === undefined || x.id === id ? { ...x, open: false } : x)));
  }, []);
  const remove = useCallback((id: string) => setItems((list) => list.filter((x) => x.id !== id)), []);

  const api = useMemo<ToastApi>(() => {
    const toast = (o: ToastOptions) => {
      const id = o.id ?? `t${++seq.current}`;
      setItems((list) => {
        const rest = list.filter((x) => x.id !== id);
        const open = rest.filter((x) => x.open);
        const overflow = open.length >= max ? new Set(open.slice(0, open.length - max + 1).map((x) => x.id)) : null;
        return [...rest.map((x) => (overflow?.has(x.id) ? { ...x, open: false } : x)), { ...o, id, open: true }];
      });
      return id;
    };
    const tone = (tn: NoticeTone) => (title: ReactNode, options?: Omit<ToastOptions, "title" | "tone">) => toast({ ...options, title, tone: tn });
    return { toast, info: tone("info"), success: tone("ok"), warn: tone("warn"), error: tone("danger"), dismiss: close };
  }, [close, max]);

  const viewport = (
    <PortalRoot>
      <ToastPrimitive.Viewport
        className={cn(
          "avu-reset fixed z-[60] m-0 flex w-[380px] max-w-[calc(100vw-32px)] list-none flex-col gap-2 p-0 outline-none",
          position === "bottom-right" && "right-4 bottom-4",
          position === "top-right" && "top-4 right-4",
          position === "bottom-center" && "bottom-4 left-1/2 -translate-x-1/2",
        )}
      />
    </PortalRoot>
  );

  return (
    <ToastCtx.Provider value={api}>
      <ToastPrimitive.Provider swipeDirection="right" label={t("通知")}>
        {children}
        {items.map((item) => {
          const tone = item.tone ?? "info";
          const Icon = NOTICE_ICON[tone];
          return (
            <ToastPrimitive.Root
              key={item.id}
              open={item.open}
              onOpenChange={(open) => {
                if (!open) {
                  close(item.id);
                  window.setTimeout(() => remove(item.id), 200);
                }
              }}
              duration={item.duration ?? (tone === "warn" || tone === "danger" ? 7000 : 4000)}
              type={tone === "danger" ? "foreground" : "background"}
              className="avu-toast flex items-start gap-2.5 rounded-md border border-line-subtle bg-overlay px-3 py-2.5 text-fg shadow-float"
            >
              <Icon aria-hidden className={cn("mt-0.5 size-4 shrink-0", ICON_TONE[tone])} />
              <div className="flex min-w-0 flex-1 flex-col gap-0.5">
                <ToastPrimitive.Title className="text-body-compact-strong text-fg">{item.title}</ToastPrimitive.Title>
                {item.description ? (
                  <ToastPrimitive.Description className="text-caption text-fg-secondary">{item.description}</ToastPrimitive.Description>
                ) : null}
              </div>
              {item.action ? (
                <ToastPrimitive.Action
                  altText={item.action.altText ?? item.action.label}
                  onClick={item.action.onClick}
                  className={cn("avu-reset h-6 shrink-0 cursor-pointer self-center rounded-xs px-2 text-caption-strong text-accent-text hover:bg-raised", focusRing)}
                >
                  {item.action.label}
                </ToastPrimitive.Action>
              ) : null}
              <ToastPrimitive.Close
                aria-label={t("关闭")}
                className={cn("avu-reset -mr-1 flex size-6 shrink-0 cursor-pointer items-center justify-center rounded-xs text-fg-tertiary hover:bg-raised hover:text-fg", focusRing)}
              >
                <X aria-hidden className="size-3.5" />
              </ToastPrimitive.Close>
            </ToastPrimitive.Root>
          );
        })}
        {typeof document === "undefined" ? viewport : createPortal(viewport, document.body)}
      </ToastPrimitive.Provider>
    </ToastCtx.Provider>
  );
}

/** 取 toast API；必须在 ToastProvider 内。 */
export function useToast(): ToastApi {
  const ctx = useContext(ToastCtx);
  if (!ctx) throw new Error("useToast must be used inside <ToastProvider>");
  return ctx;
}
