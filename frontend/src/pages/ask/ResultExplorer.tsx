import { useMemo, useState, type ReactNode } from "react";

import type { Schemas } from "../../api/client";
import { useNumberStyle } from "../../api/hooks";
import { Select } from "../../components/ui";
import { MemberLabel } from "../../components/charts/MemberSelection";
import { t } from "../../i18n";
import { formatValue, toNumber } from "../../numbers";
import { ResultTable } from "./AnswerPrimitives";
import { cellText, columnLabel, columnRole, type AskResult } from "./presentation";

function rowDimensions(result: AskResult) {
  return (result.columns ?? []).flatMap((c, index) =>
    ["dimension", "time"].includes(columnRole(result, c) ?? "") ? [index] : []);
}

function rowLabel(row: unknown[], dimensions: number[]) {
  return dimensions.map(i => String(row[i] ?? "—")).join(" · ");
}

function PreviewNote({ result }: { result: AskResult }) {
  const count = result.rows?.length ?? 0;
  return result.truncated || (result.row_count ?? count) > count
    ? <p className="av-caption">{t("仅比较已显示的 {{count}} 行", { count })}</p> : null;
}

export type RankingDefaults = Schemas["DashboardRankingSettings"];
export type CompareDefaults = Schemas["DashboardCompareSettings"];

function ExplorerCard({ title, detail, standalone, expanded, children }: {
  title: string; detail?: string; standalone?: boolean; expanded: boolean; children: ReactNode;
}) {
  const body = <div className="av-result-card__body">{children}</div>;
  return standalone ? <div role="group" aria-label={title}>{body}</div>
    : <details className="av-result-card" open={expanded}><summary>{title}{detail ? <span>{detail}</span> : null}</summary>{body}</details>;
}

export function Ranking({ result, expanded = false, defaults, editing = false, standalone }: {
  result: AskResult; expanded?: boolean; defaults?: RankingDefaults | null; editing?: boolean; standalone?: boolean;
}) {
  const style = useNumberStyle();
  const [order, setOrder] = useState<string>(defaults?.order ?? "desc");
  const [limit, setLimit] = useState(String(defaults?.limit ?? 5));
  const [chosen, setChosen] = useState(defaults?.measure ?? "");
  const columns = result.columns ?? [];
  const measures = columns.filter(c => columnRole(result, c) === "measure");
  const column = measures.includes(chosen) ? chosen : measures[0];
  const dims = rowDimensions(result);
  if (!column || !dims.length) return null;
  const index = columns.indexOf(column);
  const ranked = (result.rows ?? []).flatMap((row, i) => {
    const value = toNumber(row[index]);
    return value === null ? [] : [{ id: i, label: rowLabel(row, dims), value, raw: row[index] }];
  }).sort((a, b) => order === "desc" ? b.value - a.value : a.value - b.value);
  return <ExplorerCard title={t("排名")} detail={columnLabel(result, column)} expanded={expanded} standalone={standalone}>
      {editing ? null : <div className="av-result-controls">
        {measures.length > 1 ? <Select label={t("指标")} value={column} onChange={setChosen}>
          {measures.map(c => <option key={c} value={c}>{columnLabel(result, c)}</option>)}</Select> : null}
        <Select label={t("排序")} value={order} onChange={setOrder}>
          <option value="desc">{t("从高到低")}</option><option value="asc">{t("从低到高")}</option>
        </Select>
        {ranked.length > 5 ? <Select label={t("显示条数")} value={limit} onChange={setLimit}>
          {[5, 10, 20].map(n => <option key={n} value={String(n)}>{n}</option>)}</Select> : null}
      </div>}
      <ol className="av-result-ranking">{ranked.slice(0, Number(limit)).map((r, i) =>
        <li key={r.id}><span aria-hidden="true">{i + 1}</span><span>
          {dims.length === 1 && columnRole(result, columns[dims[0]]) === "dimension"
            ? <MemberLabel dimension={columns[dims[0]]} value={result.rows?.[r.id][dims[0]]}>{r.label}</MemberLabel>
            : r.label}
        </span><strong>{cellText(result, column, r.raw, false, style)}</strong></li>)}</ol>
      <PreviewNote result={result} />
  </ExplorerCard>;
}

export function RowComparison({ result, expanded = false, defaults, editing = false, standalone }: {
  result: AskResult; expanded?: boolean; defaults?: CompareDefaults | null; editing?: boolean; standalone?: boolean;
}) {
  const style = useNumberStyle();
  const [baseChoice, setBase] = useState<string>();
  const [targetChoice, setTarget] = useState<string>();
  const rows = result.rows ?? [];
  const columns = result.columns ?? [];
  const dims = rowDimensions(result);
  const pair = useMemo(() => {
    if (defaults?.order !== "highest_lowest") return [0, 1];
    const measures = columns.filter(column => columnRole(result, column) === "measure");
    const measure = defaults.measure && measures.includes(defaults.measure) ? defaults.measure : measures[0];
    const index = columns.indexOf(measure);
    const ranked = rows.flatMap((row, position) => {
      const value = toNumber(row[index]);
      return value === null ? [] : [{ position, value }];
    }).sort((a, b) => b.value - a.value);
    return ranked.length > 1 ? [ranked[0].position, ranked[ranked.length - 1].position] : [0, 1];
  }, [result, defaults, rows, columns]);
  if (rows.length < 2 || !dims.length) return null;
  const base = baseChoice !== undefined && rows[Number(baseChoice)] ? baseChoice : String(pair[0]);
  const target = targetChoice !== undefined && rows[Number(targetChoice)] ? targetChoice : String(pair[1]);
  const choices = rows.map((row, i) => <option key={i} value={String(i)}>{rowLabel(row, dims)}</option>);
  return <ExplorerCard title={t("行间对比")} expanded={expanded} standalone={standalone}>
      <div className="av-result-pair">
        <div><span>{t("基准行")}</span>{editing ? <strong>{rowLabel(rows[Number(base)], dims)}</strong>
          : <Select label={t("基准行")} value={base} onChange={setBase}>{choices}</Select>}</div>
        <div><span>{t("对比行")}</span>{editing ? <strong>{rowLabel(rows[Number(target)], dims)}</strong>
          : <Select label={t("对比行")} value={target} onChange={setTarget}>{choices}</Select>}</div>
      </div>
      <div className="av-table-wrap"><table className="av-table av-compare-table">
        <thead><tr>{[t("指标"), t("基准行"), t("对比行"), t("差额")].map(label => <th scope="col" key={label}>{label}</th>)}</tr></thead>
        <tbody>{columns.map((c, i) => {
          if (columnRole(result, c) !== "measure") return null;
          const left = rows[Number(base)]?.[i], right = rows[Number(target)]?.[i];
          const a = toNumber(left), b = toNumber(right);
          const unit = result.units?.[c];
          const deltaUnit = { ...unit, kind: "delta", of_ratio: !unit?.unit && ["ratio", "share", "rate_change"].includes(unit?.kind ?? "") };
          return <tr key={c}><th scope="row">{columnLabel(result, c)}</th>
            <td>{cellText(result, c, left, false, style)}</td><td>{cellText(result, c, right, false, style)}</td>
            <td>{a === null || b === null ? "—" : formatValue(b - a, deltaUnit, style)}</td></tr>;
        })}</tbody>
      </table></div>
      <PreviewNote result={result} />
  </ExplorerCard>;
}

export function RowFilter({ result }: { result: AskResult }) {
  const [search, setSearch] = useState("");
  const dimensions = rowDimensions(result);
  const query = search.trim().toLocaleLowerCase();
  const matches = (result.rows ?? []).filter(row => dimensions.some(i => String(row[i] ?? "").toLocaleLowerCase().includes(query)));
  return <details className="av-result-card">
    <summary>{t("筛选明细")}</summary>
    <div className="av-result-card__body">
      <input type="search" aria-label={t("匹配维度值")} placeholder={t("匹配维度值")} value={search} onChange={e => setSearch(e.target.value)} />
      <span className="av-caption" role="status">{t("匹配 {{count}} 行", { count: matches.length })}</span>
      {matches.length ? <ResultTable result={{ ...result, rows: matches, truncated: true }} dimensions={dimensions.map(i => result.columns![i])} /> : null}
      <PreviewNote result={result} />
    </div>
  </details>;
}
