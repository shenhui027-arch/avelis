// 后台作业：排队或执行中时轮询状态，到终态后停止。作业编号按用途存进 sessionStorage，离开页面再回来能接着看。
import { useQuery } from "@tanstack/react-query";
import { useCallback, useState } from "react";

import { api, unwrap } from "./client";

export const ACTIVE_JOB_STATUSES = new Set(["queued", "running"]);
const POLL_MS = 1500;

export function useJob(jobId: string | null) {
  return useQuery({
    queryKey: ["job", jobId],
    enabled: !!jobId,
    queryFn: ({ signal }) => unwrap(api.GET("/api/jobs/{job_id}", { params: { path: { job_id: jobId ?? "" } }, signal })),
    refetchInterval: (query) => (query.state.data && !ACTIVE_JOB_STATUSES.has(query.state.data.status) ? false : POLL_MS),
  });
}

function read(key: string): string | null {
  try {
    return sessionStorage.getItem(key);
  } catch {
    return null;
  }
}

/** 跟踪某个用途（如某数据源的采集）当前的作业编号；null 表示没有在跟踪的作业。 */
export function useTrackedJob(key: string): [string | null, (jobId: string | null) => void] {
  const storageKey = `avelis.job.${key}`;
  const [state, setState] = useState<{ key: string; jobId: string | null }>(() => ({ key: storageKey, jobId: read(storageKey) }));
  // 切换到另一个数据源时改读它自己的记录
  const jobId = state.key === storageKey ? state.jobId : read(storageKey);
  const set = useCallback((next: string | null) => {
    try {
      if (next) sessionStorage.setItem(storageKey, next);
      else sessionStorage.removeItem(storageKey);
    } catch {
      // 存储不可用时只在本页内跟踪
    }
    setState({ key: storageKey, jobId: next });
  }, [storageKey]);
  return [jobId, set];
}
