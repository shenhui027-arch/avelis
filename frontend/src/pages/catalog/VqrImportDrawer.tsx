// 标准查询批量导入（v1.3 冷启动）：上传“问题 + SQL + 来源”的 CSV，先预览逐行结果，再导入为草稿。
// 导入只建草稿，复核沿用标准查询的审核流程；重复导入不会重复建草稿（后端按同域规范化 SQL 判重）。
import { useState } from "react";

import { api, unwrap } from "../../api/client";
import type { components } from "../../api/schema";
import { errorText, useAction, useDomains } from "../../api/hooks";
import { Banner, Drawer, Pill, Select, type Tone, useMessage } from "../../components/ui";
import { t } from "../../i18n";
import { DIALECTS } from "./VqrDrawer";

type ImportResult = components["schemas"]["VerifiedQueryImportOut"];
type ImportRow = ImportResult["rows"][number];

const MAX_BYTES = 2_000_000;
// 模板只用中性占位，不写具体行业词（ADR 0010）；表头是导入协议不翻译，占位跟随界面语言
const TEMPLATE = "question,sql,source,title,dialect,tags\n"
  + `"<${t("业务问题")}>","SELECT <${t("维度列")}>, SUM(<${t("度量列")}>) AS <${t("别名")}> FROM <${t("库")}>.<${t("表")}> GROUP BY <${t("维度列")}>",`
  + `"<${t("报表名称或链接")}>","<${t("短标题")}>",,"<${t("标签1")}>;<${t("标签2")}>"\n`;

const ROW_STATUS: Record<ImportRow["status"], [Tone, string]> = {
  would_create: ["info", t("将新建")],
  created: ["ok", t("已新建")],
  duplicate: ["warn", t("重复")],
  invalid: ["danger", t("不导入")],
};

function downloadTemplate() {
  const blob = new Blob(["﻿" + TEMPLATE], { type: "text/csv;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = "verified-queries-template.csv";
  a.click();
  URL.revokeObjectURL(url);
}

export function VqrImportDrawer({ onClose, onImported }: {
  onClose: () => void;
  onImported?: (created: number) => void;
}) {
  const domains = useDomains();
  const domainList = domains.data ?? [];
  const [domainId, setDomainId] = useState(domainList.length === 1 ? domainList[0].id : "");
  const [dialect, setDialect] = useState("postgres");
  const [fileName, setFileName] = useState("");
  const [csvText, setCsvText] = useState("");
  const [preview, setPreview] = useState<ImportResult | null>(null);
  const [message, setMessage] = useMessage();

  const resolvedDomainId = domainId || (domainList.length === 1 ? domainList[0].id : "");

  const run = useAction((dryRun: boolean) => unwrap(api.POST("/api/verified-queries/import", {
    body: { domain_id: resolvedDomainId, csv_text: csvText, dialect, dry_run: dryRun },
  })), ["verified-queries"]);

  // 输入变化后旧预览作废：导入必须基于当前文件、业务域与方言的预览
  const resetPreview = () => { setPreview(null); setMessage(null); };

  const pickFile = async (file: File | undefined) => {
    resetPreview();
    if (!file) { setFileName(""); setCsvText(""); return; }
    if (file.size > MAX_BYTES) {
      setFileName(""); setCsvText("");
      setMessage({ ok: false, text: t("文件超过 2 MB，请拆成几份分别导入") });
      return;
    }
    setFileName(file.name);
    setCsvText(await file.text());
  };

  const busy = run.isPending;
  const canPreview = !busy && !!resolvedDomainId && !!csvText.trim();
  const toCreate = preview?.summary.would_create ?? 0;

  const doPreview = () => {
    if (!canPreview) return;
    setMessage(null);
    run.mutate(true, {
      onSuccess: (result) => setPreview(result),
      onError: (err) => { setPreview(null); setMessage({ ok: false, text: errorText(err) }); },
    });
  };

  const doImport = () => {
    if (!preview || !toCreate || busy) return;
    setMessage(null);
    run.mutate(false, {
      onSuccess: (result) => { onImported?.(result.summary.created); onClose(); },
      onError: (err) => setMessage({ ok: false, text: errorText(err) }),
    });
  };

  return (
    <Drawer
      title={t("批量导入标准查询")}
      width={760}
      onClose={() => { if (!busy) onClose(); }}
      footer={(
        <div className="av-actions">
          <button type="button" className="av-btn av-btn--ghost" disabled={busy} onClick={onClose}>{t("取消")}</button>
          <button type="button" className="av-btn av-btn--secondary" disabled={!canPreview} onClick={doPreview}>
            {busy && !preview ? t("检查中…") : t("检查文件")}
          </button>
          <button type="button" className="av-btn av-btn--primary" disabled={!toCreate || busy} onClick={doImport}>
            {busy && preview ? t("导入中…") : t("导入 {{count}} 条为草稿", { count: toCreate })}
          </button>
        </div>
      )}
    >
      <div className="av-vqr-form av-vqr-import" aria-busy={busy}>
        <div className="av-vqr-import__intro">
          <p className="av-caption">
            {t("CSV 需要 question（问题）、sql、source（来源）三列，可选 title、dialect、tags（分号分隔）；每次最多 500 行。导入后都是草稿，需经他人复核才会被问数与分析引用。")}
          </p>
          <button type="button" className="av-btn av-btn--ghost av-btn--sm" onClick={downloadTemplate}>{t("下载模板")}</button>
        </div>
        <Banner message={message} />
        <div className="av-metric-form__row">
          <label className="av-field">
            <span className="av-label">{t("业务域")} *</span>
            <Select label={t("业务域")} value={resolvedDomainId} disabled={busy} onChange={(v) => { setDomainId(v); resetPreview(); }}>
              <option value="">{t("选择业务域")}</option>
              {domainList.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
            </Select>
          </label>
          <label className="av-field">
            <span className="av-label">{t("默认 SQL 方言")}</span>
            <Select label={t("默认 SQL 方言")} value={dialect} disabled={busy} onChange={(v) => { setDialect(v); resetPreview(); }}>
              {DIALECTS.map((d) => <option key={d.value} value={d.value}>{d.label}</option>)}
            </Select>
          </label>
        </div>
        <label className="av-field">
          <span className="av-label">{t("CSV 文件")} *</span>
          <input
            className="av-input"
            type="file"
            accept=".csv,text/csv"
            disabled={busy}
            onChange={(e) => { void pickFile(e.target.files?.[0]); }}
          />
          {fileName ? <span className="av-caption">{t("已选择 {{name}}", { name: fileName })}</span> : null}
        </label>

        {preview ? (
          <section className="av-vqr-import__result" aria-label={t("检查结果")}>
            <div className="av-actions av-vqr-import__summary">
              <Pill tone="info">{t("将新建 {{count}}", { count: preview.summary.would_create })}</Pill>
              <Pill tone="warn">{t("重复 {{count}}", { count: preview.summary.duplicate })}</Pill>
              <Pill tone="danger">{t("不导入 {{count}}", { count: preview.summary.invalid })}</Pill>
              <span className="av-caption">{t("共 {{count}} 行", { count: preview.summary.total })}</span>
            </div>
            <div className="av-table-wrap">
              <table className="av-table">
                <thead>
                  <tr>
                    <th scope="col">{t("行")}</th>
                    <th scope="col">{t("状态")}</th>
                    <th scope="col">{t("标题与问题")}</th>
                    <th scope="col">{t("说明")}</th>
                  </tr>
                </thead>
                <tbody>
                  {preview.rows.map((row) => {
                    const [tone, label] = ROW_STATUS[row.status];
                    const note = row.status === "duplicate"
                      ? (row.duplicate_of?.startsWith("row ")
                        ? t("与第 {{n}} 行相同", { n: row.duplicate_of.slice(4) })
                        : t("与已有标准查询相同"))
                      : row.reason ?? "";
                    return (
                      <tr key={row.index}>
                        <td className="av-mono">{row.index}</td>
                        <td><Pill tone={tone}>{label}</Pill></td>
                        <td>
                          <div>{row.title || "—"}</div>
                          {row.question && row.question !== row.title ? <div className="av-caption">{row.question}</div> : null}
                        </td>
                        <td className="av-caption">{note}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </section>
        ) : null}
      </div>
    </Drawer>
  );
}
