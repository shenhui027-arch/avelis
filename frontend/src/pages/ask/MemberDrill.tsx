import { useContext, useEffect, useRef, useState, type ReactNode } from "react";

import { api, ApiError, unwrap, type Schemas } from "../../api/client";
import { useNumberStyle, type Answer } from "../../api/hooks";
import { ChartPanel } from "../../components/charts/ChartPanel";
import { MemberSelection } from "../../components/charts/MemberSelection";
import { t } from "../../i18n";
import { formatValue } from "../../numbers";
import { AnswerBasis, ResultTable } from "./AskPage";
import { columnLabel, type AskResult } from "./presentation";
import { SelectionActions } from "./SelectionActions";

type Source = Pick<Schemas["SelectionIn"], "answer_id" | "run_id" | "step_seq">;
type Member = { dimension: string; value: string };
type State = { member: Member; basis?: Answer; trend?: Answer; pending?: boolean; error?: string };

/** Scope selection to one authorized surface. The response never enters the conversation or the query cache. */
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
  const [state, setState] = useState<State>();
  const [evidence, setEvidence] = useState(false);
  const [hidden, setHidden] = useState(false);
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
  }, [state?.basis, state?.trend, state?.pending, evidence]);

  const clear = () => {
    request.current?.abort();
    setState(undefined);
    setEvidence(false);
    trigger.current?.focus({ preventScroll: true });
  };
  async function load(member: Member, basis?: Answer) {
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    const body = { ...source, ...member };
    setState({ member, basis, pending: true });
    setEvidence(false);
    try {
      const response = await unwrap(api.POST(basis ? "/api/ask/drill" : "/api/ask/selection",
        { body, signal: controller.signal }));
      if (!controller.signal.aborted) setState(basis ? { member, basis, trend: response } : { member, basis: response });
    } catch (error) {
      if (controller.signal.aborted) return;
      if (error instanceof ApiError && [401, 403, 404].includes(error.status)) {
        setState(undefined);
        setHidden(true);
      } else {
        setState({ member, error: error instanceof ApiError && error.status === 409
          ? t("请重新确认口径、时间和筛选条件") : t("加载失败") });
      }
    }
  }
  if (hidden) return <div className="av-banner av-banner--warn" role="alert">{t("没有访问权限")}</div>;
  const select = (dimension: string, value: string) => {
    if (state?.member.dimension === dimension && state.member.value === value && !state.error) return;
    trigger.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    void load({ dimension, value });
  };
  const basis = state?.basis;
  const result = basis?.result as AskResult | undefined;
  const measure = result?.columns?.find(c => result.column_roles?.[c]?.role === "measure");
  const intent = basis?.intent as { start_date: string; end_date: string; limit?: number; filters: { dimension: string; values: string[] }[];
    share_by?: string[] } | undefined;
  const scope = intent && [
    measure && result && columnLabel(result, measure), [intent.start_date, intent.end_date].join(" ~ "),
    ...intent.filters.map(f => f.dimension + " = " + f.values.join(t("、"))),
  ].filter(Boolean).join(" · ");
  // A plain composition has no separate share query. Use the server's explicit whole-pie total only for complete results.
  const base = intent?.share_by?.length ? basis?.evidence?.share_denominator
    : !intent?.limit && !result?.truncated ? result?.charts?.find(c => c.kind === "pie" || c.kind === "donut")?.total : null;
  const denominator = intent?.share_by?.length || base != null
    ? t("当前权限范围内 · {{value}}", { value: base == null || !measure ? t("未知") : formatValue(base, result?.units?.[measure], style) })
    : undefined;
  const trend = state?.trend;
  const daily = trend?.result as AskResult | undefined;
  return <>
    <MemberSelection.Provider value={{ select, selected: state?.member }}>{children}</MemberSelection.Provider>
    {state ? <div className="av-member-details" ref={details}>
      {basis && result ? <SelectionActions dimension={columnLabel(result, state.member.dimension)}
        value={state.member.value} scope={scope} denominator={denominator} pending={state.pending}
        onTrend={() => void load(state.member, basis)} onEvidence={() => setEvidence(!evidence)} onClear={clear} />
        : <div className="av-actions"><span role="status">{state.error ?? t("处理中…")}</span>
          <button type="button" className="av-btn av-btn--ghost" onClick={clear}>{t("清除")}</button></div>}
      {basis && evidence ? <AnswerBasis a={basis} /> : null}
      {trend && daily ? <>
        <h3>{state.member.value} · {t("按日趋势")}</h3>
        {daily.rows?.length ? <ChartPanel charts={daily.charts ?? []} title={trend.question}>
          <ResultTable result={daily} dimensions={[]} />
        </ChartPanel> : <p>{t("没有符合条件的数据")}</p>}
        <AnswerBasis a={trend} />
      </> : null}
    </div> : null}
  </>;
}
