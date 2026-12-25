// rAF 合帧器（移植自 Picus follow.ts）：将高频流式事件合并到每帧一次提交，避免每 token 重渲染。
import { useCallback, useEffect, useRef } from "react";

export function useFramePacer<T>(apply: (batch: T[]) => void) {
  const applyRef = useRef(apply);
  applyRef.current = apply;
  const queueRef = useRef<T[]>([]);
  const frameRef = useRef<number | null>(null);

  const flush = useCallback(() => {
    if (frameRef.current !== null) {
      cancelAnimationFrame(frameRef.current);
      frameRef.current = null;
    }
    if (queueRef.current.length === 0) return;
    const batch = queueRef.current;
    queueRef.current = [];
    applyRef.current(batch);
  }, []);

  const push = useCallback(
    (item: T) => {
      queueRef.current.push(item);
      if (frameRef.current === null) {
        frameRef.current = requestAnimationFrame(() => {
          frameRef.current = null;
          const batch = queueRef.current;
          queueRef.current = [];
          if (batch.length > 0) applyRef.current(batch);
        });
      }
    },
    [],
  );

  const reset = useCallback(() => {
    if (frameRef.current !== null) {
      cancelAnimationFrame(frameRef.current);
      frameRef.current = null;
    }
    queueRef.current = [];
  }, []);

  useEffect(() => reset, [reset]);

  return { push, flush, reset };
}
