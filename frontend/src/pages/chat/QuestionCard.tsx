// 问答/人机确认卡片（复刻 Picus QuestionCard，升级 Avelis ConfirmPanel 与 ClarifyPanel）：
// 待处理时呈现清晰结构化卡片；已答复/已完成的历史轮次自动折叠成一行摘要。
import { Icon } from "../../components/Icon";
import { ClarifyPanel, ConfirmPanel, type ClarifyItem, type ProposalItem } from "../analysis/AnalysisInteractions";

export interface QuestionCardProps {
  runId: string;
  status: string;
  pending?: {
    kind?: string;
    question?: string;
    options?: string[];
    dimension?: string;
    items?: ClarifyItem[];
  } | null;
  proposalItems?: ProposalItem[];
  resolvedSummary?: string | null;
}

export function QuestionCard({ runId, status, pending, proposalItems, resolvedSummary }: QuestionCardProps) {
  if (status === "waiting") {
    if (pending?.kind === "clarify") {
      const items =
        pending.items ??
        (pending.options?.length && pending.dimension
          ? [{ dimension: pending.dimension, original: "", options: pending.options }]
          : undefined);
      return (
        <div className="rounded-lg border border-line bg-surface p-1 shadow-card">
          <ClarifyPanel key={runId} runId={runId} question={pending.question ?? ""} items={items} />
        </div>
      );
    }
    return (
      <div className="rounded-lg border border-line bg-surface p-1 shadow-card">
        <ConfirmPanel key={runId} runId={runId} items={proposalItems ?? []} />
      </div>
    );
  }

  if (resolvedSummary) {
    return (
      <div className="flex items-center gap-2 rounded-md border border-line-subtle bg-raised/60 px-3 py-2 text-body-compact text-fg-secondary">
        <Icon name="success" small className="shrink-0 text-ok" />
        <span className="min-w-0 truncate">{resolvedSummary}</span>
      </div>
    );
  }

  return null;
}
