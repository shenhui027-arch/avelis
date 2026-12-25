// 智能吸底跟随（移植自 Picus follow.ts）：
// 距底部 <= 48px 自动吸底；用户主动滚轮/拖拽/按键翻阅时立即释放，流式新内容到达则点亮 unread 圆点。
import { useCallback, useEffect, useRef, useState, type RefObject } from "react";

const BOTTOM_THRESHOLD = 48;

function isNearBottom(el: HTMLElement): boolean {
  return el.scrollHeight - el.scrollTop - el.clientHeight <= BOTTOM_THRESHOLD;
}

export function useFollow(
  scrollRef: RefObject<HTMLDivElement | null>,
  contentRef: RefObject<HTMLDivElement | null>,
  active: boolean,
  hasMessages: boolean,
) {
  const [atBottom, setAtBottom] = useState(true);
  const [unread, setUnread] = useState(false);
  const stickingRef = useRef(true);
  const userInteractedRef = useRef(false);

  const toBottom = useCallback((smooth = true) => {
    const el = scrollRef.current;
    stickingRef.current = true;
    userInteractedRef.current = false;
    setAtBottom(true);
    setUnread(false);
    if (!el) return;
    const reduced = typeof window !== "undefined" && window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    el.scrollTo({
      top: el.scrollHeight,
      behavior: smooth && !reduced ? "smooth" : "auto",
    });
  }, [scrollRef]);

  const settle = useCallback(() => {
    const el = scrollRef.current;
    if (!el || !stickingRef.current) return;
    requestAnimationFrame(() => {
      if (stickingRef.current && scrollRef.current) {
        scrollRef.current.scrollTop = scrollRef.current.scrollHeight;
      }
    });
  }, [scrollRef]);

  const release = useCallback(() => {
    stickingRef.current = false;
    setAtBottom(false);
  }, []);

  const interact = useCallback((event?: { target?: EventTarget | null }) => {
    userInteractedRef.current = true;
    // 点击消息区内的折叠/思考/操作控件时立即释放吸底，防止展开内容把视口拽到底部
    const target = event?.target;
    if (target instanceof Element && target.closest("button, summary, [role='button'], details")) {
      stickingRef.current = false;
    }
  }, []);

  const prevActiveRef = useRef(active);
  useEffect(() => {
    const started = active && !prevActiveRef.current;
    prevActiveRef.current = active;
    if (started) {
      const el = scrollRef.current;
      if (!el || isNearBottom(el)) {
        stickingRef.current = true;
        userInteractedRef.current = false;
        setAtBottom(true);
        setUnread(false);
      }
    }
  }, [active, scrollRef]);

  const onScroll = useCallback(() => {
    const el = scrollRef.current;
    if (!el) return;
    const near = isNearBottom(el);
    if (near) {
      stickingRef.current = true;
      userInteractedRef.current = false;
      setAtBottom(true);
      setUnread(false);
    } else if (userInteractedRef.current) {
      stickingRef.current = false;
      setAtBottom(false);
    }
  }, [scrollRef]);

  useEffect(() => {
    const box = contentRef.current;
    const scroller = scrollRef.current;
    if (!box || !scroller || !hasMessages || typeof ResizeObserver === "undefined") return;
    let lastHeight = box.scrollHeight;
    const ro = new ResizeObserver(() => {
      const nextHeight = box.scrollHeight;
      const grew = nextHeight > lastHeight + 2;
      lastHeight = nextHeight;
      // 仅流式输出进行中（active）才自动吸底；已完成对话点击展开思考/步骤时保持当前阅读位置不跳动
      if (active && stickingRef.current) {
        scroller.scrollTop = scroller.scrollHeight;
      } else if (grew && active) {
        setUnread(true);
      }
    });
    ro.observe(box);
    return () => ro.disconnect();
  }, [scrollRef, contentRef, active, hasMessages]);

  return { atBottom, unread, onScroll, interact, toBottom, settle, release };
}
