import { createContext, useCallback, useContext, useRef, useState, type ReactNode } from "react";
import { useOverlay } from "../components/overlay";
import { handleOverlayKeyDown, isTopOverlay } from "../components/overlayStack";

/*
 * 新旧浮层桥接：src/ui 的 Radix 浮层与旧的 LIFO Esc 栈（components/overlayStack）共存。
 * - 打开时注册到旧栈，Esc 一律交给栈处理，保证只关最顶层（无论顶层是新浮层还是旧浮层）；
 * - 点在旧浮层（.av-float-root / .av-menu / [data-tip-layer]）里不算「点外部」，避免误关对话框。
 */

type CloseFn = () => void;
const OverlayCloseContext = createContext<CloseFn | null>(null);

export function OverlayCloseProvider({ close, children }: { close: CloseFn; children: ReactNode }) {
  return <OverlayCloseContext.Provider value={close}>{children}</OverlayCloseContext.Provider>;
}

/** 受控 / 非受控统一的 open 状态（Root 包装用）。 */
export function useControllableOpen(
  open: boolean | undefined,
  defaultOpen: boolean | undefined,
  onOpenChange: ((open: boolean) => void) | undefined,
): [boolean, (next: boolean) => void] {
  const [inner, setInner] = useState(!!defaultOpen);
  const controlled = open !== undefined;
  const value = controlled ? open : inner;
  const cb = useRef(onOpenChange);
  cb.current = onOpenChange;
  const set = useCallback(
    (next: boolean) => {
      if (!controlled) setInner(next);
      cb.current?.(next);
    },
    [controlled],
  );
  return [value, set];
}

const LEGACY_FLOAT = ".av-float-root, .av-menu, [data-tip-layer]";

function inLegacyFloat(e: Event): boolean {
  const original = (e as CustomEvent<{ originalEvent?: Event }>).detail?.originalEvent;
  const target = (original?.target ?? e.target) as Element | null;
  return !!target?.closest?.(LEGACY_FLOAT);
}

type Handler<E> = ((e: E) => void) | undefined;

/**
 * 浮层内容挂载时调用（Radix 只在打开时挂载 Content），返回要传给 Radix Content 的事件处理。
 * 不是按打开状态挂载的场景（Select）传 options.active / options.close。
 * 用户传入的同名处理先执行；用户 preventDefault 后不再处理。
 */
export function useOverlayBridge<KE extends KeyboardEvent, OE extends Event, PE extends Event>(handlers: {
  onEscapeKeyDown?: Handler<KE>;
  onInteractOutside?: Handler<OE>;
  onPointerDownOutside?: Handler<PE>;
} = {}, options: { active?: boolean; close?: CloseFn } = {}) {
  const ctxClose = useContext(OverlayCloseContext);
  const close = options.close ?? ctxClose;
  const id = useOverlay(options.active ?? true, () => close?.());
  return {
    onEscapeKeyDown: (e: KE) => {
      handlers.onEscapeKeyDown?.(e);
      if (e.defaultPrevented) return;
      // 不在我们的 Root 包装里（无法自行关闭）且自己就是栈顶：交给 Radix 默认关闭
      if (!close && isTopOverlay(id.current)) {
        e.stopPropagation();
        return;
      }
      handleOverlayKeyDown(e);
      e.preventDefault();
    },
    onInteractOutside: (e: OE) => {
      handlers.onInteractOutside?.(e);
      if (!e.defaultPrevented && inLegacyFloat(e)) e.preventDefault();
    },
    onPointerDownOutside: (e: PE) => {
      handlers.onPointerDownOutside?.(e);
      if (!e.defaultPrevented && inLegacyFloat(e)) e.preventDefault();
    },
  };
}
