// 字段来源：来源字段 → 本表字段 → 一句人话说明（表达式收起）。说明可由模型起草，负责人确认或改写（ADR 0022）。
import { Fragment, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router";

import { api, unwrap } from "../../../api/client";
import { errorText, useAction, type AssetDossier } from "../../../api/hooks";
import { Banner, Icon, Pill, RELATION_LABEL, Tile, useMessage } from "../../../components/ui";
import { t } from "../../../i18n";
import { batchConfirmFieldNotes } from "../governanceApi";
import { needsConfirm, noteCounts, noteState, sourceLabel, visible } from "./dossier";
import { isConflict, NoteEditor, noteRevision, useSaveNote, type NoteSeen } from "./notes";

type Field = NonNullable<AssetDossier["fields"]>[number];

const FIELD_LIMIT = 12;

const SKIPPED: Record<string, string> = {
  no_model: t("暂无可用的模型，请管理员在模型配置里登记"),
  policy: t("已关闭向模型发送代码片段，不能生成说明"),
  nothing: t("没有需要补写的字段"),
};

export function FieldLineage({ assetId, d }: { assetId: string; d: AssetDossier }) {
  const fields = d.fields ?? [];
  const qc = useQueryClient();
  const [expanded, setExpanded] = useState(false);
  const [editing, setEditing] = useState<string | null>(null);
  const [filter, setFilter] = useState<"all" | "pending" | "none" | "confirmed">("all");
  const [batchBusy, setBatchBusy] = useState(false);
  const [message, setMessage] = useMessage();
  const save = useSaveNote(assetId);
  const generate = useAction(() => unwrap(api.POST("/api/assets/{asset_id}/lineage-notes/generate", {
    params: { path: { asset_id: assetId } }, body: { summary: true } })), ["dossier"]);
  if (!fields.length) return null;
  const counts = noteCounts(fields);
  const filteredFields = filter === "all"
    ? fields
    : fields.filter((f) => {
        const st = noteState(f.note ?? null);
        if (filter === "pending") return st === "draft" || st === "stale";
        return st === filter;
      });
  const { shown, hidden } = visible(filteredFields, FIELD_LIMIT, expanded);
  const canEdit = !!d.can_edit_notes;
  const draftCount = fields.filter((f) => noteState(f.note ?? null) === "draft").length;

  const confirmAllDrafts = async () => {
    setBatchBusy(true);
    setMessage(null);
    try {
      const res = await batchConfirmFieldNotes(assetId, { confirm_all_drafts: true });
      setMessage({
        ok: res.failed === 0,
        text: t("已确认 {{ok}} 条草稿（失败 {{fail}}）", { ok: res.succeeded, fail: res.failed }),
      });
      void qc.invalidateQueries({ queryKey: ["dossier", assetId] });
    } catch (e) {
      setMessage({ ok: false, text: errorText(e) });
    } finally {
      setBatchBusy(false);
    }
  };

  // 确认的是页面上这一版：带上字段当前显示的来历版本与说明修订，来源在此期间变了后端会拒绝
  const saveNote = (column: string, text: string, confirm: boolean) => save.mutate({ column, text, seen: seenOf(fields, column) }, {
    onSuccess: () => {
      setEditing(null);
      setMessage({ ok: true, text: confirm ? t("已确认 {{name}} 的说明", { name: column }) : t("已保存 {{name}} 的说明", { name: column }) });
    },
    onError: (e) => { if (isConflict(e)) setEditing(null); setMessage({ ok: false, text: errorText(e) }); },
  });
  const runGenerate = () => generate.mutate(undefined, {
    onSuccess: (r) => {
      if (r.skipped) setMessage({ ok: r.skipped === "nothing", text: SKIPPED[r.skipped] ?? r.skipped });
      else if (r.notes?.length) setMessage({ ok: true, text: t("已生成 {{count}} 条草稿，确认后生效", { count: r.notes.length }) });
      else setMessage({ ok: true, text: SKIPPED.nothing });
    },
    onError: (e) => setMessage({ ok: false, text: errorText(e) }),
  });

  return (
    <section className="av-panel av-modbar tone-lineage av-dossier-card av-dossier-lineage" aria-label={t("字段来源")}>
      <div className="av-dossier-card__hd">
        <h2><Tile icon="lineage" tone="lineage" size="sm" />{t("字段来源")}</h2>
        <span className="av-dossier-card__aside">
          {counts.confirmed ? <Pill tone="ok">{t("{{count}} 已确认", { count: counts.confirmed })}</Pill> : null}
          {counts.pending ? <Pill tone="warn">{t("{{count}} 待确认", { count: counts.pending })}</Pill> : null}
          {canEdit && draftCount > 0 ? (
            <button type="button" className="av-btn av-btn--primary av-btn--sm" disabled={batchBusy} onClick={() => void confirmAllDrafts()}>
              {batchBusy ? t("确认中…") : t("批量确认 {{count}} 条草稿", { count: draftCount })}
            </button>
          ) : null}
          {canEdit && d.model_available ? (
            <button type="button" className="av-btn av-btn--secondary av-btn--sm" disabled={generate.isPending} onClick={runGenerate}>
              <Icon name="edit" small />{generate.isPending ? t("正在补写…") : t("AI 补写说明")}</button>
          ) : null}
        </span>
      </div>
      <div className="flex flex-wrap items-center gap-1.5 px-4 pb-2">
        {(["all", "pending", "none", "confirmed"] as const).map((key) => (
          <button
            key={key}
            type="button"
            className={`av-btn av-btn--sm ${filter === key ? "av-btn--secondary" : "av-btn--ghost"}`}
            aria-pressed={filter === key}
            onClick={() => setFilter(key)}
          >
            {key === "all" ? t("全部") : key === "pending" ? t("待确认") : key === "none" ? t("暂无说明") : t("已确认")}
          </button>
        ))}
      </div>
      <Banner message={message} />
      <table className="av-table av-dossier-lineage__table">
        <thead><tr>
          <th className="av-dossier-lineage__src">{t("来源字段")}</th>
          <th className="av-dossier-lineage__arrow"><span className="av-dossier-sr">→</span></th>
          <th className="av-dossier-lineage__col">{t("本表字段")}</th>
          <th>{t("加工说明")}</th>
        </tr></thead>
        <tbody>
          {shown.map((f) => (
            <FieldRow key={f.column} f={f} canEdit={canEdit} editing={editing === f.column} busy={save.isPending}
              onEdit={() => setEditing(f.column)} onCancel={() => setEditing(null)} onSave={saveNote} />
          ))}
        </tbody>
      </table>
      {hidden ? (
        <div className="av-dossier-lineage__more">
          <button type="button" className="av-btn av-btn--ghost av-btn--sm" onClick={() => setExpanded(true)}>
            {t("显示全部 {{count}} 个字段", { count: fields.length })}</button>
        </div>
      ) : null}
    </section>
  );
}

// 限定名在点号后插入零宽折行点，窄列优先按表名与字段名层级断行
const breakAtDot = (name: string) => name.split(".").map((part, i, arr) => (
  <Fragment key={i}>{part}{i < arr.length - 1 ? <>.<wbr /></> : null}</Fragment>
));

function FieldRow({ f, canEdit, editing, busy, onEdit, onCancel, onSave }: {
  f: Field; canEdit: boolean; editing: boolean; busy: boolean;
  onEdit: () => void; onCancel: () => void; onSave: (column: string, text: string, confirm: boolean) => void;
}) {
  const note = f.note ?? null;
  const state = noteState(note);
  const sources = f.sources ?? [];
  return (
    <tr>
      <td className="av-dossier-lineage__src">
        {sources.length ? (
          <span className="av-dossier-src">{sources.map((s, i) => (
            <span key={`${s.ref}.${s.column ?? ""}-${i}`} className="av-dossier-src__item">
              <i aria-hidden />
              {s.asset_id ? <Link className="av-mono" to={`/catalog/assets/${s.asset_id}`} title={s.ref}>{breakAtDot(sourceLabel(s))}</Link>
                : <span className="av-mono" title={s.ref}>{breakAtDot(sourceLabel(s))}</span>}
            </span>
          ))}</span>
        ) : <span className="av-muted">—</span>}
      </td>
      <td className="av-dossier-lineage__arrow" aria-hidden><Icon name="arrow" small /></td>
      <td className="av-dossier-lineage__col">
        <span className="av-dossier-row__main"><span className="av-mono">{f.column}</span>{f.comment ? <span>{f.comment}</span> : null}</span>
      </td>
      <td className="av-dossier-lineage__how">
        {editing ? (
          <NoteEditor label={t("{{name}} 的加工说明", { name: f.column })} initial={note?.text ?? ""} busy={busy}
            onCancel={onCancel} onSave={(text) => onSave(f.column, text, false)} />
        ) : <>
          {note ? <p className={state === "stale" ? "is-stale" : undefined}>{note.text}</p> : null}
          <div className="av-dossier-lineage__meta">
            {f.relation ? <span className="av-tag">{RELATION_LABEL[f.relation] ?? f.relation}</span> : null}
            {state === "confirmed" ? <Pill tone="ok">{note?.confirmed_by ? t("{{name}} 已确认", { name: note.confirmed_by.display_name }) : t("已确认")}</Pill> : null}
            {state === "draft" ? <Pill tone="warn">{t("AI 草稿 · 待确认")}</Pill> : null}
            {state === "stale" ? <Pill tone="warn">{t("来源已变更 · 需重新确认")}</Pill> : null}
            {state === "none" ? <span className="av-muted">{t("暂无说明")}</span> : null}
            {canEdit && needsConfirm(note) ? <>
              <button type="button" className="av-btn av-btn--primary av-btn--sm" disabled={busy} onClick={() => onSave(f.column, note!.text, true)}
                aria-label={t("确认 {{name}} 的说明", { name: f.column })}>{t("确认")}</button>
              <button type="button" className="av-btn av-btn--secondary av-btn--sm" onClick={onEdit}
                aria-label={t("编辑 {{name}} 的说明", { name: f.column })}>{t("编辑")}</button>
            </> : null}
            {canEdit && state === "confirmed" ? (
              <button type="button" className="av-btn av-btn--ghost av-btn--sm" onClick={onEdit}
                aria-label={t("编辑 {{name}} 的说明", { name: f.column })}>{t("编辑")}</button>
            ) : null}
            {canEdit && state === "none" ? (
              <button type="button" className="av-btn av-btn--secondary av-btn--sm" onClick={onEdit}
                aria-label={t("为 {{name}} 添加说明", { name: f.column })}>{t("添加说明")}</button>
            ) : null}
          </div>
          {f.expression ? (
            <details className="av-disclosure av-dossier-lineage__expr">
              <summary>{t("表达式")}</summary>
              <code className="av-dossier-expr">{f.expression}</code>
            </details>
          ) : null}
        </>}
      </td>
    </tr>
  );
}

/** 这一行此刻显示的版本（来历与说明修订），随确认请求带回。 */
function seenOf(fields: NonNullable<AssetDossier["fields"]>, column: string): NoteSeen {
  const f = fields.find((item) => item.column === column);
  return { basisHash: f?.basis_hash ?? null, updatedAt: noteRevision(f?.note) };
}
