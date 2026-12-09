// 分析的人机协作（ADR 0013）：预检后确认依据、对报告质疑或补充、把确认过的内容保存为个人经验。
// 只有用户明确保存的内容才进入经验库；本次确认只对本次分析生效。
import { useState } from "react";
import { Link, useNavigate } from "react-router";

import { api, unwrap, type Schemas } from "../../api/client";
import { errorText, useAction, useDomains, useExperiences as useExperiencesQuery, useTimeZone, type Experience } from "../../api/hooks";
import { Banner, Drawer, Icon, Pill, QueryState, Seg, Select, shortName, Status, Tile, useMessage } from "../../components/ui";
import { submitOnEnter } from "../../components/shortcuts";
import { formatTime } from "../../format";
import { useMe, useRoles } from "../../layout/Shell";
import { SkillPickerTrigger, SkillTags, useSkillPicker } from "./ComposeOptions";
import { ContextMeter, ModelPicker, useModelChoice, type ModelChoice } from "./ModelPicker";
import { t } from "../../i18n";

type Ref = { object_type: string; object_id: string; version?: number | null };
/** 后端按查看者权限解析的依据（v1.3）：无权或已不存在的对象 visible=false，不给名称 */
/** 参考表的命中理由：元数据图里的一条边（类型、列配对、是否只是线索）；旧数据可能是字符串 */
type ViaReason = string | { type?: string; columns?: { from?: string; to?: string }[]; clue?: boolean };
type Evidence = Ref & {
  visible: boolean; label: string | null; datasource: string | null; found_by: string; via: ViaReason[];
  vqr_id?: string | null; experience_id?: string | null; experience_version?: number | null;
  /** 口径或口径版本所属的口径，用于链接到口径页 */
  metric_id?: string | null;
};
export type ProposalItem = { id: string; kind: string; content: string; source: string; refs?: Ref[];
  experience_id?: string | null; experience_version?: number | null; evidence?: Evidence[] };
type SourceItem = ProposalItem & { status?: string; inherited?: boolean };
type Candidate = { kind: string; content: string; refs: Ref[];
  source: { run_id: string; checkpoint: string; user_text?: string } };
type Decision = "" | "confirmed" | "rejected";
export type ExperienceScopeFilter = "personal" | "domain" | "pending";

const ITEM_KIND: Record<string, string> = { asset: t("表"), join: t("关联"), hypothesis: t("假设"), feedback: t("补充") };
const SOURCE: Record<string, [string, "ok" | "info" | "warn" | ""]> = {
  upstream: [t("元数据"), "ok"], experience: [t("经验"), "info"], inferred: [t("推断"), "warn"], user: [t("你的补充"), ""],
};
const ITEM_STATUS: Record<string, string> = { confirmed: t("已确认"), rejected: t("已否决"), unconfirmed: t("未确认"), grounded: t("有依据") };
export const EXP_KIND: Record<string, string> = { join: t("关联"), driver: t("驱动因素"), alias: t("别名"), rule: t("规则"), preference: t("偏好"),
  negative: t("否定") };
const STATUS_LABEL: Record<Experience["status"], string> = {
  active: "", held: t("等待同组经验全部批准后生效"), revoked: t("已撤销"), superseded: t("已替代"),
};

function SourcePill({ source }: { source: string }) {
  const [label, tone] = SOURCE[source] ?? [source, ""];
  return <Pill tone={tone}>{label}</Pill>;
}

/** 表项显示短名（悬停看全名），其余项原样显示。 */
function ItemContent({ item }: { item: ProposalItem }) {
  return item.kind === "asset"
    ? <span className="av-proposal__content av-mono" title={item.content}>{shortName(item.content)}</span>
    : <span className="av-proposal__content" title={refsTitle(item.refs)}>{item.content}</span>;
}

function refsTitle(refs?: Ref[]) {
  return (refs ?? []).map((r) => `${r.object_type === "asset" ? t("资产") : t("口径")} ${r.object_id}${r.version ? ` v${r.version}` : ""}`)
    .join("\n");
}

const FOUND_BY: Record<string, string> = {
  source_closure: t("口径的来源表"), reference_table: t("元数据图中的相关表"), vqr: t("标准查询引用"),
  experience: t("已保存的经验"), model_inferred: t("模型推断"), published_metric: t("已发布口径"),
};

const VIA_TYPE: Record<string, string> = {
  lineage: t("血缘上下游"), metric_column: t("口径用到的列"), join_key: t("已批准的关联键"),
  shared_key: t("同名列"), shared_value: t("取值重叠"),
};

/** 一条命中理由的文字：类型 + 列配对；同名列、取值重叠只是线索，明确标出“未确认” */
function viaText(v: ViaReason): string {
  if (typeof v === "string") return v;
  const pairs = (v.columns ?? []).map((c) => (c.from && c.to && c.from !== c.to ? `${c.from} → ${c.to}` : c.from ?? c.to ?? ""))
    .filter(Boolean).join(t("、"));
  const head = VIA_TYPE[v.type ?? ""] ?? v.type ?? "";
  const body = pairs ? `${head}（${pairs}）` : head;
  return v.clue ? t("{{reason}}，只是线索、未确认", { reason: body }) : body;
}

function evidenceLink(e: Evidence): string | null {
  if (!e.visible) return null;
  if (e.object_type === "asset") return `/catalog/assets/${e.object_id}`;
  if (isMetric(e)) {
    const metricId = e.metric_id ?? (e.object_type === "metric" ? e.object_id : null);
    return metricId ? `/catalog/metrics/${metricId}` : null;
  }
  return null;
}

/** 已发布口径的引用是口径版本（metric_version），与口径同样按口径展示 */
function isMetric(e: Ref): boolean {
  return e.object_type === "metric" || e.object_type === "metric_version";
}

/** 一个提议项的依据：引用了哪些对象、在哪个数据源、是怎么找到的；无权查看的只说明有一项无权查看。 */
function EvidenceDrawer({ item, onClose }: { item: ProposalItem; onClose: () => void }) {
  const list = item.evidence ?? [];
  return (
    <Drawer title={t("第 {{id}} 项的依据", { id: item.id })} width={520} onClose={onClose}>
      <div className="av-evidence">
        <p className="av-evidence__item">{item.content}</p>
        <ul className="av-evidence__list">
          {list.map((e, i) => {
            const link = evidenceLink(e);
            const name = e.visible ? e.label ?? e.object_id : t("无权查看的对象");
            return (
              <li key={`${e.object_type}:${e.object_id}:${i}`} className="av-evidence__row">
                <div className="av-evidence__name">
                  <Pill tone="">{isMetric(e) ? t("口径") : t("表")}</Pill>
                  {link ? <Link to={link} className="av-mono">{name}</Link> : <span className="av-mono">{name}</span>}
                  {e.version ? <span className="av-caption">{t("版本 {{n}}", { n: e.version })}</span> : null}
                </div>
                {e.datasource ? <span className="av-caption">{t("数据源：{{name}}", { name: e.datasource })}</span> : null}
                <span className="av-caption">{t("找到方式：{{how}}", { how: FOUND_BY[e.found_by] ?? e.found_by })}</span>
                {e.via.length ? <span className="av-caption">{t("命中原因：{{why}}", { why: e.via.map(viaText).join(t("；")) })}</span> : null}
                {e.visible && e.vqr_id ? <Link className="av-caption" to={`/catalog/queries?id=${e.vqr_id}`}>{t("查看标准查询")}</Link> : null}
                {e.visible && e.experience_id ? <Link className="av-caption" to="/analysis/experiences">{t("查看经验")}</Link> : null}
              </li>
            );
          })}
        </ul>
      </div>
    </Drawer>
  );
}

/** 预检之后的等待卡片：逐项确认或否决模型提出的表、关联与假设，可附补充，然后继续分析。 */
export function ConfirmPanel({ runId, items }: { runId: string; items: ProposalItem[] }) {
  // 有元数据或经验依据的项默认确认；模型推断必须由用户逐项决定
  const [decisions, setDecisions] = useState<Record<string, Decision>>(() =>
    Object.fromEntries(items.map((i) => [i.id, i.source === "inferred" ? "" : "confirmed"])));
  const [supplement, setSupplement] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [showing, setShowing] = useState<ProposalItem | null>(null);
  const resume = useAction(() => unwrap(api.POST("/api/analysis/runs/{run_id}/resume", {
    params: { path: { run_id: runId } },
    body: { decisions: items.map((i) => ({ item_id: i.id, decision: decisions[i.id] })), supplement } as never })),
  ["analysis-run", "analysis-runs"]);
  const pending = items.filter((i) => !decisions[i.id]).length;
  return (
    <section className="av-analysis__confirm av-approve" aria-label={t("确认分析依据")}>
      <header className="av-analysis__confirm-hd av-approve__hd">
        <Tile icon="shield" tone="accent" />
        <h3>{t("确认分析依据")} {pending ? <Pill tone="warn">{t("{{count}} 项待定", { count: pending })}</Pill> : null}</h3>
        <button type="button" className="av-btn av-btn--ghost av-btn--sm"
          onClick={() => setDecisions(Object.fromEntries(items.map((i) => [i.id, "confirmed"])))}>{t("全部确认")}</button>
      </header>
      {error ? <div className="av-banner av-banner--danger" role="alert">{error}</div> : null}
      {!items.length ? <p className="av-caption">{t("没有需要确认的依据，可以直接继续，或补充你知道的规则。")}</p> : null}
      <ol className="av-panel av-panel--flat av-proposals" hidden={!items.length}>
        {items.map((i) => (
          <li key={i.id} className={`av-proposal${decisions[i.id] === "rejected" ? " is-rejected" : ""}`}>
            <Pill tone="">{ITEM_KIND[i.kind] ?? i.kind}</Pill>
            <ItemContent item={i} />
            <SourcePill source={i.source} />
            {i.evidence?.length ? (
              <button type="button" className="av-btn av-btn--ghost av-btn--sm" onClick={() => setShowing(i)}
                aria-label={t("查看第 {{id}} 项的依据", { id: i.id })}>{t("依据")}</button>
            ) : null}
            <Seg<Decision> label={t("第 {{id}} 项", { id: i.id })} value={decisions[i.id] ?? ""}
              options={[{ value: "confirmed", label: t("确认") }, { value: "rejected", label: t("否决") }]}
              onChange={(v) => setDecisions({ ...decisions, [i.id]: v })} />
          </li>
        ))}
      </ol>
      <form className="av-analysis__confirm-ft" onSubmit={(e) => {
        e.preventDefault();
        setError(null);
        resume.mutate(undefined, { onError: (err) => setError(errorText(err)) });
      }}>
        <label htmlFor={`sup-${runId}`} className="av-sr">{t("补充")}</label>
        <textarea id={`sup-${runId}`} className="av-textarea" rows={2} maxLength={4000} value={supplement}
          placeholder={t("补充（可选）：还要看的表、关联或业务规则")} onChange={(e) => setSupplement(e.target.value)}
          onKeyDown={(e) => {
            if (submitOnEnter(e, "mod-enter") && !resume.isPending && pending === 0) {
              e.preventDefault();
              e.currentTarget.form?.requestSubmit();
            }
          }} />
        <button className="av-btn av-btn--primary" type="submit" disabled={resume.isPending || pending > 0}>
          <Icon name="play" />{resume.isPending ? t("提交中…") : t("继续分析")}</button>
      </form>
      {showing ? <EvidenceDrawer item={showing} onClose={() => setShowing(null)} /> : null}
    </section>
  );
}

/** 理解阶段的追问：用户回答后在同一次分析里继续（回答也会整理成可保存的经验候选）。 */
export type ClarifyItem = { dimension: string; original: string; options: string[] };
type AlignmentAnswer = Schemas["AnalysisAlignmentAnswerIn"];

export function ClarifyPanel({ runId, question, items }: { runId: string; question: string; items?: ClarifyItem[] }) {
  const [answer, setAnswer] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [chosen, setChosen] = useState<Record<string, string>>({});
  // 候选取值可直接点选：选中的值原样作为回答，后端逐项替换范围里的取值后继续，不再经模型解释（ADR 0021）
  const resume = useAction((value: string | AlignmentAnswer[]) => unwrap(api.POST("/api/analysis/runs/{run_id}/resume", {
    params: { path: { run_id: runId } }, body: { answer: value } })), ["analysis-run", "analysis-runs"]);
  const submit = (value: string | AlignmentAnswer[]) => { setError(null); resume.mutate(value, { onError: (err) => setError(errorText(err)) }); };
  const key = (i: ClarifyItem) => `${i.dimension}|${i.original}`;
  const pick = (i: ClarifyItem, o: string) => {
    // 只有一项待确认时点选即提交；多项时逐项选好再一起提交（可只提交一部分，剩下的会接着问）
    if ((items ?? []).length === 1) submit([{ dimension: i.dimension, original: i.original, value: o }]);
    else setChosen((c) => ({ ...c, [key(i)]: c[key(i)] === o ? "" : o }));
  };
  const selections = (items ?? []).filter((i) => chosen[key(i)]).map((i) => ({ dimension: i.dimension, original: i.original, value: chosen[key(i)] }));
  return (
    <section className="av-analysis__confirm av-approve" aria-label={t("回答追问")}>
      <header className="av-analysis__confirm-hd av-approve__hd"><Tile icon="ask" tone="warn" /><h3>{t("需要你确认范围")}</h3></header>
      <p className="av-analysis__question">{question}</p>
      {(items ?? []).map((i) => <div key={key(i)} className="av-analysis__choice">
        <span className="av-caption">{t("{{dimension}}：“{{original}}”", { dimension: i.dimension, original: i.original })}</span>
        <div className="av-analysis__options" role="group" aria-label={t("候选取值")}>
          {i.options.map((o) => <button key={o} type="button" disabled={resume.isPending} aria-pressed={chosen[key(i)] === o}
            className={`av-btn av-btn--sm ${chosen[key(i)] === o ? "av-btn--primary" : "av-btn--secondary"}`} onClick={() => pick(i, o)}>{o}</button>)}
        </div>
      </div>)}
      {(items ?? []).length > 1 ? <div className="av-actions">
        <button type="button" className="av-btn av-btn--primary av-btn--sm" disabled={resume.isPending || !selections.length}
          onClick={() => submit(selections)}>{t("按所选继续（{{count}}/{{total}}）", { count: selections.length, total: (items ?? []).length })}</button>
      </div> : null}
      {error ? <div className="av-banner av-banner--danger" role="alert">{error}</div> : null}
      <form className="av-analysis__confirm-ft" onSubmit={(e) => {
        e.preventDefault();
        submit(answer);
      }}>
        <label htmlFor={`ans-${runId}`} className="av-sr">{t("回答")}</label>
        <textarea id={`ans-${runId}`} className="av-textarea" rows={2} maxLength={2000} value={answer} autoFocus
          placeholder={t("例如：指的是哪个口径、哪个范围")} onChange={(e) => setAnswer(e.target.value)}
          onKeyDown={(e) => {
            if (submitOnEnter(e, "mod-enter") && !resume.isPending && answer.trim()) {
              e.preventDefault();
              e.currentTarget.form?.requestSubmit();
            }
          }} />
        <button className="av-btn av-btn--primary" type="submit" disabled={resume.isPending || !answer.trim()}>
          <Icon name="play" />{resume.isPending ? t("提交中…") : t("继续分析")}</button>
      </form>
    </section>
  );
}

export type SkillVersionRef = Schemas["SkillVersionRefOut"];

const SKILL_SOURCE: Record<string, string> = {
  explicit: t("已引用"),
  auto: t("自动选用"),
  tool: t("推理中加载"),
};

/** 报告的依据：每项标明来源与本次的确认结果；沿用上次的项单独标出。 */
export function SourcesPanel({ items, experiences, skills }: {
  items?: SourceItem[]; experiences?: { id: string; version: number }[]; skills?: SkillVersionRef[] | null;
}) {
  if (!items?.length && !experiences?.length && !skills?.length) return null;
  const pending = (items ?? []).filter((i) => i.status === "unconfirmed").length;
  return (
    <details className="av-fold av-analysis__sources" aria-label={t("分析依据")}>
      <summary>{t("分析依据")}{items !== undefined ? <> <span className="av-caption">{t("{{count}} 项", { count: items.length })}{pending ? t(" · {{pending}} 项未确认", { pending }) : ""}</span></> : null}
        {experiences?.length ? <Link className="av-caption" to="/analysis/experiences">{t("用到经验 {{count}} 条", { count: experiences.length })}</Link> : null}</summary>
      {items?.length ? (
        <ol className="av-panel av-panel--flat av-proposals av-proposals--compact">
          {items.map((i, n) => (
            <li key={`${i.id ?? "u"}-${n}`} className={`av-proposal${i.status === "rejected" ? " is-rejected" : ""}`}>
              <Pill tone="">{ITEM_KIND[i.kind] ?? i.kind}</Pill>
              <ItemContent item={i} />
              <SourcePill source={i.source} />
              <span className={`av-caption av-proposal__status is-${i.status}`}>
                {i.inherited ? t("沿用 · ") : ""}{ITEM_STATUS[i.status ?? ""] ?? ""}</span>
            </li>
          ))}
        </ol>
      ) : null}
      {skills?.length ? (
        <div className="av-analysis__skills">
          <span className="av-caption">{t("用到技能 {{count}} 个", { count: skills.length })}</span>
          <span className="av-analysis__skill-list">
            {skills.map((sk) => {
              const srcLabel = sk.source ? SKILL_SOURCE[sk.source] : undefined;
              return (
                <Link key={sk.version_id ?? `${sk.id}-${sk.version}`} className="av-tag av-analysis__skill-link"
                  to={`/skills/market?skill=${encodeURIComponent(sk.id)}`}>
                  <Icon name="skill" small />
                  <span>{sk.name} v{sk.version}</span>
                  {srcLabel ? <small className="av-analysis__skill-src">{srcLabel}</small> : null}
                </Link>
              );
            })}
          </span>
        </div>
      ) : null}
    </details>
  );
}

/** 对已完成的报告质疑或补充规则：带着已确认的范围与依据重新分析一次。 */
/** 回答下方常驻的输入框：继续追问、指出哪里不对或补充规则，都会基于这次分析开一轮新的。 */
/** 在同一个对话里接着分析：发出后跳到新的一轮（同一对话的页面会把它接在下面）。模型与档位沿用上一轮。 */
export function useContinue(runId: string) {
  const navigate = useNavigate();
  const [error, setError] = useState<string | null>(null);
  const m = useAction((text: string) => unwrap(api.POST("/api/analysis/runs/{run_id}/followup", {
    params: { path: { run_id: runId } }, body: { text } as never })), ["analysis-runs", "analysis-conversations", "analysis-conversation"]);
  return {
    pending: m.isPending, error,
    send: (text: string) => { setError(null); m.mutate(text, { onSuccess: (r) => navigate(`/analysis/runs/${r.id}`), onError: (e) => setError(errorText(e)) }); },
  };
}

export function FollowupForm({ run }: { run: Schemas["AnalysisRunOut"] }) {
  const runId = run.id;
  const navigate = useNavigate();
  const [text, setText] = useState("");
  const [error, setError] = useState<string | null>(null);
  const picker = useModelChoice((run as { model_choice?: ModelChoice | null }).model_choice);
  const skillPicker = useSkillPicker(text, setText);
  const followup = useAction(() => unwrap(api.POST("/api/analysis/runs/{run_id}/followup", {
    params: { path: { run_id: runId } },
    body: { text, ...(skillPicker.skills.length ? { skills: skillPicker.skills } : {}), ...picker.body } as never,
  })), ["analysis-runs", "analysis-conversations", "analysis-conversation"]);
  return (
    <form className="av-analysis__followup av-compose" onSubmit={(e) => {
      e.preventDefault();
      if (followup.isPending || !text.trim()) return;
      setError(null);
      followup.mutate(undefined, {
        onSuccess: (r) => { setText(""); skillPicker.clear(); navigate(`/analysis/runs/${r.id}`); },
        onError: (err) => setError(errorText(err)),
      });
    }}>
      {error ? <div className="av-banner av-banner--danger" role="alert">{error}</div> : null}
      <SkillTags skills={skillPicker.skills} onRemove={skillPicker.remove} />
      <div className="av-compose__row av-compose__row--followup">
        <SkillPickerTrigger state={skillPicker} />
        <label htmlFor={`fu-${runId}`} className="av-sr">{t("质疑或补充")}</label>
        {/* 追问框占位文案改为精炼书面短语 */}
        <textarea
          ref={skillPicker.textareaRef}
          id={`fu-${runId}`}
          rows={1}
          maxLength={4000}
          value={text}
          placeholder={t("追问、指正或补充规则")}
          {...skillPicker.textareaProps}
          onKeyDown={(e) => {
            if (skillPicker.onTextareaKeyDown(e)) return;
            if (submitOnEnter(e, "enter")) {
              e.preventDefault();
              e.currentTarget.form?.requestSubmit();
            }
          }}
        />
      </div>
      <div className="av-compose__bar">
        <span className="av-compose__spacer" />
        <ModelPicker state={picker} />
        <ContextMeter run={run} />
        <button className="av-compose__send" type="submit" aria-label={t("发送")}
          disabled={followup.isPending || !text.trim()}><Icon name="send" /></button>
      </div>
    </form>
  );
}

const candidateKey = (c: { source: { run_id: string; user_text?: string }; content: string }) =>
  `${c.source.run_id}|${c.source.user_text ?? c.content}`;

/** 本次确认、否决、补充整理出的经验候选：可改类型与内容，明确保存后才进入个人经验。 */
export function CandidatesPanel({ candidates }: { candidates?: Candidate[] }) {
  const list = useExperiencesQuery({ scope: "personal" });
  if (!candidates?.length) return null;
  const saved = new Set((list.data ?? []).map(candidateKey));
  return (
    <details className="av-fold av-analysis__candidates" aria-label={t("保存为经验")}>
      <summary>{t("保存为经验")} <span className="av-count">{candidates.length}</span></summary>
      <ol className="av-panel av-panel--flat av-proposals">
        {candidates.map((c, i) => <CandidateRow key={`${i}-${candidateKey(c)}`} candidate={c} saved={saved.has(candidateKey(c))} />)}
      </ol>
    </details>
  );
}

function CandidateRow({ candidate, saved }: { candidate: Candidate; saved: boolean }) {
  const [kind, setKind] = useState(candidate.kind);
  const [content, setContent] = useState(candidate.content);
  const [error, setError] = useState<string | null>(null);
  const save = useAction(() => unwrap(api.POST("/api/analysis/experiences", {
    body: { ...candidate, kind, content } as never })), ["analysis-experiences"]);
  return (
    <li className="av-proposal av-proposal--edit">
      <Select label={t("经验类型")} value={kind} onChange={setKind} disabled={saved} style={{ width: 104 }}>
        {Object.entries(EXP_KIND).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
      </Select>
      <textarea className="av-textarea" rows={2} maxLength={4000} value={content} disabled={saved} aria-label={t("经验内容")}
        title={refsTitle(candidate.refs)} onChange={(e) => setContent(e.target.value)} />
      {error ? <span className="av-claim__bad">{error}</span> : <span />}
      {saved ? <Pill tone="ok">{t("已保存")}</Pill> : (
        <button type="button" className="av-btn av-btn--secondary av-btn--sm" disabled={save.isPending || !content.trim()}
          onClick={() => save.mutate(undefined, { onError: (e) => setError(errorText(e)), onSuccess: () => setError(null) })}>
          {t("保存")}</button>
      )}
    </li>
  );
}

/** 个人与业务域经验：分析时按口径与资产召回；支持分享到业务域、防自审复核、编辑或撤销。 */
export function ExperienceList({
  all = false,
  scope = "personal",
  domainId,
  reviewStatus,
  search = "",
}: {
  all?: boolean;
  scope?: ExperienceScopeFilter;
  domainId?: string;
  reviewStatus?: "pending" | "approved" | "rejected";
  search?: string;
}) {
  const queryParams = scope === "pending"
    ? { scope: "domain" as const, domain_id: domainId, review_status: "pending" as const }
    : { scope: scope as "personal" | "domain", domain_id: domainId, review_status: reviewStatus };
  const list = useExperiencesQuery(queryParams);
  const domains = useDomains();
  const me = useMe();
  const roles = useRoles();
  const tz = useTimeZone();
  const [editing, setEditing] = useState<Experience | null>(null);
  const [sharing, setSharing] = useState<Experience | null>(null);
  const [rejecting, setRejecting] = useState<Experience | null>(null);
  const [message, setMessage] = useMessage();

  // 审批、撤销会改变哪些经验有效，重复与冲突的候选对随之出现或消失
  const revoke = useAction((id: string) => unwrap(api.POST("/api/analysis/experiences/{experience_id}/revoke", {
    params: { path: { experience_id: id } }, body: {} as never })), ["analysis-experiences", "experience-conflicts"]);
  const approve = useAction((id: string) => unwrap(api.POST("/api/analysis/experiences/{experience_id}/approve", {
    params: { path: { experience_id: id } }, body: {} })), ["analysis-experiences", "experience-conflicts"]);
  // 表关联由治理维护：旧的“关联”经验可以转成待审核的关联路径，转完后经验自动撤销
  const [proposed, setProposed] = useState<{ name: string; status: string } | null>(null);
  const toJoin = useAction((id: string) => unwrap(api.POST("/api/analysis/experiences/{experience_id}/to-join-path", {
    params: { path: { experience_id: id } } })), ["analysis-experiences", "join-paths"]);

  const domainMap = new Map((domains.data ?? []).map((d) => [d.id, d]));
  const canMaintainDomain = (did?: string | null) => {
    if (!did) return false;
    if (roles.has("admin")) return true;
    const d = domainMap.get(did);
    if (!d || !me.data) return false;
    return d.owner_id === me.data.id || d.members.some((m) => m.user_id === me.data?.id && m.role === "maintainer");
  };

  const term = search.trim().toLocaleLowerCase();
  // held：已批准，等待同一裁决的其他经验批准后一起生效；和待审核一样属于进行中，默认列出
  const inProgress = (e: Experience) => e.status === "active" || e.status === "held";
  const matchesRow = (e: Experience) =>
    (all || inProgress(e))
    && (!term || `${e.content} ${EXP_KIND[e.kind] ?? e.kind} ${e.review_note ?? ""}`.toLocaleLowerCase().includes(term));

  const emptyText = term
    ? t("没有匹配的经验")
    : scope === "pending"
      ? t("暂无待审核的业务域经验")
      : scope === "domain"
        ? t("暂无业务域共享经验")
        : t("暂无个人经验：在分析中确认或补充后保存");

  return (
    <section className="av-analysis__experiences">
      <Banner message={message} />
      {proposed ? <div className="av-banner av-banner--info" role="status">
        {proposed.status === "approved" ? t("已有相同的关联路径") : t("已提议为关联路径，等待负责人审核")}：{proposed.name}
        <Link className="av-btn av-btn--ghost av-btn--sm" to="/catalog/joins">{t("查看")}</Link></div> : null}
      {/* 经验列表加载与报错统一走 QueryState，分段筛选已上移至 PageHead */}
      <QueryState query={list} isEmpty={(data) => !data.some(matchesRow)}
        emptyText={emptyText} compact rows={3}>
        {(data) => (
          <div className="av-panel av-analysis__list">
            {data.filter(matchesRow).map((e) => {
              const isOwner = me.data?.id === e.owner_id;
              const isMaintainer = canMaintainDomain(e.domain_id);
              const selfReview = !!me.data && (me.data.id === e.owner_id || me.data.id === e.submitted_by);
              const domainName = e.domain_id ? (domainMap.get(e.domain_id)?.name ?? e.domain_id) : null;
              return (
                <div key={e.id} className={`av-row av-experience${inProgress(e) ? "" : " is-inactive"}`}>
                  <Pill tone="">{EXP_KIND[e.kind] ?? e.kind}</Pill>
                  <span className="av-row__main">
                    <span className="av-row__title av-experience__content">{e.content}</span>
                    <span className="av-row__meta" title={refsTitle(e.refs)}>
                      v{e.version} {t("· 引用 {{count}} 项 ·", { count: e.refs.length })} {formatTime(e.created_at, tz)}
                      {domainName ? ` · ${domainName}` : ""}
                      {e.status !== "active" ? ` · ${STATUS_LABEL[e.status]}` : ""}
                    </span>
                    <span className="av-experience__badges">
                      {e.scope === "domain" && e.review_status !== "none" ? (
                        <Status
                          value={e.review_status}
                          label={e.review_status === "pending" ? t("待审核") : e.review_status === "approved" ? t("已批准") : t("已驳回")}
                        />
                      ) : null}
                      {e.review_note ? (
                        <span className="av-caption av-experience__review-note">{t("审核意见：{{note}}", { note: e.review_note })}</span>
                      ) : null}
                      {e.applies_when ? (
                        <span className="av-caption av-experience__review-note">{t("适用条件：{{text}}", { text: e.applies_when })}</span>
                      ) : null}
                      {e.replaces?.length && e.review_status === "pending" ? (
                        <Pill tone="info" title={t("由重复与冲突裁决生成")}>{t("批准后替代 {{count}} 条原经验", { count: e.replaces.length })}</Pill>
                      ) : null}
                      {e.scope === "domain" && e.review_status === "pending" && isMaintainer && selfReview ? (
                        <span className="av-status av-status--warn">{t("不能审核自己提交的经验")}</span>
                      ) : null}
                    </span>
                  </span>
                  <span className="av-actions">
                    {e.status === "active" && e.scope === "personal" ? <>
                      {e.kind === "join" ? <button type="button" className="av-btn av-btn--secondary av-btn--sm" disabled={toJoin.isPending}
                        title={t("表关联由治理维护：转成待审核的关联路径，批准后所有人的分析都能用")}
                        onClick={() => { setMessage(null); setProposed(null); toJoin.mutate(e.id, {
                          onSuccess: (out) => setProposed(out as { name: string; status: string }),
                          onError: (err) => setMessage({ ok: false, text: errorText(err) }) }); }}>{t("转为关联路径")}</button> : null}
                      <button type="button" className="av-btn av-btn--secondary av-btn--sm" onClick={() => setSharing(e)}>
                        <Icon name="share" small />{t("分享到业务域")}
                      </button>
                      <button type="button" className="av-btn av-btn--ghost av-btn--sm" onClick={() => setEditing(e)}>{t("编辑")}</button>
                      <button type="button" className="av-btn av-btn--ghost av-btn--sm" disabled={revoke.isPending}
                        onClick={() => revoke.mutate(e.id, { onError: (err) => setMessage({ ok: false, text: errorText(err) }) })}>{t("撤销")}</button>
                    </> : null}
                    {e.status === "active" && e.scope === "domain" ? <>
                      {e.review_status === "pending" && isMaintainer ? <>
                        <button type="button" className="av-btn av-btn--secondary av-btn--sm" disabled={selfReview || approve.isPending}
                          onClick={() => setRejecting(e)}>{t("驳回")}</button>
                        <button type="button" className="av-btn av-btn--primary av-btn--sm" disabled={selfReview || approve.isPending}
                          onClick={() => { setMessage(null); approve.mutate(e.id, {
                            onSuccess: () => setMessage({ ok: true, text: t("已批准经验") }),
                            onError: (err) => setMessage({ ok: false, text: errorText(err) }),
                          }); }}>{approve.isPending ? t("批准中…") : t("批准")}</button>
                      </> : null}
                      {/* 裁决生成的经验被驳回后不单独重新分享，应回到“重复与冲突”重新裁决原经验 */}
                      {e.review_status === "rejected" && isOwner && !e.replaces?.length ? (
                        <button type="button" className="av-btn av-btn--secondary av-btn--sm" onClick={() => setSharing(e)}>
                          <Icon name="share" small />{t("重新分享")}
                        </button>
                      ) : null}
                      {isOwner || isMaintainer ? (
                        <button type="button" className="av-btn av-btn--ghost av-btn--sm" disabled={revoke.isPending}
                          onClick={() => revoke.mutate(e.id, { onError: (err) => setMessage({ ok: false, text: errorText(err) }) })}>{t("撤销")}</button>
                      ) : null}
                    </> : null}
                  </span>
                </div>
              );
            })}
          </div>
        )}
      </QueryState>
      {editing ? <EditExperience experience={editing} onClose={() => setEditing(null)} /> : null}
      {sharing ? <ShareExperienceDrawer experience={sharing} onClose={() => setSharing(null)} onShared={() => {
        setMessage({ ok: true, text: t("已提交到业务域等待审核") });
      }} /> : null}
      {rejecting ? <RejectExperienceDrawer experience={rejecting} onClose={() => setRejecting(null)} onRejected={() => {
        setMessage({ ok: true, text: t("已驳回经验") });
      }} /> : null}
    </section>
  );
}

export function ShareExperienceDrawer({ experience, onClose, onShared }: {
  experience: Experience;
  onClose: () => void;
  onShared?: (updated: Experience) => void;
}) {
  const domains = useDomains();
  const domainList = domains.data ?? [];
  const [domainId, setDomainId] = useState(
    experience.domain_id ?? (domainList.length === 1 ? domainList[0].id : ""),
  );
  const [message, setMessage] = useMessage();
  const resolvedDomainId = domainId || (domainList.length === 1 ? domainList[0].id : "");

  const submit = useAction(() => unwrap(api.POST("/api/analysis/experiences/{experience_id}/submit", {
    params: { path: { experience_id: experience.id } },
    body: { domain_id: resolvedDomainId },
  })), ["analysis-experiences"]);

  return (
    <Drawer
      title={t("分享到业务域")}
      onClose={() => { if (!submit.isPending) onClose(); }}
      footer={(
        <div className="av-actions">
          <button type="button" className="av-btn av-btn--ghost av-btn--sm" disabled={submit.isPending} onClick={onClose}>{t("取消")}</button>
          <button
            type="button"
            className="av-btn av-btn--primary av-btn--sm"
            disabled={submit.isPending || !resolvedDomainId}
            onClick={() => {
              setMessage(null);
              submit.mutate(undefined, {
                onSuccess: (updated) => { onShared?.(updated); onClose(); },
                onError: (err) => setMessage({ ok: false, text: errorText(err) }),
              });
            }}
          >
            {submit.isPending ? t("提交中…") : t("提交审核")}
          </button>
        </div>
      )}
    >
      <div className="av-vqr-form" aria-busy={submit.isPending}>
        <Banner message={message} />
        {!experience.refs.length ? (
          <div className="av-banner av-banner--warn" role="status">{t("该经验尚未绑定口径或资产引用，共享到业务域需要至少引用一项")}</div>
        ) : null}
        <label className="av-field">
          <span className="av-label">{t("目标业务域")} *</span>
          <Select label={t("目标业务域")} value={resolvedDomainId} disabled={submit.isPending} onChange={setDomainId}>
            <option value="">{t("选择业务域")}</option>
            {domainList.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
          </Select>
        </label>
        <div className="av-field">
          <span className="av-label">{t("经验内容")}</span>
          <p className="av-doc__note">{experience.content}</p>
        </div>
        <span className="av-caption">{t("提交后需由该业务域的其他负责人或维护者审核批准（禁止自审）")}</span>
      </div>
    </Drawer>
  );
}

export function RejectExperienceDrawer({ experience, onClose, onRejected }: {
  experience: Experience;
  onClose: () => void;
  onRejected?: (updated: Experience) => void;
}) {
  const [note, setNote] = useState("");
  const [message, setMessage] = useMessage();
  // 驳回裁决生成的经验会撤回整组，原经验的候选对重新出现
  const reject = useAction(() => unwrap(api.POST("/api/analysis/experiences/{experience_id}/reject", {
    params: { path: { experience_id: experience.id } },
    body: { note: note.trim() },
  })), ["analysis-experiences", "experience-conflicts"]);

  return (
    <Drawer
      title={t("驳回经验")}
      onClose={() => { if (!reject.isPending) onClose(); }}
      footer={(
        <div className="av-actions">
          <button type="button" className="av-btn av-btn--ghost av-btn--sm" disabled={reject.isPending} onClick={onClose}>{t("取消")}</button>
          <button
            type="button"
            className="av-btn av-btn--danger av-btn--sm"
            disabled={reject.isPending || !note.trim()}
            onClick={() => {
              setMessage(null);
              reject.mutate(undefined, {
                onSuccess: (updated) => { onRejected?.(updated); onClose(); },
                onError: (err) => setMessage({ ok: false, text: errorText(err) }),
              });
            }}
          >
            {reject.isPending ? t("驳回中…") : t("确认驳回")}
          </button>
        </div>
      )}
    >
      <div className="av-vqr-form" aria-busy={reject.isPending}>
        <Banner message={message} />
        <p className="av-doc__note">{experience.content}</p>
        <label className="av-field">
          <span className="av-label">{t("驳回理由")} *</span>
          <textarea
            className="av-textarea"
            rows={4}
            maxLength={1000}
            value={note}
            disabled={reject.isPending}
            placeholder={t("请说明驳回原因，便于提交人修改…")}
            onChange={(e) => setNote(e.target.value)}
          />
        </label>
      </div>
    </Drawer>
  );
}

function EditExperience({ experience, onClose }: { experience: Experience; onClose: () => void }) {
  const [kind, setKind] = useState(experience.kind);
  const [content, setContent] = useState(experience.content);
  const [error, setError] = useState<string | null>(null);
  const replace = useAction(() => unwrap(api.POST("/api/analysis/experiences/{experience_id}/replace", {
    params: { path: { experience_id: experience.id } },
    body: { kind, content, refs: experience.refs, source: experience.source } as never })), ["analysis-experiences"]);
  return (
    <Drawer title={t("编辑经验")} onClose={onClose} footer={<div className="av-actions">
      <button type="button" className="av-btn av-btn--ghost av-btn--sm" onClick={onClose}>{t("取消")}</button>
      <button type="button" className="av-btn av-btn--primary av-btn--sm" disabled={replace.isPending || !content.trim()}
        onClick={() => replace.mutate(undefined, { onSuccess: onClose, onError: (e) => setError(errorText(e)) })}>{t("保存新版本")}</button>
    </div>}>
      {error ? <div className="av-banner av-banner--danger" role="alert">{error}</div> : null}
      <label className="av-field"><span className="av-label">{t("类型")}</span>
        <Select label={t("经验类型")} value={kind} onChange={(v) => setKind(v as Experience["kind"])}>
          {Object.entries(EXP_KIND).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </Select></label>
      <label className="av-field"><span className="av-label">{t("内容")}</span>
        <textarea className="av-textarea" rows={8} maxLength={4000} value={content} onChange={(e) => setContent(e.target.value)} /></label>
      <span className="av-caption">{t("旧版本保留在留底中")}</span>
    </Drawer>
  );
}
