import { useState } from "react";

import { useNumberStyle } from "../../api/hooks";
import { Select } from "../../components/ui";
import { t } from "../../i18n";
import { formatValue, toNumber } from "../../numbers";
import { ResultTable } from "./AskPage";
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

export function Ranking({ result, expanded = false }: { result: AskResult; expanded?: boolean }) {
  const style = useNumberStyle();
  const [order, setOrder] = useState("desc");
  const [limit, setLimit] = useState("5");
  const [chosen, setChosen] = useState("");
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
  return <details className="av-result-card" open={expanded}>
    <summary>{t("排名")} <span>{columnLabel(result, column)}</span></summary>
    <div className="av-result-card__body">
      <div className="av-result-controls">
        {measures.length > 1 ? <Select label={t("指标")} value={column} onChange={setChosen}>
          {measures.map(c => <option key={c} value={c}>{columnLabel(result, c)}</option>)}</Select> : null}
        <Select label={t("排序")} value={order} onChange={setOrder}>
          <option value="desc">{t("从高到低")}</option><option value="asc">{t("从低到高")}</option>
        </Select>
        {ranked.length > 5 ? <Select label={t("显示条数")} value={limit} onChange={setLimit}>
          {[5, 10, 20].map(n => <option key={n} value={String(n)}>{n}</option>)}</Select> : null}
      </div>
      <ol className="av-result-ranking">{ranked.slice(0, Number(limit)).map((r, i) =>
        <li key={r.id}><span aria-hidden="true">{i + 1}</span><span>{r.label}</span><strong>{cellText(result, column, r.raw, false, style)}</strong></li>)}</ol>
      <PreviewNote result={result} />
    </div>
  </details>;
}

export function RowComparison({ result, expanded = false }: { result: AskResult; expanded?: boolean }) {
  const style = useNumberStyle();
  const [base, setBase] = useState("0");
  const [target, setTarget] = useState("1");
  const rows = result.rows ?? [];
  const columns = result.columns ?? [];
  const dims = rowDimensions(result);
  if (rows.length < 2 || !dims.length) return null;
  const choices = rows.map((row, i) => <option key={i} value={String(i)}>{rowLabel(row, dims)}</option>);
  return <details className="av-result-card" open={expanded}>
    <summary>{t("行间对比")}</summary>
    <div className="av-result-card__body">
      <div className="av-result-pair">
        <div><span>{t("基准行")}</span><Select label={t("基准行")} value={base} onChange={setBase}>{choices}</Select></div>
        <div><span>{t("对比行")}</span><Select label={t("对比行")} value={target} onChange={setTarget}>{choices}</Select></div>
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
    </div>
  </details>;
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
