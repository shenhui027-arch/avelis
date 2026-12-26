import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { useLocation } from "react-router";
import { useEvidenceHighlight } from "./evidenceHighlight";
import { useFollow } from "./stream/follow";
import type { useChatSession } from "./useChatSession";

const EASE_SMOOTH = "cubic-bezier(0.2, 0.8, 0.2, 1)";
const reducedMotion = () =>
  typeof window !== "undefined" && window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;

export function useChatWorkspace(
  session: ReturnType<typeof useChatSession>, variant: "page" | "panel", runId?: string, narrow?: boolean,
) {
  const { flash } = useEvidenceHighlight();
  const { hash } = useLocation();
  const scrollRef = useRef<HTMLDivElement>(null);
  const contentRef = useRef<HTMLDivElement>(null);
  const composerBoxRef = useRef<HTMLDivElement>(null);
  const workspaceRef = useRef<HTMLDivElement>(null);

  const [compactWidth, setCompactWidth] = useState(false);
  const [contextOpen, setContextOpen] = useState(false);
  const [userToggledContext, setUserToggledContext] = useState(false);
  const [panelDatasetRef, setPanelDatasetRef] = useState<string | null>(null);

  const isWelcome = !runId && !session.submitting;
  const centered = variant === "page" && isWelcome;
  const datasetCount = session.latestRun?.datasets?.length ?? 0;

  // 监测主区宽度，决定右侧 ContextPanel 嵌入还是抽屉弹出；切入窄屏时自动收起，防止模态抽屉遮住正文
  useLayoutEffect(() => {
    const el = workspaceRef.current;
    if (!el || variant === "panel" || narrow || typeof ResizeObserver === "undefined") return;
    const measure = () => setCompactWidth(el.clientWidth < 900);
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, [variant, narrow]);

  // 视口变窄（例如桌面 1440px 缩至 390px）时关闭右侧面板，避免 Radix modal Drawer 自动弹起遮住正文
  useEffect(() => {
    if (narrow || compactWidth) {
      setContextOpen(false);
    }
  }, [narrow, compactWidth]);

  // 切换对话时重置用户显式折叠标记；有数据集且宽屏时默认自动展开
  useEffect(() => {
    setUserToggledContext(false);
    setPanelDatasetRef(null);
  }, [session.conversationId]);

  useEffect(() => {
    if (userToggledContext) return;
    if (variant === "page" && !narrow && !compactWidth && datasetCount > 0) {
      setContextOpen(true);
    } else if (datasetCount === 0) {
      setContextOpen(false);
    }
  }, [variant, narrow, compactWidth, datasetCount, userToggledContext]);

  // 点击任意 D# 角标或 #dataset- hash 链接自动打开右侧证据栏
  useEffect(() => {
    if (flash && session.runIds.includes(flash.runId)) {
      setContextOpen(true);
    }
  }, [flash, session.runIds]);

  useEffect(() => {
    if (hash.startsWith("#dataset-")) {
      setContextOpen(true);
    }
  }, [hash]);

  // 欢迎态 ↔ 对话态 FLIP 滑移动画（严格遵循 prefers-reduced-motion）
  const prevPlaceRef = useRef<{ centered: boolean; top: number } | null>(null);
  useLayoutEffect(() => {
    const el = composerBoxRef.current;
    const prev = prevPlaceRef.current;
    if (!el || (!centered && !prev?.centered)) {
      prevPlaceRef.current = null;
      return;
    }
    const top = el.getBoundingClientRect().top;
    prevPlaceRef.current = { centered, top };
    if (prev && prev.centered !== centered && Math.abs(prev.top - top) > 4 && !reducedMotion()) {
      el.animate([{ transform: `translateY(${prev.top - top}px)` }, { transform: "none" }], {
        duration: 300,
        easing: EASE_SMOOTH,
      });
    }
  }, [centered]);

  // 切换对话时正文柔和入场
  const revealedRunRef = useRef<string | undefined>(undefined);
  useLayoutEffect(() => {
    if (!runId || revealedRunRef.current === runId) return;
    const first = revealedRunRef.current === undefined;
    revealedRunRef.current = runId;
    if (first || reducedMotion()) return;
    contentRef.current?.animate(
      [{ opacity: 0, transform: "translateY(6px)" }, { opacity: 1, transform: "none" }],
      { duration: 200, easing: EASE_SMOOTH },
    );
  }, [runId]);

  const follow = useFollow(scrollRef, contentRef, session.isRunning, session.runIds.length > 0);
  useEffect(() => {
    if (session.latestRun) follow.settle();
  }, [session.latestRun?.id, session.latestRun?.status, follow.settle]);

  const handleToggleContext = () => {
    setUserToggledContext(true);
    setContextOpen((v) => !v);
  };

  const handleFocusDataset = useCallback(() => {
    setContextOpen(true);
  }, []);

  const closeContext = () => {
    setUserToggledContext(true);
    setContextOpen(false);
  };

  return {
    scrollRef, contentRef, composerBoxRef, workspaceRef, compactWidth, contextOpen, closeContext,
    handleToggleContext, handleFocusDataset, panelDatasetRef, setPanelDatasetRef,
    isWelcome, centered, datasetCount, follow,
  };
}
