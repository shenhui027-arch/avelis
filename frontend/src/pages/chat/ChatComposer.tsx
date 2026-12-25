// 统一商业级对话输入框（复刻 Picus Composer，合并原 Avelis Composer / Interject / FollowupForm）：
// - 顶部可折叠芯片区：页面上下文 SubjectChip + 选区引用 SelectionChip（上限 32 条，Esc 清空 / Ctrl+Z 撤销）+ 技能标签
// - 运行中提示条 + Steer「追加」按钮 + 同位变形 Send ⇄ Stop 按钮
// - 底部工具栏：+ 技能 / 时间范围 / 确认依据 / 模型与思考强度 / 定时 / 四段 ContextRing
// - 按会话 ID 持久草稿（切会话不丢字、发送失败回填）
import { useEffect, useRef, useState, type KeyboardEvent, type RefObject } from "react";

import { useTimeZone } from "../../api/hooks";
import { Icon } from "../../components/Icon";
import { isImeComposing } from "../../components/shortcuts";
import { lastMonths } from "../../format";
import { MAX_SELECTIONS, useGenUiSelection, type AvelisSelectionRef } from "../../genui/selection";
import { t } from "../../i18n";
import type { PageSubject, PageSubjectKind } from "../../layout/askDock";
import type { HostState } from "../../layout/hostContext";
import { DateRange, Notice, Tooltip, cn } from "../../ui";
import { ChipMenu, SkillPickerTrigger, SkillTags, useSkillPicker } from "../analysis/ComposeOptions";
import { ModelPicker, useModelChoice, type ModelChoice } from "../analysis/ModelPicker";
import type { ChatRun } from "./chatApi";
import { ContextRing } from "./ContextRing";
import { updateDraft, useChatDraft, type FixedWindow, type WindowKind } from "./draftStore";

const SUBJECT_ICON: Record<PageSubjectKind, string> = {
  metric: "metric",
  asset: "table",
  dashboard_card: "chart",
  lineage_node: "lineage",
  change_set: "change",
  dashboard: "dashboard",
  domain: "domain",
};

const SUBJECT_LABEL: Record<PageSubjectKind, string> = {
  metric: t("指标"),
  asset: t("数据资产"),
  dashboard_card: t("看板卡片"),
  lineage_node: t("血缘节点"),
  change_set: t("变更集"),
  dashboard: t("看板"),
  domain: t("业务域"),
};

const SELECTION_ICON: Record<AvelisSelectionRef["kind"], string> = {
  rows: "table",
  time_range: "analysis",
  members: "filter",
  cells: "grid",
  dataset: "db",
  message: "source",
  cause: "target",
};

const shortDate = (iso: string) => (iso ? `${Number(iso.slice(5, 7))}/${Number(iso.slice(8, 10))}` : "…");

export function buildWindowPayload(kind: WindowKind, fixed: FixedWindow) {
  if (kind === "none") return undefined;
  if (kind === "last_month") return { kind };
  return {
    kind,
    start: fixed.start,
    end: fixed.end,
    compare_start: fixed.cs || undefined,
    compare_end: fixed.ce || undefined,
  };
}

function SubjectChipRow({
  subject,
  onDismiss,
}: {
  subject: PageSubject | null;
  onDismiss?: () => void;
}) {
  if (!subject) return null;
  const range =
    subject.from_date && subject.to_date ? `${subject.from_date} ~ ${subject.to_date}` : "";
  return (
    <div className={cn("flex flex-wrap items-center gap-1.5 px-3 pt-2.5", subject.kind === "metric" && "av-compose__metric")}>
      <span className="inline-flex h-6 max-w-full items-center gap-1.5 rounded-sm border border-line bg-raised/70 pr-1 pl-2 text-caption">
        <Icon name={SUBJECT_ICON[subject.kind]} small className="shrink-0 text-accent-text" />
        <span className="shrink-0 text-fg-tertiary">{SUBJECT_LABEL[subject.kind]}</span>
        <Tooltip content={range ? `${subject.name} · ${range}` : subject.name}>
          <span className="min-w-0 truncate font-medium text-fg">{subject.name}</span>
        </Tooltip>
        {range ? <span className="shrink-0 font-code text-mono-micro text-fg-tertiary">{range}</span> : null}
        {onDismiss ? (
          <button
            type="button"
            aria-label={t("移除上下文")}
            onClick={onDismiss}
            className="avu-reset inline-flex h-5 w-5 shrink-0 cursor-pointer items-center justify-center rounded-xs text-fg-tertiary transition-colors hover:bg-active hover:text-fg"
          >
            <Icon name="close" small />
          </button>
        ) : null}
      </span>
    </div>
  );
}

function SelectionChipItem({
  item,
  onRemove,
}: {
  item: AvelisSelectionRef;
  onRemove: () => void;
}) {
  const summary = [item.label, item.detail].filter(Boolean).join(" · ");
  const detailTip = [
    item.dataset_ref ? `${t("数据集")} ${item.dataset_ref}` : "",
    item.rows?.length ? t("已选 {{count}} 行", { count: item.rows.length }) : "",
    item.time_from && item.time_to ? `${item.time_from} ~ ${item.time_to}` : "",
    item.members?.length ? item.members.join(" / ") : "",
    item.quote ? `“${item.quote}”` : "",
  ]
    .filter(Boolean)
    .join(" · ");

  return (
    <span className="inline-flex h-6 max-w-full items-center gap-1.5 rounded-sm border border-accent/40 bg-accent-subtle/60 pr-1 pl-2 text-caption">
      <Icon name={SELECTION_ICON[item.kind]} small className="shrink-0 text-accent-text" />
      {item.dataset_ref ? (
        <span className="shrink-0 font-code text-mono-micro text-accent-text">{item.dataset_ref}</span>
      ) : null}
      <Tooltip content={detailTip || summary}>
        <span className="min-w-0 max-w-52 truncate font-medium text-fg">{summary}</span>
      </Tooltip>
      <button
        type="button"
        aria-label={t("移除引用")}
        onClick={onRemove}
        className="avu-reset inline-flex h-5 w-5 shrink-0 cursor-pointer items-center justify-center rounded-xs text-fg-tertiary transition-colors hover:bg-active hover:text-fg"
      >
        <Icon name="close" small />
      </button>
    </span>
  );
}

export interface ChatComposerSubmit {
  text: string;
  skills: string[];
  window?: Record<string, unknown>;
  confirmation_mode: "auto" | "always";
  model?: { provider_id: string; model_id: string };
  reasoning_effort?: string | null;
  selections: AvelisSelectionRef[];
  context?: PageSubject | null;
  host_state?: HostState | null;
}

export interface ChatComposerProps {
  /** 草稿作用域键（conversationId 或 runId，新会话传 undefined）。 */
  draftId?: string;
  variant?: "page" | "panel";
  /** 当前最新一轮（存在时为追问/运行态；不存在时为新建提问态）。 */
  run?: ChatRun | null;
  busy?: boolean;
  submitting?: boolean;
  subject?: PageSubject | null;
  hostState?: HostState | null;
  onDismissSubject?: () => void;
  inputRef?: RefObject<HTMLTextAreaElement | null>;
  onSend: (payload: ChatComposerSubmit) => Promise<void> | void;
  onSteer?: (text: string) => Promise<void> | void;
  onStop?: () => Promise<void> | void;
  onOpenSchedule?: (payload: ChatComposerSubmit) => void;
  placeholder?: string;
  hideDisclaimer?: boolean;
}

export function ChatComposer({
  draftId,
  variant = "page",
  run,
  busy = false,
  submitting = false,
  subject = null,
  hostState = null,
  onDismissSubject,
  inputRef: externalInputRef,
  onSend,
  onSteer,
  onStop,
  onOpenSchedule,
  placeholder,
  hideDisclaimer = false,
}: ChatComposerProps) {
  const tz = useTimeZone();
  const selection = useGenUiSelection();
  const draft = useChatDraft(draftId);
  const picker = useModelChoice(run?.model_choice ?? undefined);

  const [steerBusy, setSteerBusy] = useState(false);
  const [stopBusy, setStopBusy] = useState(false);

  const fixed = draft.fixedWindow ?? lastMonths(tz);
  const setText = (next: string) => updateDraft(draftId, (cur) => ({ ...cur, text: next }));
  const skillPicker = useSkillPicker(draft.text, setText, draft.skills);

  // 将 skillPicker 变更同步回会话草稿
  const prevSkillsRef = useRef(skillPicker.skills);
  useEffect(() => {
    if (prevSkillsRef.current !== skillPicker.skills) {
      prevSkillsRef.current = skillPicker.skills;
      updateDraft(draftId, (cur) => ({ ...cur, skills: skillPicker.skills }));
    }
  }, [draftId, skillPicker.skills]);

  const setMergedRef = (el: HTMLTextAreaElement | null) => {
    (skillPicker.textareaRef as { current: HTMLTextAreaElement | null }).current = el;
    if (externalInputRef) {
      (externalInputRef as { current: HTMLTextAreaElement | null }).current = el;
    }
  };

  // 自动增高 textarea
  useEffect(() => {
    const el = skillPicker.textareaRef.current;
    if (!el) return;
    el.style.height = "auto";
    const maxH = variant === "panel" ? 132 : 180;
    el.style.height = `${Math.min(el.scrollHeight, maxH)}px`;
  }, [draft.text, variant, skillPicker.textareaRef]);

  const isFollowup = Boolean(run);
  const trimmed = draft.text.trim();
  const canSend = !busy && !submitting && trimmed.length > 0;
  const canSteer = busy && Boolean(onSteer) && trimmed.length > 0 && !steerBusy;

  const buildPayload = (): ChatComposerSubmit => {
    const mc = picker.choice as ModelChoice | null;
    return {
      text: trimmed,
      skills: skillPicker.skills,
      window: !isFollowup ? buildWindowPayload(draft.windowKind, fixed) : undefined,
      confirmation_mode: draft.confirmMode,
      ...(mc ? { model: { provider_id: mc.provider_id, model_id: mc.model_id }, reasoning_effort: mc.reasoning_effort } : {}),
      selections: selection.selections,
      context: subject,
      host_state: hostState,
    };
  };

  const handleSend = () => {
    if (!canSend) return;
    const payload = buildPayload();
    skillPicker.clear();
    void onSend(payload);
  };

  const handleSteer = async () => {
    if (!canSteer || !onSteer) return;
    const textToSend = trimmed;
    setSteerBusy(true);
    setText("");
    try {
      await onSteer(textToSend);
    } catch {
      updateDraft(draftId, (cur) => ({
        ...cur,
        text: [textToSend, cur.text.trim()].filter(Boolean).join("\n"),
      }));
    } finally {
      setSteerBusy(false);
    }
  };

  const handleStop = async () => {
    if (!onStop || stopBusy) return;
    setStopBusy(true);
    try {
      await onStop();
    } finally {
      setStopBusy(false);
    }
  };

  const handleKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (skillPicker.onTextareaKeyDown(e)) return;
    if (e.key === "Enter" && !e.shiftKey && !isImeComposing(e)) {
      e.preventDefault();
      if (canSend) handleSend();
      else if (canSteer) void handleSteer();
    }
  };

  const resolvedPlaceholder =
    placeholder ??
    (busy && onSteer
      ? t("补充说明或修正方向，将在下一步生效…")
      : selection.selections.length > 0
        ? t("针对已引用的内容追问或对比…")
        : isFollowup
          ? t("追问、指正或补充规则")
          : t("问一个数，或者问为什么变了、有什么关系"));

  const selCount = selection.selections.length;

  return (
    <div className="chat-compose w-full">
      <div
        className={cn(
          "chat-composer flex flex-col rounded-xl border border-line bg-surface shadow-card transition-[border-color,box-shadow] hover:border-line-strong",
          "focus-within:border-accent focus-within:shadow-ring",
        )}
        onClick={(e) => {
          if (e.target === e.currentTarget) skillPicker.textareaRef.current?.focus();
        }}
      >
        {/* 1. 页面上下文芯片 */}
        <SubjectChipRow subject={subject} onDismiss={onDismissSubject} />

        {/* 2. 可折叠选区引用芯片区（支持 Esc 清空 / Ctrl+Z 撤销 / 32 条上限） */}
        <div className="chat-fold" data-open={selCount > 0}>
          <div>
            {selCount > 0 ? (
              <div className="flex items-start gap-2 px-3 pt-2.5">
                <div
                  role="group"
                  aria-label={t("已引用 {{count}} 项", { count: selCount })}
                  className="flex max-h-20 min-w-0 flex-1 flex-wrap gap-1.5 overflow-y-auto"
                >
                  {selection.selections.map((item) => (
                    <SelectionChipItem
                      key={item.id}
                      item={item}
                      onRemove={() => selection.removeSelection(item.id)}
                    />
                  ))}
                </div>
                <div className="flex shrink-0 items-center gap-1">
                  {selection.canUndo ? (
                    <Tooltip content={t("撤销引用改动（Ctrl+Z）")}>
                      <button
                        type="button"
                        aria-label={t("撤销引用改动")}
                        onClick={selection.undoSelection}
                        className="avu-reset inline-flex h-6 w-6 cursor-pointer items-center justify-center rounded-sm text-fg-tertiary hover:bg-raised hover:text-fg"
                      >
                        <Icon name="refresh" small />
                      </button>
                    </Tooltip>
                  ) : null}
                  {selCount > 1 ? (
                    <button
                      type="button"
                      onClick={selection.clearSelections}
                      className="avu-reset cursor-pointer rounded-sm px-1.5 py-0.5 text-caption tabular-nums text-fg-tertiary transition-colors hover:bg-raised hover:text-fg"
                    >
                      {t("清空引用 ({{count}})", { count: selCount })}
                    </button>
                  ) : null}
                </div>
              </div>
            ) : null}
          </div>
        </div>

        {/* 选区超限提示 */}
        {selection.budgetError ? (
          <div className="px-3 pt-2">
            <Notice tone="warn" variant="inline" onDismiss={selection.clearBudgetError}>
              {selection.budgetError || t("最多引用 {{count}} 项", { count: MAX_SELECTIONS })}
            </Notice>
          </div>
        ) : null}

        {/* 3. 已选技能标签 */}
        {skillPicker.skills.length > 0 ? (
          <div className="px-3 pt-2">
            <SkillTags skills={skillPicker.skills} onRemove={skillPicker.remove} />
          </div>
        ) : null}

        {/* 4. 运行中插话提示条 */}
        {busy && onSteer ? (
          <div
            role="status"
            className="flex items-center gap-2 border-b border-line-subtle bg-raised/50 px-3.5 py-1.5 text-caption text-fg-secondary"
          >
            <span className="h-1.5 w-1.5 shrink-0 animate-pulse rounded-full bg-accent" aria-hidden="true" />
            <span className="truncate">{t("运行中可随时输入补充指令，将在下一次工具调用前生效")}</span>
          </div>
        ) : null}

        {/* 5. 文本输入区 */}
        <label className="block px-3.5 pt-3 pb-1.5">
          <span className="av-sr">{t("分析问题")}</span>
          <textarea
            ref={setMergedRef}
            id={isFollowup && run ? `fu-${run.id}` : "aq"}
            rows={variant === "panel" ? 2 : 1}
            maxLength={4000}
            value={draft.text}
            placeholder={resolvedPlaceholder}
            {...skillPicker.textareaProps}
            onKeyDown={handleKeyDown}
            className="avu-reset block min-h-6 w-full resize-none border-0 bg-transparent text-reading text-fg outline-none placeholder:text-fg-tertiary"
          />
        </label>

        {/* 6. 底部工具栏 */}
        <div className="flex flex-wrap items-center gap-1 px-2.5 pt-1 pb-2">
          <SkillPickerTrigger state={skillPicker} />

          {!isFollowup ? (
            <>
              <Tooltip content={t("自动识别提问中的时间范围，也可手动指定对比期")}>
                <span className="inline-flex">
                  <ChipMenu
                    icon="calendar"
                    title={t("时间范围")}
                    value={draft.windowKind}
                    onChange={(v) => updateDraft(draftId, (cur) => ({ ...cur, windowKind: v }))}
                    keepOpenFor="fixed"
                    display={draft.windowKind === "fixed" ? `${shortDate(fixed.start)}–${shortDate(fixed.end)}` : undefined}
                    options={[
                      { value: "none", label: t("按问题理解"), hint: t("从问题中识别时间，未指定时询问") },
                      { value: "last_month", label: t("上月对比前月"), hint: t("上一个自然月，对比它的前一个月") },
                      { value: "fixed", label: t("指定日期"), hint: t("自己选本期与对比期") },
                    ]}
                  >
                    {draft.windowKind === "fixed" ? (
                      <div className="flex flex-col gap-2 pt-1">
                        <div className="flex flex-col gap-1">
                          <span className="text-micro text-fg-tertiary">{t("本期")}</span>
                          <DateRange
                            size="sm"
                            value={fixed.start && fixed.end ? { from: fixed.start, to: fixed.end } : null}
                            onChange={(r) =>
                              updateDraft(draftId, (cur) => ({
                                ...cur,
                                fixedWindow: { ...fixed, start: r?.from ?? "", end: r?.to ?? "" },
                              }))
                            }
                          />
                        </div>
                        <div className="flex flex-col gap-1">
                          <span className="text-micro text-fg-tertiary">{t("对比期")}</span>
                          <DateRange
                            size="sm"
                            value={fixed.cs && fixed.ce ? { from: fixed.cs, to: fixed.ce } : null}
                            onChange={(r) =>
                              updateDraft(draftId, (cur) => ({
                                ...cur,
                                fixedWindow: { ...fixed, cs: r?.from ?? "", ce: r?.to ?? "" },
                              }))
                            }
                          />
                        </div>
                      </div>
                    ) : null}
                  </ChipMenu>
                </span>
              </Tooltip>

              {variant === "page" ? (
                <Tooltip content={t("基于已发布口径确定性生成 SQL，仅模型推断部分需要确认")}>
                  <span className="inline-flex">
                    <ChipMenu
                      icon="shield"
                      title={t("确认依据")}
                      value={draft.confirmMode}
                      onChange={(v) => updateDraft(draftId, (cur) => ({ ...cur, confirmMode: v }))}
                      display={draft.confirmMode === "auto" ? t("仅确认推断项") : t("每次预检确认")}
                      options={[
                        { value: "auto", label: t("仅确认推断项"), hint: t("基于已发布口径确定性生成 SQL，仅推断部分需确认") },
                        { value: "always", label: t("每次预检确认"), hint: t("预检后先由你核对依据再执行分析") },
                      ]}
                    />
                  </span>
                </Tooltip>
              ) : null}
            </>
          ) : null}

          <ModelPicker state={picker} />

          <span className="ml-auto flex items-center gap-1.5">
            {selCount === 0 && selection.canUndo ? (
              <Tooltip content={t("撤销引用改动（Ctrl+Z）")}>
                <button
                  type="button"
                  aria-label={t("撤销引用改动")}
                  onClick={selection.undoSelection}
                  className="avu-reset inline-flex h-7 w-7 cursor-pointer items-center justify-center rounded-sm text-fg-tertiary hover:bg-raised hover:text-fg"
                >
                  <Icon name="refresh" small />
                </button>
              </Tooltip>
            ) : null}

            {!isFollowup && onOpenSchedule ? (
              <Tooltip content={t("按时间自动重跑这个问题")}>
                <button
                  type="button"
                  disabled={!trimmed}
                  onClick={() => onOpenSchedule(buildPayload())}
                  className="avu-reset inline-flex h-7 cursor-pointer items-center gap-1 rounded-sm px-2 text-caption text-fg-secondary transition-colors hover:bg-raised hover:text-fg disabled:cursor-not-allowed disabled:opacity-40"
                >
                  <Icon name="schedule" small />
                  <span>{t("定时")}</span>
                </button>
              </Tooltip>
            ) : null}

            <ContextRing run={run} selectedModel={picker.choice} live={busy} />

            {/* 运行中追加指令按钮（Steer） */}
            {canSteer ? (
              <Tooltip content={t("追加到当前运行（Enter）")}>
                <button
                  type="button"
                  onClick={() => void handleSteer()}
                  disabled={steerBusy}
                  className="avu-reset inline-flex h-8 cursor-pointer items-center gap-1 rounded-sm border border-line-strong bg-surface px-2.5 text-caption-strong text-fg transition-colors hover:bg-raised"
                >
                  <Icon name="enter" small />
                  <span>{t("追加")}</span>
                </button>
              </Tooltip>
            ) : null}

            {/* 同位变形 Send ⇄ Stop 按钮 */}
            <Tooltip content={busy ? t("停止生成") : t("发送（Enter）")}>
              <button
                type="button"
                aria-label={busy ? t("停止生成") : t("发送")}
                disabled={busy ? stopBusy : !canSend}
                onClick={busy ? () => void handleStop() : handleSend}
                className={cn(
                  "avu-reset av-compose__send grid h-8 w-8 shrink-0 place-items-center rounded-md transition-colors",
                  busy
                    ? "cursor-pointer bg-fg text-canvas hover:opacity-90"
                    : canSend
                      ? "cursor-pointer bg-accent-solid text-on-accent hover:bg-accent-solid-hover"
                      : "cursor-not-allowed border border-line-subtle bg-raised text-fg-tertiary",
                )}
              >
                <Icon
                  name="arrowUp"
                  small
                  className={cn(
                    "col-start-1 row-start-1 transition-all",
                    busy ? "scale-50 opacity-0" : "scale-100 opacity-100",
                  )}
                />
                <Icon
                  name="stop"
                  small
                  className={cn(
                    "col-start-1 row-start-1 transition-all",
                    busy ? "scale-100 opacity-100" : "scale-50 opacity-0",
                  )}
                />
              </button>
            </Tooltip>
          </span>
        </div>
      </div>

      {!hideDisclaimer ? (
        <p className="m-0 pt-2 text-center text-caption text-fg-tertiary">
          {t("结论基于受治理口径与可追溯数据集生成，关键决策请核验引用来源。")}
        </p>
      ) : null}
    </div>
  );
}
