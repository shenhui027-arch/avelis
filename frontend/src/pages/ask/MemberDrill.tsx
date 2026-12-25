import { useContext, useEffect, useRef, useState, type ReactNode } from "react";

import { api, ApiError, unwrap, type Schemas } from "../../api/client";
import { useNumberStyle, type Answer } from "../../api/hooks";
import { ChartPanel } from "../../components/charts/ChartPanel";
import { MemberSelection } from "../../components/charts/MemberSelection";
import { useGenUiSelection } from "../../genui/selection";
import { t } from "../../i18n";
import { formatValue } from "../../numbers";
import { AnswerBasis, ResultTable } from "./AnswerPrimitives";
import { columnLabel, type AskResult } from "./presentation";
import { SelectionActions, type DrillGrain } from "./SelectionActions";

type Source = Pick<Schemas["SelectionIn"], "answer_id" | "run_id" | "step_seq"> & { dataset_ref?: string };
type Member = { dimension: string; value: string };
type DrillMode = "trend" | "compare" | "dimension";
type State = {
  member: Member;
  extraMembers: string[];
  basis?: Answer;
  drill?: Answer;
  drillMode?: DrillMode;
  drillLabel?: string;
  pending?: boolean;
  error?: string;
};

/** Scope selection to one authorized surface. Supports day/week/month grain, multi-member compare, dimension drill-down, and quoting into SelectionContext. */
export function MemberDrill({ source, result, children }: { source?: Source; result: AskResult; children: ReactNode }) {
  const parent = useContext(MemberSelection);
  const roles = Object.values(result.column_roles ?? {});
  if (!source || parent || roles.filter(c => c.role === "dimension").length !== 1 || roles.some(c => c.role === "time")) {
    return children;
  }
  return <DrillSurface key={JSON.stringify(source)} source={source}>{children}</DrillSurface>;
}

function DrillSurface({ source, children }: { source: Source; children: ReactNode }) {
  const style = useNumberStyle();
  const selectionCtx = useGenUiSelection();
  const [state, setState] = useState<State>();
  const [grain, setGrain] = useState<DrillGrain>("day");
  const [evidence, setEvidence] = useState(false);
  const [hidden, setHidden] = useState(false);
  const [quoted, setQuoted] = useState(false);
  const request = useRef<AbortController | null>(null);
  const trigger = useRef<HTMLElement | null>(null);
  const details = useRef<HTMLDivElement>(null);

  useEffect(() => () => request.current?.abort(), []);
  useEffect(() => {
    if (state?.basis && trigger.current?.matches(":focus-visible")) {
      details.current?.querySelector("button")?.focus({ preventScroll: true });
    }
  }, [state?.basis]);
  useEffect(() => {
    if (state?.basis && !state.pending) details.current?.scrollIntoView({ block: "nearest" });
  }, [state?.basis, state?.drill, state?.pending, evidence]);

  const clear = () => {
    request.current?.abort();
    setState(undefined);
    setEvidence(false);
    setQuoted(false);
    trigger.current?.focus({ preventScroll: true });
  };

  async function loadBasis(member: Member, extraMembers: string[] = []) {
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    const baseSource = { answer_id: source.answer_id, ...(source.run_id ? { run_id: source.run_id, step_seq: source.step_seq } : {}) };
    const body = extraMembers.length
      ? { ...baseSource, dimension: member.dimension, values: [member.value, ...extraMembers] }
      : { ...baseSource, ...member };
    setState({ member, extraMembers, pending: true });
    setEvidence(false);
    setQuoted(false);
    try {
      const response = await unwrap(api.POST("/api/ask/selection", { body: body as never, signal: controller.signal }));
      if (!controller.signal.aborted) setState({ member, extraMembers, basis: response });
    } catch (error) {
      if (controller.signal.aborted) return;
      if (error instanceof ApiError && [401, 403, 404].includes(error.status)) {
        setState(undefined);
        setHidden(true);
      } else {
        setState({
          member,
          extraMembers,
          error: error instanceof ApiError && error.status === 409 ? t("请重新确认口径、时间和筛选条件") : t("加载失败"),
        });
      }
    }
  }

  async function runDrill(mode: DrillMode, nextGrain: DrillGrain, drillDimension?: string) {
    if (!state?.basis) return;
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    const baseSource = { answer_id: source.answer_id, ...(source.run_id ? { run_id: source.run_id, step_seq: source.step_seq } : {}) };
    const allMembers = [state.member.value, ...state.extraMembers.filter((m) => m !== state.member.value)];
    const endpoint = mode === "compare" ? "/api/ask/compare" : "/api/ask/drill";
    const body: Record<string, unknown> = {
      ...baseSource,
      dimension: state.member.dimension,
      time_grain: nextGrain,
      ...(allMembers.length > 1 ? { values: allMembers } : { value: state.member.value }),
      ...(drillDimension ? { drill_dimension: drillDimension } : {}),
    };
    const label =
      mode === "dimension" && drillDimension
        ? `${allMembers.join("、")} · ${drillDimension}`
        : mode === "compare"
          ? `${allMembers.join(" vs ")} · ${nextGrain === "week" ? t("按周") : nextGrain === "month" ? t("按月") : t("按日")}`
          : `${state.member.value} · ${nextGrain === "week" ? t("按周趋势") : nextGrain === "month" ? t("按月趋势") : t("按日趋势")}`;

    setState({ ...state, pending: true });
    setEvidence(false);
    try {
      const response = await unwrap(api.POST(endpoint as "/api/ask/drill", { body: body as never, signal: controller.signal }));
      if (!controller.signal.aborted) {
        setState({ ...state, drill: response as Answer, drillMode: mode, drillLabel: label, pending: false });
      }
    } catch (error) {
      if (controller.signal.aborted) return;
      if (error instanceof ApiError && [401, 403, 404].includes(error.status)) {
        setState(undefined);
        setHidden(true);
      } else {
        setState({
          ...state,
          pending: false,
          error: error instanceof ApiError && error.status === 409 ? t("请重新确认口径、时间和筛选条件") : t("加载失败"),
        });
      }
    }
  }

  if (hidden) return <div className="av-banner av-banner--warn" role="alert">{t("没有访问权限")}</div>;

  const select = (dimension: string, value: string) => {
    if (state?.member.dimension === dimension && state.member.value === value && !state.error) return;
    trigger.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    // If clicking a second member on the same dimension while a panel is open, add it for multi-member comparison.
    if (state?.basis && state.member.dimension === dimension && state.member.value !== value) {
      const exists = state.extraMembers.includes(value);
      const nextExtra = exists ? state.extraMembers.filter((m) => m !== value) : [...state.extraMembers, value].slice(0, 9);
      void loadBasis(state.member, nextExtra);
      return;
    }
    void loadBasis({ dimension, value });
  };

  const basis = state?.basis;
  const result = basis?.result as AskResult | undefined;
  const measure = result?.columns?.find(c => result.column_roles?.[c]?.role === "measure");
  const intent = basis?.intent as {
    start_date: string;
    end_date: string;
    limit?: number;
    filters: { dimension: string; values: string[] }[];
    share_by?: string[];
  } | undefined;
  const scope = intent && [
    measure && result && columnLabel(result, measure),
    [intent.start_date, intent.end_date].join(" ~ "),
    ...intent.filters.map(f => f.dimension + " = " + f.values.join(t("、"))),
  ].filter(Boolean).join(" · ");
  const base = intent?.share_by?.length
    ? basis?.evidence?.share_denominator
    : !intent?.limit && !result?.truncated
      ? result?.charts?.find(c => c.kind === "pie" || c.kind === "donut")?.total
      : null;
  const denominator = intent?.share_by?.length || base != null
    ? t("当前权限范围内 · {{value}}", { value: base == null || !measure ? t("未知") : formatValue(base, result?.units?.[measure], style) })
    : undefined;

  // Extract lawful sibling dimensions if metric evidence exposes allowed dimensions
  const metricDims = ((basis?.evidence as { dimensions?: { name: string; label?: string }[] } | undefined)?.dimensions ?? [])
    .filter((d) => d.name && d.name !== state?.member.dimension)
    .map((d) => ({ value: d.name, label: d.label ?? d.name }));

  const handleQuoteToFollowup = selectionCtx.enabled && state
    ? () => {
        const members = [state.member.value, ...state.extraMembers.filter((m) => m !== state.member.value)];
        const ok = selectionCtx.addSelection({
          id: `drill:${source.answer_id}:${state.member.dimension}:${members.join(",")}`,
          answer_id: source.answer_id,
          run_id: source.run_id ?? undefined,
          dataset_ref: source.dataset_ref,
          kind: "members",
          dimension: state.member.dimension,
          members,
          label: `${result ? columnLabel(result, state.member.dimension) : state.member.dimension} · ${members.join("、")}`,
        });
        if (ok) setQuoted(true);
      }
    : undefined;

  const drillResult = state?.drill?.result as AskResult | undefined;

  return <>
    <MemberSelection.Provider value={{ select, selected: state?.member }}>{children}</MemberSelection.Provider>
    {state ? (
      <div className="av-member-details" ref={details}>
        {basis && result ? (
          <SelectionActions
            dimension={columnLabel(result, state.member.dimension)}
            value={state.member.value}
            extraMembers={state.extraMembers}
            scope={scope}
            denominator={denominator}
            grain={grain}
            onGrainChange={(next) => {
              setGrain(next);
              if (state.drill && state.drillMode !== "dimension") {
                void runDrill(state.drillMode ?? "trend", next);
              }
            }}
            drillDimensions={metricDims.length ? metricDims : undefined}
            onDrillDimension={(dim) => void runDrill("dimension", grain, dim)}
            pending={state.pending}
            onTrend={() => void runDrill("trend", grain)}
            onCompare={() => void runDrill("compare", grain)}
            onQuoteToFollowup={handleQuoteToFollowup}
            quoted={quoted}
            onEvidence={() => setEvidence(!evidence)}
            onClear={clear}
          />
        ) : (
          <div className="av-actions">
            <span role="status">{state.error ?? t("处理中…")}</span>
            <button type="button" className="av-btn av-btn--ghost" onClick={clear}>{t("清除")}</button>
          </div>
        )}
        {basis && evidence ? <AnswerBasis a={basis} /> : null}
        {state.drill && drillResult ? (
          <>
            <h3>{state.drillLabel}</h3>
            {drillResult.rows?.length ? (
              <ChartPanel charts={drillResult.charts ?? []} title={state.drill.question}>
                <ResultTable result={drillResult} dimensions={[]} />
              </ChartPanel>
            ) : (
              <p>{t("没有符合条件的数据")}</p>
            )}
            <AnswerBasis a={state.drill} />
          </>
        ) : null}
      </div>
    ) : null}
  </>;
}
