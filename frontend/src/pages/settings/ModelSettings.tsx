// 模型配置：提供方与模型能力、默认用途与容灾路由、定价与配额、用量与费用账本（?tab=providers|routing|quotas|usage）。
import { useMutation, useQueryClient, type UseQueryResult } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { useSearchParams } from "react-router";

import { api, ApiError, unwrap, type Schemas } from "../../api/client";
import {
  useModelPresets,
  useModelPricing,
  useModelProviders,
  useModelSettings,
  useTimeZone,
  type PricingCatalog,
} from "../../api/hooks";
import { Hint, Icon } from "../../components/Icon";
import { Banner, ConfirmDialog, Drawer, Empty, QueryState, Switch } from "../../components/ui";
import { Badge, Button, Tabs, TabsList, TabsTrigger } from "../../ui";
import { formatTime } from "../../format";
import { SettingsHeader, useMe } from "../../layout/Shell";
import { t } from "../../i18n";
import { formatContextWindow, parseContextWindow } from "./contextWindow";
import { ModelQuotasPanel } from "./ModelQuotasPanel";
import { ModelRoutingPanel } from "./ModelRoutingPanel";
import { ModelUsagePanel } from "./ModelUsagePanel";

type Provider = Schemas["ProviderOut"];
type PresetsOut = Schemas["PresetsOut"];
type Message = { ok: boolean; text: string } | null;
type ModelTab = "providers" | "routing" | "quotas" | "usage";

const PLAT: Record<string, string> = { openai_compatible: "OAI", anthropic: "ANT" };
const PRESET_LABEL: Record<string, string> = {
  deepseek: "DeepSeek",
  openai: "OpenAI",
  anthropic: "Anthropic",
  dashscope: t("通义千问"),
  custom: t("自定义"),
};
const VALID_TABS = new Set<ModelTab>(["providers", "routing", "quotas", "usage"]);

export function formatProviderName(p: { name: string; code?: string | null; preset?: string | null }): string {
  const raw = p.name.trim();
  const lower = raw.toLowerCase();
  if (lower === "env-default") return t("环境变量预设");
  if (lower in PRESET_LABEL) return PRESET_LABEL[lower];
  if (p.preset && lower === p.preset.toLowerCase() && PRESET_LABEL[p.preset]) {
    return PRESET_LABEL[p.preset];
  }
  return raw;
}

function errorText(e: unknown) {
  return e instanceof ApiError ? e.message : e instanceof Error ? e.message : t("操作失败");
}

function providerStatus(p: Provider): { cls: string; text: string } {
  if (!p.enabled) return { cls: "", text: t("已停用") };
  if (!p.has_api_key) return { cls: "av-status--warn", text: t("缺少密钥") };
  if (p.last_check?.ok === true) return { cls: "av-status--ok", text: t("已连接") };
  if (p.last_check?.ok === false) return { cls: "av-status--danger", text: t("检测失败") };
  return { cls: "", text: t("未检测") };
}

function ModelFeedback({ message, busy }: { message: Message; busy?: boolean }) {
  return (
    <div className="av-models__feedback" role={message?.ok === false && !busy ? "alert" : "status"} aria-busy={busy}>
      {busy ? <span className="av-status">{t("正在保存…")}</span> : <Banner message={message} />}
    </div>
  );
}

function resolveModelPrice(catalog: PricingCatalog | undefined, providerCode: string, modelId: string) {
  if (!catalog) return null;
  const exact = catalog.configured.find((c) => c.provider_code === providerCode && c.model_id === modelId);
  if (exact) return exact;
  const wild = catalog.configured.find((c) => c.provider_code === "*" && c.model_id === modelId);
  if (wild) return wild;
  const mid = modelId.toLowerCase();
  const direct = catalog.defaults.find((d) => d.model_id.toLowerCase() === mid);
  if (direct) return direct;
  const sorted = [...catalog.defaults].sort((a, b) => b.model_id.length - a.model_id.length);
  return sorted.find((d) => mid.startsWith(d.model_id.toLowerCase())) ?? null;
}

export function ModelSettings() {
  const qc = useQueryClient();
  const me = useMe();
  const timeZone = useTimeZone();
  const isAdmin = !!me.data?.roles.includes("admin");
  const [searchParams, setSearchParams] = useSearchParams();
  const rawTab = searchParams.get("tab") as ModelTab | null;
  const tab: ModelTab = rawTab && VALID_TABS.has(rawTab) ? rawTab : "providers";
  const setTab = (next: ModelTab) => {
    setSearchParams(
      (prev) => {
        const p = new URLSearchParams(prev);
        if (next === "providers") p.delete("tab");
        else p.set("tab", next);
        return p;
      },
      { replace: true },
    );
  };

  const providers = useModelProviders(true);
  const settings = useModelSettings(true);
  const presets = useModelPresets(true);
  const pricing = useModelPricing(true);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  const list = providers.data ?? [];
  const selected = list.find((p) => p.id === selectedId) ?? list[0];
  const enabledModels = list.reduce((sum, p) => sum + p.models.filter((m) => m.enabled).length, 0);
  const missingKeyCount = list.filter((p) => p.enabled && !p.has_api_key).length;
  const unhealthyCount = list.filter((p) => p.enabled && p.last_check?.ok === false).length;

  const refresh = async () => {
    await Promise.all([
      qc.invalidateQueries({ queryKey: ["model-providers"] }),
      qc.invalidateQueries({ queryKey: ["model-settings"] }),
    ]);
  };

  return (
    <div className="av-fill av-models">
      <SettingsHeader
        current="models"
        meta={
          settings.isSuccess ? (
            settings.data.mode === "configured" ? (
              <Badge tone="ok" variant="soft" size="sm">{t("已配置")}</Badge>
            ) : (
              <Badge tone="warn" variant="soft" size="sm" title={settings.data.note ?? ""}>{t("演示模型")}</Badge>
            )
          ) : null
        }
      >
        <div className="av-actions">
          <Button
            variant="primary"
            size="sm"
            disabled={!isAdmin}
            iconStart={<Icon name="plus" small />}
            onClick={() => setAdding(true)}
          >
            {t("添加提供方")}
          </Button>
        </div>
      </SettingsHeader>

      <div className="mb-1">
        <Tabs value={tab} onValueChange={(v) => setTab(v as ModelTab)} variant="line">
          <TabsList aria-label={t("模型配置")} className="max-tablet:gap-0 max-tablet:[&>button]:px-1 max-tablet:[&>button]:text-body-compact-strong">
            <TabsTrigger value="providers" count={providers.isSuccess ? list.length : undefined}>
              {t("接入配置")}
            </TabsTrigger>
            <TabsTrigger value="routing">
              {t("用途路由")}
            </TabsTrigger>
            <TabsTrigger value="quotas">
              {t("配额管控")}
            </TabsTrigger>
            <TabsTrigger value="usage">
              {t("用量统计")}
            </TabsTrigger>
          </TabsList>
        </Tabs>
      </div>

      {tab === "providers" ? (
        <>
          <div className="mb-1 flex flex-wrap items-center gap-x-6 gap-y-2 rounded-lg border border-line-subtle bg-surface px-4 py-2 text-body-compact">
            <span className="inline-flex items-center gap-2">
              <span className="text-caption text-fg-tertiary">{t("接入提供方")}</span>
              <span className="text-body-compact-strong tabular-nums text-fg">{providers.isSuccess ? list.length : "—"}</span>
              {unhealthyCount ? <Badge tone="danger" variant="soft" size="sm">{t("{{count}} 异常", { count: unhealthyCount })}</Badge> : null}
            </span>
            <span className="inline-flex items-center gap-2">
              <span className="text-caption text-fg-tertiary">{t("可用模型")}</span>
              <span className="text-body-compact-strong tabular-nums text-fg">{providers.isSuccess ? enabledModels : "—"}</span>
            </span>
            <span className="inline-flex items-center gap-2">
              <span className="text-caption text-fg-tertiary">{t("缺少密钥")}</span>
              <span className="text-body-compact-strong tabular-nums text-fg">{providers.isSuccess ? missingKeyCount : "—"}</span>
              {missingKeyCount ? <Badge tone="warn" variant="soft" size="sm">{t("需补全")}</Badge> : null}
            </span>
            <span className="inline-flex items-center gap-2">
              <span className="text-caption text-fg-tertiary">{t("运行模式")}</span>
              <span className="text-body-compact-strong text-fg">
                {settings.isSuccess ? (settings.data.mode === "configured" ? t("已配置") : t("演示模型")) : "—"}
              </span>
            </span>
          </div>
          {providers.isSuccess && list.length === 0 ? (
          <div className="flex flex-1 items-center justify-center rounded-lg border border-line-subtle bg-surface p-10">
            <Empty
              icon="plug"
              text={t("暂无模型提供方，可添加 OpenAI、Anthropic、DeepSeek 或兼容接口")}
            />
          </div>
        ) : (
        <div className="av-workspace av-models__workspace">
          <section className="av-pane av-models__providers" aria-label={t("提供方")}>
            <div className="av-pane-hd">
              <h2>{t("提供方")} {providers.isSuccess ? <span className="av-count">{list.length}</span> : null}</h2>
            </div>
            <div className="av-scroll">
              <QueryState query={providers} rows={4} compact>
                {(items) =>
                  items.map((p) => {
                    const status = providerStatus(p);
                    const displayName = formatProviderName(p);
                    const codeIsEnvDefault = p.code === "env-default";
                    const showHumanCode = codeIsEnvDefault && p.name.trim().toLowerCase() !== "env-default";
                    return (
                      <button
                        key={p.id}
                        type="button"
                        className="av-provider av-models__provider"
                        aria-current={p.id === selected?.id}
                        onClick={() => setSelectedId(p.id)}
                      >
                        <span className="av-row__main">
                          <span className="av-row__title" title={codeIsEnvDefault ? p.code : undefined}>{displayName}</span>
                          <span className="av-row__meta" title={p.code}>
                            {t("{{count}} 个模型 ·", { count: p.models.filter((m) => m.enabled).length })}{" "}
                            <span className={showHumanCode ? undefined : "av-mono"}>
                              {showHumanCode ? t("环境变量预设") : p.code}
                            </span>
                          </span>
                        </span>
                        <span className="av-models__provider-status">
                          <span className={`av-status ${status.cls}`}>{status.text}</span>
                        </span>
                      </button>
                    );
                  })
                }
              </QueryState>
            </div>
          </section>

          <section className="av-pane av-models__main" aria-label={t("模型配置")}>
            <QueryState query={providers} rows={5} compact>
              {() =>
                selected ? (
                  <ProviderDetail
                    key={selected.id}
                    provider={selected}
                    pricing={pricing.data}
                    timeZone={timeZone}
                    isAdmin={isAdmin}
                    onChanged={refresh}
                    onGoPricing={() => setTab("quotas")}
                  />
                ) : null
              }
            </QueryState>
          </section>
        </div>
        )}
        </>
      ) : (
        <div className="av-models__tab-scroll">
          <div className="av-models__tab-body">
            {tab === "routing" ? (
              <QueryState query={settings} rows={5}>
                {(data) => (
                  <QueryState query={providers} rows={4}>
                    {(items) => <ModelRoutingPanel settings={data} providers={items} isAdmin={isAdmin} onSaved={refresh} />}
                  </QueryState>
                )}
              </QueryState>
            ) : null}

            {tab === "quotas" ? (
              <ModelQuotasPanel providers={list} isAdmin={isAdmin} timeZone={timeZone} />
            ) : null}

            {tab === "usage" ? (
              <ModelUsagePanel providers={list} isAdmin={isAdmin} timeZone={timeZone} />
            ) : null}
          </div>
        </div>
      )}

      {adding ? (
        <AddProvider
          query={presets}
          onClose={() => setAdding(false)}
          onCreated={async (p) => {
            setSelectedId(p.id);
            setTab("providers");
            setAdding(false);
            await refresh();
          }}
        />
      ) : null}
    </div>
  );
}

function ProviderDetail({
  provider,
  pricing,
  timeZone,
  isAdmin,
  onChanged,
  onGoPricing,
}: {
  provider: Provider;
  pricing: PricingCatalog | undefined;
  timeZone: string;
  isAdmin: boolean;
  onChanged: () => Promise<void>;
  onGoPricing: () => void;
}) {
  const [baseUrl, setBaseUrl] = useState(provider.base_url);
  const [newKey, setNewKey] = useState("");
  const [editingKey, setEditingKey] = useState(!provider.has_api_key);
  const [modelInput, setModelInput] = useState("");
  const [fetched, setFetched] = useState<string[]>([]);
  const [message, setMessage] = useState<Message>(null);
  const [checking, setChecking] = useState<string | null>(null);

  const patch = useMutation({
    mutationFn: (body: Schemas["ProviderUpdate"]) =>
      unwrap(api.PATCH("/api/model-providers/{provider_id}", { params: { path: { provider_id: provider.id } }, body })),
    onSuccess: async (_, body) => {
      setMessage({ ok: true, text: t("已保存") });
      if (body.api_key !== undefined) {
        setNewKey("");
        setEditingKey(false);
      }
      await onChanged();
    },
    onError: (e) => setMessage({ ok: false, text: errorText(e) }),
  });
  const [confirmDelete, setConfirmDelete] = useState(false);
  const remove = useMutation({
    mutationFn: () => unwrap(api.DELETE("/api/model-providers/{provider_id}", { params: { path: { provider_id: provider.id } } })),
    onSuccess: onChanged,
    onError: (e) => setMessage({ ok: false, text: errorText(e) }),
  });
  const fetchModels = useMutation({
    mutationFn: () => unwrap(api.POST("/api/model-providers/{provider_id}/fetch-models", { params: { path: { provider_id: provider.id } } })),
    onSuccess: (r) => {
      setFetched(r.models);
      setMessage({ ok: true, text: t("获取到 {{count}} 个模型", { count: r.models.length }) });
    },
    onError: (e) => setMessage({ ok: false, text: errorText(e) }),
  });
  const busy = patch.isPending || remove.isPending || fetchModels.isPending || checking !== null;
  const disabled = !isAdmin || busy;

  async function check(modelId: string) {
    if (disabled) return;
    setChecking(modelId);
    setMessage(null);
    try {
      const r = await unwrap(
        api.POST("/api/model-providers/{provider_id}/check", {
          params: { path: { provider_id: provider.id } },
          body: { model_id: modelId },
        }),
      );
      setMessage(
        r.ok
          ? {
              ok: true,
              text: t("{{modelId}} 连接正常 · {{latency_ms}} ms · {{v3}}", {
                modelId,
                latency_ms: r.latency_ms,
                v3: r.tool_calling ? t("支持工具调用") : t("未发生工具调用"),
              }),
            }
          : { ok: false, text: r.error ?? t("检测失败") },
      );
      await onChanged();
    } catch (e) {
      setMessage({ ok: false, text: errorText(e) });
    } finally {
      setChecking(null);
    }
  }

  const models = provider.models;
  const setModels = (next: Schemas["ModelEntry"][]) => {
    if (!disabled) patch.mutate({ models: next });
  };
  const addable = fetched.filter((id) => !models.some((m) => m.id === id));
  const last = provider.last_check;
  const connectionDirty = baseUrl.trim() !== provider.base_url || !!newKey.trim();

  const displayName = formatProviderName(provider);
  const codeIsEnvDefault = provider.code === "env-default";

  return (
    <>
      <div className="av-pane-hd av-models__object-header">
        <h2 title={codeIsEnvDefault ? provider.code : undefined}>
          {displayName}
          {codeIsEnvDefault && provider.name.trim().toLowerCase() !== "env-default" ? (
            <span className="av-tag" title={provider.code}>{t("环境变量预设")}</span>
          ) : null}
          <span className="av-plat">{PLAT[provider.kind]}</span>
          {provider.preset ? <span className="av-tag">{PRESET_LABEL[provider.preset] ?? provider.preset}</span> : null}
        </h2>
        <div className="av-actions">
          <span className="av-caption">{t("启用")}</span>
          <Switch
            label={t("启用提供方 {{name}}", { name: displayName })}
            checked={provider.enabled}
            disabled={disabled}
            onChange={(v) => {
              if (!disabled) patch.mutate({ enabled: v });
            }}
          />
          <button
            type="button"
            className="av-btn av-btn--ghost av-btn--sm av-btn--icon"
            aria-label={t("删除提供方 {{name}}", { name: displayName })}
            disabled={disabled}
            onClick={() => {
              if (!disabled) setConfirmDelete(true);
            }}
          >
            <Icon name="trash" />
          </button>
        </div>
      </div>
      {confirmDelete ? (
        <ConfirmDialog
          title={t("删除提供方 {{name}}？", { name: displayName })}
          danger
          confirm={t("删除")}
          onCancel={() => setConfirmDelete(false)}
          onConfirm={async () => {
            await remove.mutateAsync();
            setConfirmDelete(false);
          }}
        />
      ) : null}
      <div className="av-scroll">
        <div className="av-models__detail-body">
        <ModelFeedback message={message} busy={patch.isPending || remove.isPending} />
        <form
          className="av-models__connection"
          aria-label={t("连接配置")}
          aria-busy={patch.isPending}
          onSubmit={(e) => {
            e.preventDefault();
            if (disabled || !connectionDirty || !baseUrl.trim()) return;
            patch.mutate({ base_url: baseUrl.trim(), ...(newKey.trim() ? { api_key: newKey.trim() } : {}) });
          }}
        >
          <h3 className="av-models__section-title">{t("连接")}</h3>
          <label className="av-field">
            <span className="av-label">
              {t("接口地址")} <Hint text={t("填写根地址，下方显示实际请求端点")} />
            </span>
            <input className="av-input av-mono" value={baseUrl} required disabled={disabled} onChange={(e) => setBaseUrl(e.target.value)} />
          </label>
          <span className="av-caption av-mono av-models__endpoint">{provider.endpoint}</span>
          <div className="av-formrow">
            <label className="av-field">
              <span className="av-label">
                {t("API 密钥")} <Hint text={t("加密存储，只写不读；界面仅显示末四位")} />
              </span>
              {editingKey ? (
                <input
                  className="av-input av-mono"
                  type="password"
                  autoComplete="new-password"
                  placeholder={t("输入新密钥")}
                  value={newKey}
                  disabled={disabled}
                  onChange={(e) => setNewKey(e.target.value)}
                />
              ) : (
                <input className="av-input av-mono" value={provider.api_key ?? t("未设置")} disabled readOnly />
              )}
            </label>
            {!editingKey ? (
              <button type="button" className="av-btn av-btn--secondary" disabled={disabled} onClick={() => setEditingKey(true)}>
                <Icon name="key" />{t("更换")}
              </button>
            ) : provider.has_api_key ? (
              <button
                type="button"
                className="av-btn av-btn--secondary"
                disabled={disabled}
                onClick={() => {
                  setEditingKey(false);
                  setNewKey("");
                }}
              >
                {t("取消更换")}
              </button>
            ) : null}
          </div>
          <div className="av-actions">
            <button type="submit" className="av-btn av-btn--primary" disabled={disabled || !connectionDirty || !baseUrl.trim()}>
              {patch.isPending ? t("保存中…") : t("保存连接")}
            </button>
          </div>
        </form>

        <section className="av-models__models" aria-label={t("模型列表")}>
          <div className="av-models__section-header">
            <h3 className="av-models__section-title">
              {t("模型")} <span className="av-count">{models.length}</span>
              <Hint text={t("启用与移除即时保存；问数理解模型需要通过工具调用检测")} />
            </h3>
            <div className="av-actions">
              <span className="av-caption">{t("即时保存")}</span>
              <button
                type="button"
                className="av-btn av-btn--secondary av-btn--sm"
                disabled={disabled || !provider.has_api_key}
                aria-busy={fetchModels.isPending}
                onClick={() => {
                  if (!disabled) fetchModels.mutate();
                }}
              >
                <Icon name="refresh" small />
                {fetchModels.isPending ? t("获取中…") : t("获取模型列表")}
              </button>
            </div>
          </div>
          {models.length === 0 && addable.length === 0 ? (
            <Empty text={t("暂无模型，请获取列表或手动添加")} compact />
          ) : (
            <div className="av-table-wrap">
              <table className="av-table av-models__table">
                <thead>
                  <tr>
                    <th>{t("模型")}</th>
                    <th>{t("能力与工具")}</th>
                    <th>
                      {t("上下文窗口")}{" "}
                      <Hint text={t("模型一次能接收的最多 token 数，问数页据此显示上下文用量；提供方接口不提供，需按文档填写，可带单位 k（千）、M（百万），如 200k、1M；不填只显示用量")} />
                    </th>
                    <th>{t("单价 (/1M)")}</th>
                    <th>{t("启用")}</th>
                    <th className="end">{t("操作")}</th>
                  </tr>
                </thead>
                <tbody>
                  {models.map((m) => {
                    const price = resolveModelPrice(pricing, provider.code, m.id);
                    const efforts = m.efforts ?? [];
                    return (
                      <tr key={m.id} aria-busy={checking === m.id}>
                        <td className="av-mono">{m.id}</td>
                        <td>
                          <div className="av-models__caps">
                            <span className="av-pill av-pill--info">{t("流式")}</span>
                            {efforts.length ? (
                              <span
                                className="av-pill av-pill--ok"
                                title={efforts.map((e) => e.label).join(" / ")}
                              >
                                {t("思考")}
                              </span>
                            ) : null}
                            {m.tool_calling === true ? (
                              <span className="av-status av-status--ok">{t("支持工具")}</span>
                            ) : m.tool_calling === false ? (
                              <span className="av-status av-status--danger">{t("不支持工具")}</span>
                            ) : (
                              <span className="av-status">{t("未检测")}</span>
                            )}
                          </div>
                        </td>
                        <td>
                          <input
                            className="av-input av-mono av-models__ctx"
                            type="text"
                            inputMode="decimal"
                            autoComplete="off"
                            aria-label={t("{{id}} 的上下文窗口（token）", { id: m.id })}
                            placeholder={t("如 200k、1M")}
                            disabled={disabled}
                            defaultValue={formatContextWindow(m.context_window)}
                            key={`${m.id}-${m.context_window ?? ""}`}
                            onBlur={(e) => {
                              const input = e.currentTarget;
                              const v = parseContextWindow(input.value);
                              if (v === undefined) {
                                input.setAttribute("aria-invalid", "true");
                                input.setAttribute("data-tip", t("请输入数字，可带单位 k、M（如 200k、1M），范围 1024–10M"));
                                return;
                              }
                              input.removeAttribute("aria-invalid");
                              input.removeAttribute("data-tip");
                              input.value = formatContextWindow(v);
                              if (v !== (m.context_window ?? null)) {
                                setModels(models.map((x) => (x.id === m.id ? { ...x, context_window: v } : x)));
                              }
                            }}
                          />
                        </td>
                        <td>
                          {price ? (
                            <button
                              type="button"
                              className="av-btn av-btn--ghost av-btn--sm av-mono"
                              onClick={onGoPricing}
                              title={t("点击前往定价与配额调整")}
                            >
                              {price.currency === "CNY" ? "¥" : "$"}
                              {price.input_per_1m} / {price.output_per_1m}
                            </button>
                          ) : (
                            <button type="button" className="av-btn av-btn--ghost av-btn--sm" onClick={onGoPricing}>
                              {t("去配置")}
                            </button>
                          )}
                        </td>
                        <td>
                          <Switch
                            label={t("启用模型 {{id}}", { id: m.id })}
                            checked={m.enabled}
                            disabled={disabled}
                            onChange={(v) => setModels(models.map((x) => (x.id === m.id ? { ...x, enabled: v } : x)))}
                          />
                        </td>
                        <td className="end">
                          <div className="av-actions">
                            <button
                              type="button"
                              className="av-btn av-btn--secondary av-btn--sm"
                              disabled={disabled || !provider.has_api_key}
                              onClick={() => check(m.id)}
                            >
                              {checking === m.id ? t("检测中…") : t("检测")}
                            </button>
                            <button
                              type="button"
                              className="av-btn av-btn--ghost av-btn--sm av-btn--icon"
                              aria-label={t("移除模型 {{id}}", { id: m.id })}
                              disabled={disabled}
                              onClick={() => setModels(models.filter((x) => x.id !== m.id))}
                            >
                              <Icon name="trash" small />
                            </button>
                          </div>
                        </td>
                      </tr>
                    );
                  })}
                  {addable.map((id) => (
                    <tr key={`f-${id}`}>
                      <td className="av-mono av-muted">{id}</td>
                      <td><span className="av-caption">{t("可添加")}</span></td>
                      <td />
                      <td />
                      <td />
                      <td className="end">
                        <button
                          type="button"
                          className="av-btn av-btn--secondary av-btn--sm"
                          disabled={disabled}
                          onClick={() => setModels([...models, { id, enabled: true, tool_calling: null }])}
                        >
                          {t("添加")}
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <form
            className="av-formrow"
            aria-label={t("手动添加模型")}
            onSubmit={(e) => {
              e.preventDefault();
              if (disabled || !modelInput.trim() || models.some((m) => m.id === modelInput.trim())) return;
              patch.mutate(
                { models: [...models, { id: modelInput.trim(), enabled: true, tool_calling: null }] },
                { onSuccess: () => setModelInput("") },
              );
            }}
          >
            <label className="av-field">
              <span className="av-label">{t("模型 ID")}</span>
              <input
                className="av-input av-mono"
                value={modelInput}
                disabled={disabled}
                placeholder={t("例如 deepseek-flash")}
                onChange={(e) => setModelInput(e.target.value)}
              />
            </label>
            <button
              type="submit"
              className="av-btn av-btn--secondary"
              disabled={disabled || !modelInput.trim() || models.some((m) => m.id === modelInput.trim())}
            >
              <Icon name="plus" />{t("添加")}
            </button>
          </form>
        </section>
        {last?.checked_at ? (
          <dl className="av-kv">
            <dt>{t("最近检测")}</dt>
            <dd>
              <span className={`av-status ${last.ok ? "av-status--ok" : "av-status--danger"}`}>{last.ok ? t("正常") : t("失败")}</span>
              {" · "}<span className="av-mono">{last.model_id}</span>{" · "}<span className="av-mono">{last.latency_ms} ms</span>
            </dd>
            <dt>{t("时间")}</dt><dd className="av-mono">{formatTime(last.checked_at, timeZone)}</dd>
            {last.error ? <><dt>{t("原因")}</dt><dd className="av-mono">{last.error}</dd></> : null}
          </dl>
        ) : null}
        </div>
      </div>
    </>
  );
}

function AddProvider({
  query,
  onClose,
  onCreated,
}: {
  query: UseQueryResult<PresetsOut>;
  onClose: () => void;
  onCreated: (p: Provider) => Promise<void>;
}) {
  const [preset, setPreset] = useState("");
  const [code, setCode] = useState("");
  const [baseUrl, setBaseUrl] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [message, setMessage] = useState<Message>(null);
  useEffect(() => {
    const first = query.data && Object.keys(query.data.presets)[0];
    if (first && !preset) {
      setPreset(first);
      setCode(first === "custom" ? "" : first);
      setBaseUrl(query.data!.presets[first].base_url);
    }
  }, [query.data, preset]);
  const create = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST("/api/model-providers", {
          body: {
            code: code.trim(),
            preset: preset as Schemas["ProviderCreate"]["preset"],
            base_url: baseUrl.trim() || null,
            api_key: apiKey.trim() || null,
            models: [],
          },
        }),
      ),
    onSuccess: onCreated,
    onError: (e) => setMessage({ ok: false, text: errorText(e) }),
  });
  const validCode = /^[a-z0-9_-]+$/.test(code.trim());
  const ready = query.isSuccess && !!query.data.presets[preset] && validCode && !!baseUrl.trim();

  return (
    <Drawer
      title={t("添加提供方")}
      onClose={onClose}
      footer={
        <>
          <button type="button" className="av-btn av-btn--secondary" disabled={create.isPending} onClick={onClose}>
            {t("取消")}
          </button>
          <button type="submit" form="model-provider-create" className="av-btn av-btn--primary" disabled={!ready || create.isPending}>
            {create.isPending ? t("添加中…") : t("添加")}
          </button>
        </>
      }
    >
      <QueryState
        query={query}
        isEmpty={(data) => Object.keys(data.presets).length === 0}
        emptyText={t("暂无可用提供方预设")}
        emptyAction={
          <button type="button" className="av-btn av-btn--secondary" onClick={() => query.refetch()}>
            {t("重新加载")}
          </button>
        }
        rows={5}
        compact
      >
        {(presets) => (
          <form
            id="model-provider-create"
            className="av-models__add-form"
            aria-busy={create.isPending}
            onSubmit={(e) => {
              e.preventDefault();
              if (ready && !create.isPending) create.mutate();
            }}
          >
            <fieldset className="av-models__presets" disabled={create.isPending}>
              <legend className="av-label">{t("提供方类型")}</legend>
              {Object.keys(presets.presets).map((k) => (
                <label key={k} className="av-option">
                  <input
                    type="radio"
                    name="preset"
                    checked={preset === k}
                    onChange={() => {
                      setPreset(k);
                      setCode(k === "custom" ? "" : k);
                      setBaseUrl(presets.presets[k].base_url);
                      setMessage(null);
                    }}
                  />
                  <span>
                    <span className="av-option__title">{presets.presets[k].name}</span>
                    <br />
                    <span className="av-option__meta av-mono">{presets.presets[k].base_url || t("自填接口地址")}</span>
                  </span>
                </label>
              ))}
            </fieldset>
            <label className="av-field">
              <span className="av-label">
                {t("编码")} <Hint text={t("小写字母、数字、- 或 _，用于区分同类提供方")} />
              </span>
              <input
                className="av-input av-mono"
                value={code}
                required
                pattern="[a-z0-9_-]+"
                disabled={create.isPending}
                aria-invalid={!!code && !validCode}
                aria-describedby={code && !validCode ? "model-code-error" : undefined}
                onChange={(e) => setCode(e.target.value)}
              />
              {code && !validCode ? (
                <span id="model-code-error" className="av-status av-status--danger">{t("仅支持小写字母、数字、- 和 _")}</span>
              ) : null}
            </label>
            <label className="av-field">
              <span className="av-label">{t("接口地址")}</span>
              <input className="av-input av-mono" value={baseUrl} required disabled={create.isPending} onChange={(e) => setBaseUrl(e.target.value)} />
            </label>
            <label className="av-field">
              <span className="av-label">{t("API 密钥")}</span>
              <input
                className="av-input av-mono"
                type="password"
                autoComplete="new-password"
                value={apiKey}
                disabled={create.isPending}
                onChange={(e) => setApiKey(e.target.value)}
              />
            </label>
            <ModelFeedback message={message} />
          </form>
        )}
      </QueryState>
    </Drawer>
  );
}
