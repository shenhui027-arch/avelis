// 右侧可开关上下文与证据面板（复刻 Picus ContextPanel，融合 Avelis 证据数据集、经验与口径）：
// Tab 1: 证据（D1..Dn 双向联动列表）
// Tab 2: 上下文（四段 Token 构成 + 压缩、已调用工具汇总、引用经验与技能）
import { useEffect, useState } from "react";
import { Link } from "react-router";
import { useQueryClient } from "@tanstack/react-query";

import { errorText } from "../../api/hooks";
import { Icon } from "../../components/Icon";
import { t } from "../../i18n";
import { Badge, Button, Drawer, IconButton, Tabs, TabsContent, TabsList, TabsTrigger, Tooltip, cn } from "../../ui";
import { useAnalysisModels } from "../analysis/ModelPicker";
import type { SkillVersionRef } from "../analysis/AnalysisInteractions";
import { compactChatRun, type ChatRun } from "./chatApi";
import { CONTEXT_PARTS, resolveRunUsage } from "./ContextRing";
import { DatasetsPanel } from "./DatasetsPanel";
import { useEvidenceHighlight } from "./evidenceHighlight";
import { TOOL_DISPLAY_NAME } from "./StepRow";

export interface ContextPanelProps {
  open: boolean;
  onClose: () => void;
  /** 窄屏或抽屉模式下以右侧 Drawer 浮层展现，宽屏作为第三列嵌入。 */
  asDrawer?: boolean;
  run?: ChatRun | null;
  live?: boolean;
  onOpenFullDataset?: (refId: string) => void;
}

function formatTokens(n: number): string {
  if (n >= 1_000_000) return `${+(n / 1_000_000).toFixed(1)}M`;
  if (n >= 1_000) return `${+(n / 1_000).toFixed(n >= 100_000 ? 0 : 1)}k`;
  return String(Math.round(n));
}

function ContextOverview({ run, live }: { run?: ChatRun | null; live?: boolean }) {
  const models = useAnalysisModels();
  const qc = useQueryClient();
  const [compacting, setCompacting] = useState(false);
  const [note, setNote] = useState<string | null>(null);

  const { used, capacity, parts, cumulativeInput } = resolveRunUsage(run, models.data?.models ?? []);
  const steps = run?.steps ?? [];
  const toolCounts = new Map<string, { count: number; failed: number; ms: number }>();
  for (const s of steps) {
    if (s.kind === "model" || s.tool === "message") continue;
    const key = s.tool ?? s.kind;
    const cur = toolCounts.get(key) ?? { count: 0, failed: 0, ms: 0 };
    cur.count += 1;
    if (s.status !== "ok" && s.status !== "skipped") cur.failed += 1;
    cur.ms += Number(s.duration_ms ?? 0);
    toolCounts.set(key, cur);
  }

  const report = (run?.report ?? {}) as {
    experience_versions?: { id: string; version: number }[];
    skill_versions?: SkillVersionRef[];
  };
  const experiences = report.experience_versions ?? [];
  const skills = report.skill_versions ?? [];

  const partValues = CONTEXT_PARTS.map((p) => ({ ...p, value: Number(parts?.[p.key] ?? 0) }));
  const partsTotal = partValues.reduce((sum, p) => sum + p.value, 0);
  const showCumulative = partsTotal > 0 && cumulativeInput > used * 1.15;
  const scale = capacity > 0 ? Math.max(capacity, used) : Math.max(used, 1);

  const handleCompact = async () => {
    if (!run || compacting) return;
    setCompacting(true);
    setNote(null);
    try {
      await compactChatRun(run.id);
      setNote(live ? t("将在下一步之前压缩") : t("上下文已压缩"));
      void qc.invalidateQueries({ queryKey: ["analysis-run", run.id] });
    } catch (err) {
      setNote(errorText(err));
    } finally {
      setCompacting(false);
    }
  };

  return (
    <div className="flex flex-col gap-4">
      {/* 上下文构成 */}
      <section className="rounded-lg border border-line-subtle bg-surface p-3">
        <div className="mb-2 flex items-center justify-between gap-2">
          <h3 className="m-0 text-caption-strong text-fg">{t("上下文构成")}</h3>
          <span className="font-code text-mono-micro tabular-nums text-fg-secondary">
            {used > 0 ? formatTokens(used) : "0"}
            {capacity > 0 ? ` / ${formatTokens(capacity)}` : " tokens"}
          </span>
        </div>
        <div className="mb-2.5 flex h-2 w-full overflow-hidden rounded-full bg-raised">
          {partsTotal > 0 ? (
            partValues.map((p) =>
              p.value > 0 ? (
                <span
                  key={p.key}
                  style={{ width: `${Math.max(1.5, (p.value / scale) * 100)}%`, backgroundColor: p.colorVar }}
                />
              ) : null,
            )
          ) : (
            <span
              className="h-full bg-accent"
              style={{ width: `${capacity > 0 ? Math.min(100, (used / scale) * 100) : 0}%` }}
            />
          )}
        </div>
        {partsTotal > 0 ? (
          <dl className="m-0 grid grid-cols-2 gap-x-3 gap-y-1 text-caption">
            {partValues.map((p) => (
              <div key={p.key} className="flex items-center justify-between">
                <dt className="flex items-center gap-1.5 text-fg-secondary">
                  <span
                    className="inline-block h-2 w-2 rounded-full"
                    style={{ backgroundColor: p.colorVar }}
                    aria-hidden="true"
                  />
                  {p.label}
                </dt>
                <dd className="m-0 font-code tabular-nums text-fg">{formatTokens(p.value)}</dd>
              </div>
            ))}
          </dl>
        ) : null}
        {showCumulative ? (
          <div className="mt-2 font-code text-mono-micro tabular-nums text-fg-tertiary">
            {t("累计消耗 {{v1}}", { v1: formatTokens(cumulativeInput) })}
          </div>
        ) : null}
        {run ? (
          <div className="mt-3 flex items-center justify-between gap-2 border-t border-line-subtle pt-2.5">
            <Button size="xs" variant="secondary" loading={compacting} onClick={() => void handleCompact()}>
              <Icon name="fit" small />
              {t("压缩上下文")}
            </Button>
            {note ? <span className="truncate text-caption text-fg-secondary">{note}</span> : null}
          </div>
        ) : null}
      </section>

      {/* 已调用工具 */}
      <section className="rounded-lg border border-line-subtle bg-surface p-3">
        <div className="mb-2 flex items-center justify-between">
          <h3 className="m-0 text-caption-strong text-fg">{t("已调用工具")}</h3>
          <span className="text-caption tabular-nums text-fg-tertiary">{toolCounts.size}</span>
        </div>
        {toolCounts.size === 0 ? (
          <p className="m-0 text-caption text-fg-tertiary">{t("本轮尚未调用工具")}</p>
        ) : (
          <ul className="m-0 flex list-none flex-col gap-1.5 p-0">
            {[...toolCounts.entries()].map(([name, info]) => (
              <li key={name} className="flex items-center justify-between gap-2 text-caption">
                <span className="truncate text-fg">{TOOL_DISPLAY_NAME[name] ?? name}</span>
                <span className="flex shrink-0 items-center gap-1.5 font-code tabular-nums text-fg-tertiary">
                  <span>×{info.count}</span>
                  {info.failed > 0 ? (
                    <Tooltip content={t("失败次数")}>
                      <Badge tone="danger" size="sm">
                        {t("{{count}} 失败", { count: info.failed })}
                      </Badge>
                    </Tooltip>
                  ) : null}
                </span>
              </li>
            ))}
          </ul>
        )}
      </section>

      {/* 经验与技能 */}
      <section className="rounded-lg border border-line-subtle bg-surface p-3">
        <h3 className="m-0 mb-2 text-caption-strong text-fg">{t("知识与技能")}</h3>
        <div className="flex flex-col gap-2 text-caption">
          <div className="flex items-center justify-between">
            <span className="text-fg-secondary">{t("引用的经验")}</span>
            {experiences.length > 0 ? (
              <Link to="/analysis/experiences" className="text-accent-text hover:underline">
                {t("用到经验 {{count}} 条", { count: experiences.length })}
              </Link>
            ) : (
              <span className="text-fg-tertiary">0</span>
            )}
          </div>
          {skills.length > 0 ? (
            <div className="flex flex-col gap-1.5">
              <span className="text-fg-secondary">{t("引用的技能")}</span>
              <div className="flex flex-wrap gap-1.5">
                {skills.map((sk) => (
                  <Link
                    key={sk.version_id ?? `${sk.id}-${sk.version}`}
                    to={`/skills/market?skill=${encodeURIComponent(sk.id)}`}
                    className="inline-flex items-center gap-1 rounded-sm border border-line-subtle bg-raised px-2 py-0.5 text-caption text-fg hover:border-line-strong"
                  >
                    <Icon name="skill" small />
                    <span>{sk.name}</span>
                  </Link>
                ))}
              </div>
            </div>
          ) : (
            <div className="flex items-center justify-between">
              <span className="text-fg-secondary">{t("引用的技能")}</span>
              <span className="text-fg-tertiary">{t("未引用")}</span>
            </div>
          )}
        </div>
      </section>
    </div>
  );
}

export function ContextPanel({ open, onClose, asDrawer = false, run, live, onOpenFullDataset }: ContextPanelProps) {
  const datasets = run?.datasets ?? [];
  const { flash } = useEvidenceHighlight();
  const [tab, setTab] = useState<"evidence" | "context">("evidence");

  // 点击 D# 角标时自动切到证据 Tab
  useEffect(() => {
    if (flash && run && flash.runId === run.id) {
      setTab("evidence");
    }
  }, [flash, run]);

  useEffect(() => {
    if (datasets.length > 0) {
      setTab("evidence");
    }
  }, [datasets.length, run?.id]);

  const body = (
    <Tabs value={tab} onValueChange={(v) => setTab(v as "evidence" | "context")} className="flex h-full min-h-0 flex-col">
      <div className="flex h-14 shrink-0 items-center justify-between gap-2 border-b border-line px-3">
        <TabsList className="border-b-0">
          <TabsTrigger value="evidence" count={datasets.length}>
            {t("证据")}
          </TabsTrigger>
          <TabsTrigger value="context">{t("上下文")}</TabsTrigger>
        </TabsList>
        {!asDrawer ? (
          <IconButton
            size="xs"
            variant="ghost"
            label={t("收起右侧面板")}
            icon={<Icon name="close" small />}
            onClick={onClose}
          />
        ) : null}
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto p-3">
        <TabsContent value="evidence" className="mt-0">
          {run ? (
            <DatasetsPanel run={run} onOpenFullDataset={onOpenFullDataset} />
          ) : (
            <p className="m-0 text-caption text-fg-tertiary">{t("发起提问后，相关数据集会显示在这里")}</p>
          )}
        </TabsContent>
        <TabsContent value="context" className="mt-0">
          <ContextOverview run={run} live={live} />
        </TabsContent>
      </div>
    </Tabs>
  );

  if (asDrawer) {
    return (
      <Drawer open={open} onOpenChange={(next) => !next && onClose()} title={t("证据与上下文")} size="md">
        {body}
      </Drawer>
    );
  }

  return (
    <aside
      aria-label={t("证据与上下文")}
      data-open={open || undefined}
      className={cn(
        "chat-context-pane shrink-0 overflow-hidden border-l bg-base transition-[width,border-color]",
        open ? "w-96 border-line" : "w-0 border-transparent",
      )}
    >
      {open ? <div className="flex h-full w-96 flex-col">{body}</div> : null}
    </aside>
  );
}
