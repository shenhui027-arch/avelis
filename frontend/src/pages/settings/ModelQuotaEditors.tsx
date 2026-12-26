import { useState } from "react";
import type { Schemas } from "../../api/client";
import type { useDomains, useUsers } from "../../api/hooks";
import { Hint } from "../../components/Icon";
import { Drawer, Select, SuggestInput, Switch } from "../../components/ui";
import { t } from "../../i18n";
import { pricingRequest, quotaRequest, type PricingDraft, type QuotaDraft } from "./modelQuotaDraft";

export function PricingEditor({ initial, pending, onSave, onClose, serverError, providerCodes, modelSuggestions }: {
  initial: PricingDraft;
  pending: boolean;
  onSave: (request: Schemas["PricingItemIn"]) => void;
  onClose: () => void;
  serverError?: string;
  providerCodes: string[]; modelSuggestions: string[];
}) {
  const [pricingDraft, setPricingDraft] = useState(initial);
  const [error, setError] = useState<string | null>(null);
  return (
    <Drawer
      title={t("配置模型定价")}
      onClose={() => !pending && onClose()}
      footer={
        <>
          <button type="button" className="av-btn av-btn--secondary" disabled={pending} onClick={() => onClose()}>
            {t("取消")}
          </button>
          <button
            type="submit"
            form="model-pricing-form"
            className="av-btn av-btn--primary"
            disabled={pending || !pricingDraft.model_id.trim()}
          >
            {pending ? t("保存中…") : t("保存定价")}
          </button>
        </>
      }
    >
      <form
        id="model-pricing-form"
        className="av-stack"
        onSubmit={(e) => {
          e.preventDefault();
          if (pending) return;
          const request = pricingRequest(pricingDraft);
          if (!request) {
            setError(t("请填写模型和非负单价，免费时填 0"));
            return;
          }
          setError(null);
          onSave(request);
        }}
        onInput={() => setError(null)}
      >
        {error || serverError ? <div role="alert" className="av-banner av-banner--danger">{error || serverError}</div> : null}
        <label className="av-field">
          <span className="av-label">{t("提供方编码")} <Hint text={t("填 * 表示匹配所有提供方的同名模型")} /></span>
          <SuggestInput
            label={t("提供方编码")}
            className="av-input av-mono"
            value={pricingDraft.provider_code}
            suggestions={providerCodes}
            placeholder="*"
            onChange={(v) => setPricingDraft({ ...pricingDraft, provider_code: v })}
          />
        </label>
        <label className="av-field">
          <span className="av-label">{t("模型 ID")}</span>
          <SuggestInput
            label={t("模型 ID")}
            className="av-input av-mono"
            value={pricingDraft.model_id}
            suggestions={modelSuggestions}
            required
            placeholder="gpt-5"
            onChange={(v) => setPricingDraft({ ...pricingDraft, model_id: v })}
          />
        </label>
        <div className="av-formrow">
          <label className="av-field">
            <span className="av-label">{t("输入单价 (/ 1M Tokens)")}</span>
            <input
              className="av-input av-mono"
              type="number"
              step="0.0001"
              min="0"
              required
              value={pricingDraft.input_per_1m}
              onChange={(e) => setPricingDraft({ ...pricingDraft, input_per_1m: e.target.value })}
            />
          </label>
          <label className="av-field">
            <span className="av-label">{t("输出单价 (/ 1M Tokens)")}</span>
            <input
              className="av-input av-mono"
              type="number"
              step="0.0001"
              min="0"
              required
              value={pricingDraft.output_per_1m}
              onChange={(e) => setPricingDraft({ ...pricingDraft, output_per_1m: e.target.value })}
            />
          </label>
        </div>
        <div className="av-formrow">
          <label className="av-field">
            <span className="av-label">{t("缓存命中单价 (/ 1M)")}</span>
            <input
              className="av-input av-mono"
              type="number"
              step="0.0001"
              min="0"
              placeholder={t("留空则按输入单价")}
              value={pricingDraft.cache_hit_per_1m}
              onChange={(e) => setPricingDraft({ ...pricingDraft, cache_hit_per_1m: e.target.value })}
            />
          </label>
          <label className="av-field">
            <span className="av-label">{t("币种")}</span>
            <Select
              label={t("币种")}
              value={pricingDraft.currency}
              onChange={(currency) => setPricingDraft({ ...pricingDraft, currency })}
            >
              <option value="USD">USD ($)</option>
              <option value="CNY">CNY (¥)</option>
            </Select>
          </label>
        </div>
      </form>
    </Drawer>
  );
}

export function QuotaEditor({ initial, pending, onSave, onClose, serverError, users, domains }: {
  initial: QuotaDraft;
  pending: boolean;
  onSave: (request: Schemas["QuotaUpsertIn"]) => void;
  onClose: () => void;
  serverError?: string;
  users: ReturnType<typeof useUsers>; domains: ReturnType<typeof useDomains>;
}) {
  const [quotaDraft, setQuotaDraft] = useState(initial);
  const [error, setError] = useState<string | null>(null);
  return (
    <Drawer
      title={t("配置配额与限流规则")}
      onClose={() => !pending && onClose()}
      footer={
        <>
          <button type="button" className="av-btn av-btn--secondary" disabled={pending} onClick={() => onClose()}>
            {t("取消")}
          </button>
          <button
            type="submit"
            form="llm-quota-form"
            className="av-btn av-btn--primary"
            disabled={pending || !quotaDraft.scope_id}
          >
            {pending ? t("保存中…") : t("保存规则")}
          </button>
        </>
      }
    >
      <form
        id="llm-quota-form"
        className="av-stack"
        onSubmit={(e) => {
          e.preventDefault();
          if (pending) return;
          const request = quotaRequest(quotaDraft);
          if (!request) {
            setError(t("请选择作用域，并填写非负限额。Token 和每分钟请求数须为整数。"));
            return;
          }
          setError(null);
          onSave(request);
        }}
        onInput={() => setError(null)}
      >
        {error || serverError ? <div role="alert" className="av-banner av-banner--danger">{error || serverError}</div> : null}
        <label className="av-field">
          <span className="av-label">{t("作用域类型")}</span>
          <Select
            label={t("作用域类型")}
            value={quotaDraft.scope_type}
            onChange={(val) => {
              const st = val as "global" | "user" | "domain";
              const nextId = st === "global" ? "*" : st === "user" ? (users.data?.[0]?.id ?? "") : (domains.data?.[0]?.id ?? "");
              setQuotaDraft({ ...quotaDraft, scope_type: st, scope_id: nextId });
            }}
          >
            <option value="global">{t("全局")}</option>
            <option value="user">{t("用户")}</option>
            <option value="domain">{t("业务域")}</option>
          </Select>
        </label>
        {quotaDraft.scope_type === "user" ? (
          <label className="av-field">
            <span className="av-label">{t("目标用户")}</span>
            <Select
              label={t("目标用户")}
              value={quotaDraft.scope_id}
              onChange={(scope_id) => setQuotaDraft({ ...quotaDraft, scope_id })}
            >
              {(users.data ?? []).map((u) => (
                <option key={u.id} value={u.id}>{u.display_name} ({u.username})</option>
              ))}
            </Select>
          </label>
        ) : quotaDraft.scope_type === "domain" ? (
          <label className="av-field">
            <span className="av-label">{t("目标业务域")}</span>
            <Select
              label={t("目标业务域")}
              value={quotaDraft.scope_id}
              onChange={(scope_id) => setQuotaDraft({ ...quotaDraft, scope_id })}
            >
              {(domains.data ?? []).map((d) => (
                <option key={d.id} value={d.id}>{d.name}</option>
              ))}
            </Select>
          </label>
        ) : null}
        <div className="av-formrow">
          <label className="av-field">
            <span className="av-label">{t("日 Token 上限")}</span>
            <input
              className="av-input av-mono"
              type="number"
              min="0"
              placeholder={t("不限制")}
              value={quotaDraft.daily_token_limit}
              onChange={(e) => setQuotaDraft({ ...quotaDraft, daily_token_limit: e.target.value })}
            />
          </label>
          <label className="av-field">
            <span className="av-label">{t("月 Token 上限")}</span>
            <input
              className="av-input av-mono"
              type="number"
              min="0"
              placeholder={t("不限制")}
              value={quotaDraft.monthly_token_limit}
              onChange={(e) => setQuotaDraft({ ...quotaDraft, monthly_token_limit: e.target.value })}
            />
          </label>
        </div>
        <div className="av-formrow">
          <label className="av-field">
            <span className="av-label">{t("日费用上限")}</span>
            <input
              className="av-input av-mono"
              type="number"
              step="0.01"
              min="0"
              placeholder={t("不限制")}
              value={quotaDraft.daily_cost_limit}
              onChange={(e) => setQuotaDraft({ ...quotaDraft, daily_cost_limit: e.target.value })}
            />
          </label>
          <label className="av-field">
            <span className="av-label">{t("月费用上限")}</span>
            <input
              className="av-input av-mono"
              type="number"
              step="0.01"
              min="0"
              placeholder={t("不限制")}
              value={quotaDraft.monthly_cost_limit}
              onChange={(e) => setQuotaDraft({ ...quotaDraft, monthly_cost_limit: e.target.value })}
            />
          </label>
        </div>
        <label className="av-field">
          <span className="av-label">{t("每分钟请求上限 (RPM)")}</span>
          <input
            className="av-input av-mono"
            type="number"
            min="0"
            placeholder={t("留空使用系统默认值")}
            value={quotaDraft.rpm_limit}
            onChange={(e) => setQuotaDraft({ ...quotaDraft, rpm_limit: e.target.value })}
          />
        </label>
        <div className="av-toggle-row">
          <span className="av-toggle-row__text"><span>{t("启用此配额规则")}</span></span>
          <Switch
            label={t("启用此配额规则")}
            checked={quotaDraft.enabled}
            onChange={(enabled) => setQuotaDraft({ ...quotaDraft, enabled })}
          />
        </div>
      </form>
    </Drawer>
  );
}
