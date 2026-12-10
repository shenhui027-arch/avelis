// 经验重复与冲突（ADR 0024）：确定性检测出的候选对并排展示，由人裁决。
// 个人视角只改本人的经验，立即生效；业务域视角由维护人裁决，合并与各自保留生成待复核经验，另一位维护人批准后才替代原经验。
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { api, unwrap, type Schemas } from "../../api/client";
import { errorText, useAction, useDomains, type Experience } from "../../api/hooks";
import { Banner, Drawer, Pill, QueryState, Select, Status, useMessage } from "../../components/ui";
import { t } from "../../i18n";
import { useMe, useRoles } from "../../layout/Shell";
import { EXP_KIND } from "./AnalysisInteractions";

type Conflict = Schemas["ExperienceConflictOut"];
type Decision = Conflict["decisions"][number];
type Arbitration = Schemas["ExperienceArbitrationOut"];

const KEY = "experience-conflicts";
const APPLIES_WHEN_MAX = 300;

export function ExperienceConflicts() {
  const domains = useDomains();
  const me = useMe();
  const roles = useRoles();
  const maintained = (domains.data ?? []).filter((d) => roles.has("admin") || d.owner_id === me.data?.id
    || d.members.some((m) => m.user_id === me.data?.id && m.role === "maintainer"));
  // "personal" 是本人视角；其余取值是业务域 id（维护人视角）
  const [view, setView] = useState("personal");
  const domainId = view === "personal" ? undefined : view;
  const list = useQuery({
    queryKey: [KEY, view],
    queryFn: ({ signal }) => unwrap(api.GET("/api/analysis/experiences/conflicts", {
      params: { query: domainId ? { scope: "domain", domain_id: domainId } : { scope: "personal" } }, signal })),
  });
  const [acting, setActing] = useState<{ item: Conflict; decision: Decision } | null>(null);
  const [message, setMessage] = useMessage();
  const dismiss = useAction((item: Conflict) => unwrap(api.POST("/api/analysis/experiences/conflicts/resolve", {
    body: pairBody(item, "dismiss") })), [KEY, "analysis-experiences"]);

  const done = (out: Arbitration) => setMessage({ ok: true, text: out.status === "pending_review"
    ? out.decision === "keep_both"
      ? t("已生成两条待复核的经验，两条都批准后一起替代原经验")
      : t("已生成待复核的经验，另一位维护人批准后替代原经验")
    : out.decision === "dismiss" ? t("已记录：这两条不再列出") : t("已裁决") });

  return (
    <section className="av-analysis__experiences">
      {maintained.length ? (
        <div className="av-conflicts__scope">
          <span className="av-label">{t("裁决范围")}</span>
          <Select label={t("裁决范围")} value={view} onChange={(next) => { setView(next); setMessage(null); }}
            style={{ width: 240 }}>
            <option value="personal">{t("我的经验")}</option>
            {maintained.map((d) => <option key={d.id} value={d.id}>{t("业务域：{{name}}", { name: d.name })}</option>)}
          </Select>
        </div>
      ) : null}
      <Banner message={message} />
      <QueryState query={list} isEmpty={(data) => !data.items.length} compact rows={3}
        emptyText={domainId ? t("这个业务域里没有重复或冲突的经验") : t("你的经验里没有重复或冲突")}>
        {(data) => (
          <>
            {data.truncated ? <div className="av-banner av-banner--warn" role="status">{t("经验较多，只比较了最近保存的 500 条")}</div> : null}
            <div className="av-conflicts">
              {data.items.map((item) => (
                <ConflictCard key={`${item.a.id}:${item.a.version}:${item.b.id}:${item.b.version}`} item={item}
                  busy={dismiss.isPending}
                  onDecide={(decision) => {
                    setMessage(null);
                    if (decision === "dismiss") {
                      dismiss.mutate(item, { onSuccess: done, onError: (e) => setMessage({ ok: false, text: errorText(e) }) });
                    } else {
                      setActing({ item, decision });
                    }
                  }} />
              ))}
            </div>
          </>
        )}
      </QueryState>
      {acting ? <ArbitrateDrawer {...acting} onClose={() => setActing(null)} onDone={(out) => { setActing(null); done(out); }} /> : null}
    </section>
  );
}

function pairBody(item: Conflict, decision: Decision) {
  return {
    scope: item.scope, domain_id: item.scope === "domain" ? item.domain_id : null, decision,
    experience_a_id: item.a.id, version_a: item.a.version, experience_b_id: item.b.id, version_b: item.b.version,
  };
}

const DECISION_LABEL: Record<Decision, string> = {
  merge: t("合并"), keep_both: t("各自保留"), keep_a: t("保留 A"), keep_b: t("保留 B"), dismiss: t("不处理"),
};

function ConflictCard({ item, busy, onDecide }: { item: Conflict; busy: boolean; onDecide: (d: Decision) => void }) {
  const conflict = item.category === "conflict";
  return (
    <article className={`av-panel av-conflict${conflict ? " is-conflict" : ""}`}>
      <header className="av-conflict__hd">
        <Pill tone={conflict ? "warn" : "info"}>{conflict ? t("说法冲突") : t("疑似重复")}</Pill>
        <span className="av-caption">
          {t("正文相似度 {{value}}%", { value: Math.round(item.similarity * 100) })}
          {item.shared_refs?.length ? ` · ${t("共同引用 {{count}} 项", { count: item.shared_refs.length })}` : ""}
        </span>
      </header>
      <div className="av-conflict__pair">
        <Side label="A" e={item.a} />
        <Side label="B" e={item.b} />
      </div>
      <footer className="av-conflict__ft">
        <span className="av-caption">{conflict
          ? t("两条经验针对同一对象说法不同，模型无从判断该信哪条")
          : t("两条经验说的可能是同一件事")}</span>
        <span className="av-actions">
          {item.decisions.map((d) => (
            <button key={d} type="button" disabled={busy}
              className={`av-btn av-btn--sm ${d === "dismiss" ? "av-btn--ghost" : d === "merge" ? "av-btn--primary" : "av-btn--secondary"}`}
              title={d === "dismiss" ? (conflict ? t("两条并不矛盾，以后不再列出") : t("不是重复，以后不再列出")) : undefined}
              onClick={() => onDecide(d)}>{d === "dismiss" ? (conflict ? t("不矛盾") : t("不是重复")) : DECISION_LABEL[d]}</button>
          ))}
        </span>
      </footer>
    </article>
  );
}

function Side({ label, e }: { label: string; e: Experience }) {
  const domains = useDomains();
  const domainName = e.domain_id ? ((domains.data ?? []).find((d) => d.id === e.domain_id)?.name ?? e.domain_id) : null;
  return (
    <div className="av-conflict__side">
      <div className="av-conflict__meta">
        <span className="av-conflict__tag">{label}</span>
        <Pill>{EXP_KIND[e.kind] ?? e.kind}</Pill>
        {e.scope === "domain"
          ? <><span className="av-caption">{domainName}</span>
            <Status value={e.review_status} label={e.review_status === "approved" ? t("已批准") : t("待审核")} /></>
          : <span className="av-caption">{t("个人")}</span>}
      </div>
      <p className="av-conflict__content">{e.content}</p>
      {e.applies_when ? <p className="av-caption av-conflict__when">{t("适用条件：{{text}}", { text: e.applies_when })}</p> : null}
      <span className="av-caption">v{e.version} {t("· 引用 {{count}} 项", { count: e.refs.length })}</span>
    </div>
  );
}

function ArbitrateDrawer({ item, decision, onClose, onDone }: {
  item: Conflict; decision: Decision; onClose: () => void; onDone: (out: Arbitration) => void;
}) {
  const { a, b } = item;
  const domainView = item.scope === "domain";
  // 个人视角里业务域经验不能改：各自保留只为本人那条写适用条件
  const editableA = domainView || a.scope === "personal";
  const editableB = domainView || b.scope === "personal";
  const [content, setContent] = useState(a.content);
  const [kind, setKind] = useState(a.kind);
  const [when, setWhen] = useState("");
  const [whenA, setWhenA] = useState(a.applies_when ?? "");
  const [whenB, setWhenB] = useState(b.applies_when ?? "");
  const [note, setNote] = useState("");
  const [error, setError] = useState<string | null>(null);

  const submit = useAction(() => unwrap(api.POST("/api/analysis/experiences/conflicts/resolve", {
    body: {
      ...pairBody(item, decision),
      note: note.trim() || null,
      ...(decision === "merge" ? { content: content.trim(), kind, applies_when: when.trim() || null } : {}),
      ...(decision === "keep_both" ? {
        applies_when_a: editableA ? whenA.trim() || null : null,
        applies_when_b: editableB ? whenB.trim() || null : null,
      } : {}),
    } as never,
  })), [KEY, "analysis-experiences"]);

  const sameWhen = editableA && editableB && !!whenA.trim() && whenA.trim() === whenB.trim();
  const valid = decision === "merge" ? !!content.trim()
    : decision === "keep_both" ? (!editableA || !!whenA.trim()) && (!editableB || !!whenB.trim()) && !sameWhen
      : true;
  const revoked = decision === "keep_a" ? b : decision === "keep_b" ? a : null;
  const title = decision === "merge" ? t("合并两条经验") : decision === "keep_both" ? t("各自保留并写明适用条件")
    : t("保留一条，撤销另一条");

  return (
    <Drawer title={title} width={560} onClose={() => { if (!submit.isPending) onClose(); }} footer={<div className="av-actions">
      <button type="button" className="av-btn av-btn--ghost av-btn--sm" disabled={submit.isPending} onClick={onClose}>{t("取消")}</button>
      <button type="button" className={`av-btn av-btn--sm ${revoked ? "av-btn--danger" : "av-btn--primary"}`}
        disabled={!valid || submit.isPending}
        onClick={() => { setError(null); submit.mutate(undefined, { onSuccess: onDone, onError: (e) => setError(errorText(e)) }); }}>
        {submit.isPending ? t("提交中…") : revoked ? t("撤销 {{label}}", { label: revoked === a ? "A" : "B" }) : t("确认裁决")}
      </button>
    </div>}>
      {error ? <div className="av-banner av-banner--danger" role="alert">{error}</div> : null}
      {domainView && (decision === "merge" || decision === "keep_both") ? (
        <div className="av-banner av-banner--info" role="status">
          {decision === "keep_both"
            ? t("会生成两条待复核的新经验：两条都批准后一起替代原经验，任一条被驳回则两条一并撤回；在此之前原经验照常生效。")
            : t("业务域经验的裁决会生成待复核的新经验；另一位维护人批准前，原经验照常生效。")}
        </div>
      ) : null}
      {decision === "merge" ? (
        <>
          <div className="av-field">
            <span className="av-label">{t("合并后的内容")}</span>
            <div className="av-actions">
              <button type="button" className="av-btn av-btn--ghost av-btn--sm" onClick={() => { setContent(a.content); setKind(a.kind); }}>{t("以 A 为底稿")}</button>
              <button type="button" className="av-btn av-btn--ghost av-btn--sm" onClick={() => { setContent(b.content); setKind(b.kind); }}>{t("以 B 为底稿")}</button>
            </div>
            <textarea className="av-textarea" rows={6} maxLength={4000} value={content} aria-label={t("合并后的内容")}
              onChange={(e) => setContent(e.target.value)} />
          </div>
          {a.kind !== b.kind ? (
            <label className="av-field"><span className="av-label">{t("类型")}</span>
              <Select label={t("经验类型")} value={kind} onChange={(v) => setKind(v as Experience["kind"])}>
                {[a.kind, b.kind].map((k) => <option key={k} value={k}>{EXP_KIND[k] ?? k}</option>)}
              </Select></label>
          ) : null}
          <WhenField label={t("适用条件（可选）")} value={when} onChange={setWhen} />
          <span className="av-caption">{t("引用取两条经验的并集；两条原经验被合并结果替代，留底可查。")}</span>
        </>
      ) : null}
      {decision === "keep_both" ? (
        <>
          <span className="av-caption">{t("写明各自在什么情况下适用，模型会按条件取用，不再在两种说法间猜。")}</span>
          <SideSummary label="A" e={a} />
          {editableA ? <WhenField label={t("A 的适用条件")} value={whenA} onChange={setWhenA} required /> : <span className="av-caption">{t("业务域经验保持不变")}</span>}
          <SideSummary label="B" e={b} />
          {editableB ? <WhenField label={t("B 的适用条件")} value={whenB} onChange={setWhenB} required /> : <span className="av-caption">{t("业务域经验保持不变")}</span>}
          {sameWhen ? <span className="av-caption av-conflict__warn" role="alert">{t("两条的适用条件不能相同")}</span> : null}
        </>
      ) : null}
      {revoked ? (
        <>
          <span className="av-caption">{t("将撤销这条经验，撤销后不再被召回：")}</span>
          <SideSummary label={revoked === a ? "A" : "B"} e={revoked} />
        </>
      ) : null}
      <label className="av-field"><span className="av-label">{t("裁决说明（可选）")}</span>
        <textarea className="av-textarea" rows={2} maxLength={1000} value={note} onChange={(e) => setNote(e.target.value)} /></label>
    </Drawer>
  );
}

function SideSummary({ label, e }: { label: string; e: Experience }) {
  return (
    <div className="av-conflict__summary">
      <span className="av-conflict__tag">{label}</span>
      <span>{e.content}</span>
    </div>
  );
}

function WhenField({ label, value, onChange, required }: { label: string; value: string; onChange: (v: string) => void; required?: boolean }) {
  return (
    <label className="av-field"><span className="av-label">{label}{required ? " *" : ""}</span>
      <input className="av-input" value={value} maxLength={APPLIES_WHEN_MAX} placeholder={t("例如：按自然月统计时")}
        onChange={(e) => onChange(e.target.value)} />
    </label>
  );
}
