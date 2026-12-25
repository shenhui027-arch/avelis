// 治理中心（原目录）：按三层治理（总览 / 元数据层 / 语义层 / 业务层）组织导航，支持批量指标操作与高密度资产筛选。
import { useEffect, useRef, useState } from "react";
import { Link, Navigate, useNavigate, useParams, useSearchParams } from "react-router";
import { useQueryClient } from "@tanstack/react-query";
import { useVirtualizer } from "@tanstack/react-virtual";

import { useAssetSearch, useCatalogCounts, useDatasources, useDomains, useMetrics, useUsers, type Asset, type Domain, type Metric } from "../../api/hooks";
import { useDebounced } from "../../components/AssetPicker";
import { Banner, Count, DomainDot, Empty, Icon, KIND_LABEL, Pager, Pill, QueryState, SWATCHES, Status, Tile, useMessage } from "../../components/ui";
import { useRoles } from "../../layout/Shell";
import { useRegisterHostContext } from "../../layout/hostContext";
import { t } from "../../i18n";
import { Badge, Button, Checkbox, FilterBar, Select } from "../../ui";
import { AssetDetail } from "./AssetDetail";
import { DomainDetail, NewDomain } from "./DomainDetail";
import { GlobalHealthView } from "./GlobalHealthView";
import { GovernanceOverview } from "./GovernanceOverview";
import { JoinPaths } from "./JoinPaths";
import { MetricDetail, NewMetric } from "./MetricDetail";
import { OssieCenter } from "./OssieCenter";
import { OssieImportDrawer } from "./OssieInterchange";
import { VerifiedQueries } from "./VerifiedQueries";
import { batchMetricsAction, useGovernanceOverview } from "./governanceApi";
import "./governance.css";

const ASSET_PAGE = 100;

type Section = "overview" | "assets" | "health" | "metrics" | "joins" | "queries" | "interchange" | "domains";
type SectionItem = { key: Section; label: string; search: string; icon: string };

const SECTION_GROUPS: { key: string; label: string; items: SectionItem[] }[] = [
  {
    key: "overview-group",
    label: t("总览"),
    items: [
      { key: "overview", label: t("治理总览"), search: "", icon: "gauge" },
    ],
  },
  {
    key: "metadata-group",
    label: t("元数据层"),
    items: [
      { key: "assets", label: t("资产", { context: "list" }), search: t("搜索资产"), icon: "db" },
      { key: "health", label: t("血缘体检"), search: "", icon: "activity" },
    ],
  },
  {
    key: "semantic-group",
    label: t("语义层"),
    items: [
      { key: "metrics", label: t("指标", { context: "list" }), search: t("搜索指标"), icon: "chart" },
      { key: "joins", label: t("关联路径"), search: t("搜索关联路径"), icon: "link" },
      { key: "queries", label: t("标准查询", { context: "list" }), search: t("搜索标准查询"), icon: "check" },
      { key: "interchange", label: t("语义模型互通"), search: "", icon: "upload" },
    ],
  },
  {
    key: "business-group",
    label: t("业务层"),
    items: [
      { key: "domains", label: t("业务域", { context: "list" }), search: t("搜索业务域"), icon: "users" },
    ],
  },
];

const ALL_SECTIONS: SectionItem[] = SECTION_GROUPS.flatMap((g) => g.items);

export function CatalogPage() {
  const { section = "metrics", id } = useParams();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const rowLink = (to: string) => (e: { target: EventTarget }) => {
    if ((e.target as Element).closest("a, button, input, label, [role='checkbox']") || window.getSelection()?.toString()) return;
    navigate(to);
  };
  const [searchParams, setSearchParams] = useSearchParams();
  const roles = useRoles();
  const metrics = useMetrics();
  const domains = useDomains();
  const datasources = useDatasources();
  const catalogCounts = useCatalogCounts();
  const sectionNav = useRef<HTMLElement>(null);
  useEffect(() => {
    const nav = sectionNav.current;
    if (nav && nav.scrollWidth > nav.clientWidth) {
      nav.querySelector('[aria-current="page"]')?.scrollIntoView({ inline: "nearest", block: "nearest" });
    }
  }, [section, catalogCounts.data]);

  const [queries, setQueries] = useState<Record<string, string>>({});
  const [metricStatusFilter, setMetricStatusFilter] = useState("");
  const [metricDomainFilter, setMetricDomainFilter] = useState("");
  const [selectedMetricIds, setSelectedMetricIds] = useState<Set<string>>(() => new Set());
  const [batchDomainId, setBatchDomainId] = useState("");
  const [batchBusy, setBatchBusy] = useState(false);
  const [batchMsg, setBatchMsg] = useMessage();

  const [assetOffset, setAssetOffset] = useState(0);
  const [assetSourceFilter, setAssetSourceFilter] = useState("");
  const [assetDomainFilter, setAssetDomainFilter] = useState("");
  const [assetKindFilter, setAssetKindFilter] = useState("");
  const typed = useDebounced((queries.assets ?? "").trim());
  const assetTerm = Object.entries(KIND_LABEL).find(([, label]) => label === typed)?.[0] ?? typed;
  useEffect(() => setAssetOffset(0), [assetTerm, assetSourceFilter, assetDomainFilter]);
  const assets = useAssetSearch(
    {
      q: assetTerm || undefined,
      datasource_id: assetSourceFilter || undefined,
      domain_id: assetDomainFilter || undefined,
      limit: ASSET_PAGE + 1,
      offset: assetOffset,
    },
    section === "assets",
  );
  const [creating, setCreating] = useState(false);
  const [collapsed, setCollapsed] = useState<Set<string>>(() => new Set());
  const catalogSection = (ALL_SECTIONS.some((s) => s.key === section) ? section : "metrics") as Section;
  useRegisterHostContext({
    id: `catalog:${catalogSection}:${id ?? "list"}`,
    label: id ? `${catalogSection} · ${id}` : (ALL_SECTIONS.find((s) => s.key === catalogSection)?.label ?? catalogSection),
    subject: {
      kind: catalogSection === "assets" ? "asset" : catalogSection === "domains" ? "domain" : "metric",
      id: id ?? catalogSection,
      name: id ?? (ALL_SECTIONS.find((s) => s.key === catalogSection)?.label ?? catalogSection),
    },
    hostState: {
      page: "catalog",
      section: catalogSection,
      ...(id ? { entity_id: id } : {}),
      ...(queries[catalogSection]?.trim() ? { search: queries[catalogSection].trim() } : {}),
      ...(catalogSection === "metrics" && metricStatusFilter ? { status_filter: metricStatusFilter } : {}),
      ...(catalogSection === "metrics" && metricDomainFilter
        ? { domain_id: metricDomainFilter }
        : catalogSection === "assets" && assetDomainFilter
          ? { domain_id: assetDomainFilter }
          : {}),
      ...(catalogSection === "assets" && assetSourceFilter ? { datasource_id: assetSourceFilter } : {}),
      ...(selectedMetricIds.size ? { selected_metric_ids: [...selectedMetricIds] } : {}),
    },
    handlers: {
      stageBatchReview: (args) => {
        if (args.target_type !== "metric") return;
        const prevSelected = new Set(selectedMetricIds);
        setSelectedMetricIds(new Set(args.target_ids));
        return () => setSelectedMetricIds(prevSelected);
      },
    },
  });
  const toggleGroup = (key: string) => setCollapsed((prev) => {
    const next = new Set(prev);
    if (next.has(key)) next.delete(key);
    else next.add(key);
    return next;
  });
  const [creatingDomain, setCreatingDomain] = useState(false);
  const canCreateMetric = roles.has("steward") || roles.has("admin");
  const current = ALL_SECTIONS.find((item) => item.key === section);
  const query = queries[section] ?? "";
  const term = query.trim().toLocaleLowerCase();
  const matches = (...values: (string | null | undefined)[]) => !term || values.some((value) => value?.toLocaleLowerCase().includes(term));

  const metricList = (metrics.data ?? []).filter((m) => {
    if (!matches(m.name, m.code, ...m.aliases)) return false;
    if (metricDomainFilter && m.domain_id !== metricDomainFilter) return false;
    if (metricStatusFilter === "unit_missing") {
      return Boolean(m.versions[0] && !m.versions[0].unit);
    }
    if (metricStatusFilter && m.versions[0]?.status !== metricStatusFilter) return false;
    return true;
  });

  const domainNames = new Map((domains.data ?? []).map((d) => [d.id, d.name]));

  const rawAssetList = (assets.data ?? []).slice(0, ASSET_PAGE);
  const assetList = assetKindFilter ? rawAssetList.filter((a) => a.kind === assetKindFilter) : rawAssetList;
  const moreAssets = (assets.data?.length ?? 0) > ASSET_PAGE;
  const renderAssetPager = (compact?: boolean) => (
    <Pager
      offset={assetOffset}
      shown={rawAssetList.length}
      page={ASSET_PAGE}
      hasNext={moreAssets}
      compact={compact}
      ariaLabel={compact ? t("资产树分页") : undefined}
      busy={assets.isPlaceholderData || assets.isFetching}
      onChange={setAssetOffset}
    />
  );
  useEffect(() => {
    if (assets.isSuccess && !assets.isPlaceholderData && assetOffset > 0 && !assets.data.length) {
      setAssetOffset(Math.max(0, assetOffset - ASSET_PAGE));
    }
  }, [assets.isSuccess, assets.isPlaceholderData, assets.data, assetOffset]);

  const domainList = (domains.data ?? []).filter((d) => matches(d.name, d.code, d.description));
  const currentQuery = section === "assets" ? assets : section === "domains" ? domains : metrics;
  const filteredIds = section === "assets" ? assetList : section === "domains" ? domainList : metricList;
  const excluded = section === "assets"
    ? !!id && !!term && assets.isSuccess && !assetList.some((item) => item.id === id)
    : !!id && !!term && currentQuery.isSuccess && (currentQuery.data as { id: string }[]).some((item) => item.id === id)
      && !filteredIds.some((item) => item.id === id);
  const clearSearch = (
    <button type="button" className="av-btn av-btn--secondary av-btn--sm" onClick={() => setQueries({ ...queries, [section]: "" })}>
      {t("清除搜索")}
    </button>
  );
  const [importing, setImporting] = useState(false);
  const createMetric = canCreateMetric ? (
    <>
      <button type="button" className="av-btn av-btn--secondary" onClick={() => setImporting(true)}>
        <Icon name="upload" />{t("导入 Ossie")}
      </button>
      <button type="button" className="av-btn av-btn--primary" onClick={() => setCreating(true)}>
        <Icon name="plus" />{t("新建指标")}
      </button>
    </>
  ) : null;
  const createDomain = roles.has("admin") ? (
    <button type="button" className="av-btn av-btn--primary" onClick={() => setCreatingDomain(true)}>
      <Icon name="plus" />{t("新建业务域")}
    </button>
  ) : null;
  const closeMetric = () => {
    setCreating(false);
    if (searchParams.has("create")) {
      const next = new URLSearchParams(searchParams);
      next.delete("create");
      setSearchParams(next, { replace: true });
    }
  };

  const toggleMetricSelect = (metricId: string) => {
    setSelectedMetricIds((prev) => {
      const next = new Set(prev);
      if (next.has(metricId)) next.delete(metricId);
      else next.add(metricId);
      return next;
    });
  };

  const allMetricsSelected = metricList.length > 0 && metricList.every((m) => selectedMetricIds.has(m.id));
  const toggleAllMetrics = () => {
    if (allMetricsSelected) setSelectedMetricIds(new Set());
    else setSelectedMetricIds(new Set(metricList.map((m) => m.id)));
  };

  const runBatchMetrics = async (action: "submit" | "archive" | "assign_domain") => {
    const selected = (metrics.data ?? []).filter((m) => selectedMetricIds.has(m.id));
    if (!selected.length) return;
    if (action === "assign_domain" && !batchDomainId) {
      setBatchMsg({ ok: false, text: t("请先选择目标业务域") });
      return;
    }
    setBatchBusy(true);
    setBatchMsg(null);
    try {
      const body = action === "assign_domain"
        ? { action, metric_ids: selected.map((m) => m.id), domain_id: batchDomainId }
        : {
            action,
            version_ids: selected.map((m) => m.versions[0]?.id).filter((v): v is string => Boolean(v)),
            reason: action === "archive" ? t("批量归档") : undefined,
          };
      const res = await batchMetricsAction(body);
      setBatchMsg({
        ok: res.failed === 0,
        text: t("批量操作完成：成功 {{ok}}，失败 {{fail}}", { ok: res.succeeded, fail: res.failed }),
      });
      setSelectedMetricIds(new Set());
      void qc.invalidateQueries({ queryKey: ["metrics"] });
      void qc.invalidateQueries({ queryKey: ["governance-overview"] });
    } catch (e) {
      setBatchMsg({ ok: false, text: e instanceof Error ? e.message : t("操作失败") });
    } finally {
      setBatchBusy(false);
    }
  };

  const c = catalogCounts.data;
  const counts: Partial<Record<Section, number | undefined>> = {
    metrics: c?.metrics,
    assets: c?.assets,
    domains: c?.domains,
    joins: c?.join_paths,
  };
  const versionId = searchParams.get("version_id") ?? undefined;
  if (section === "metrics" && !id && versionId) {
    return (
      <QueryState query={metrics}>
        {(rows) => {
          const metric = rows.find((m) => m.versions.some((v) => v.id === versionId));
          return metric
            ? <Navigate replace to={`/catalog/metrics/${metric.id}?${new URLSearchParams({ version_id: versionId })}`} />
            : <Empty text={t("版本不存在")} action={<Link className="av-btn av-btn--secondary" to="/catalog/metrics">{t("返回指标目录")}</Link>} />;
        }}
      </QueryState>
    );
  }

  const hasRailList = section === "metrics" || section === "assets" || section === "domains";

  return (
    <div className="av-catalog av-catalog-page" data-section={section}>
      <section className="av-pane av-pane--rail av-catalog-page__rail" aria-label={t("目录导航")}>
        <header className="av-catalog-page__rail-header"><div className="av-catalog-page__rail-title">{t("目录")}</div></header>
        <nav ref={sectionNav} className="av-catalog-nav" aria-label={t("目录分类")}>
          {SECTION_GROUPS.map((group) => (
            <div key={group.key} className="av-gov-rail-group">
              <div className="av-gov-rail-label">{group.label}</div>
              {group.items.map((item) => (
                <Link key={item.key} to={`/catalog/${item.key}`} aria-current={section === item.key ? "page" : undefined}>
                  <Icon name={item.icon} />
                  <span>{item.label}</span>
                  {counts[item.key] !== undefined ? <Count n={counts[item.key]!} /> : null}
                </Link>
              ))}
            </div>
          ))}
        </nav>

        {current && hasRailList && id ? (
          <>
            <div className="av-catalog-page__search">
              <div className="av-search" role="search">
                <Icon name="search" />
                <input
                  aria-label={current.search}
                  placeholder={current.search}
                  value={query}
                  onChange={(e) => setQueries({ ...queries, [section]: e.target.value })}
                />
              </div>
            </div>
            {(id || !currentQuery.isSuccess || filteredIds.length > 0) && (
              <div className="av-pane__body av-catalog-page__objects">
                {section === "metrics" ? (
                  <QueryState
                    query={metrics}
                    compact
                    isEmpty={() => metricList.length === 0}
                    emptyText={term ? t("没有匹配指标") : t("暂无指标")}
                    emptyAction={term ? clearSearch : undefined}
                  >
                    {() => (
                      <nav className="av-tree" aria-label={t("指标对象")}>
                        {metricList.map((m) => {
                          const domainName = m.domain_id ? domainNames.get(m.domain_id) : undefined;
                          return (
                            <Link
                              key={m.id}
                              to={`/catalog/metrics/${m.id}`}
                              title={[`${m.name} (${m.code})`, domainName].filter(Boolean).join(" · ")}
                              className="av-tree__item av-gov-metric-rail-item"
                              aria-current={id === m.id ? "page" : undefined}
                            >
                              <Icon name="chart" small />
                              {m.domain_id && domainName ? <DomainDot id={m.domain_id} name={domainName} /> : null}
                              <span className="min-w-0 flex-1 flex flex-col">
                                <span className="truncate">{m.name}</span>
                                <span className="truncate font-code text-micro text-fg-tertiary">{m.code}</span>
                              </span>
                            </Link>
                          );
                        })}
                      </nav>
                    )}
                  </QueryState>
                ) : null}
                {section === "assets" ? (
                  <QueryState
                    query={assets}
                    compact
                    isEmpty={() => assetList.length === 0}
                    emptyText={term ? t("没有匹配资产") : t("暂无资产")}
                    emptyAction={term ? clearSearch : undefined}
                  >
                    {() => (
                      <>
                        <CatalogAssetTree key={`${id ?? "list"}:${term}:${assetOffset}`} assets={assetList} selectedId={id} searching={!!term} />
                        {renderAssetPager(true)}
                      </>
                    )}
                  </QueryState>
                ) : null}
                {section === "domains" ? (
                  <QueryState
                    query={domains}
                    compact
                    isEmpty={() => domainList.length === 0}
                    emptyText={term ? t("没有匹配业务域") : t("暂无业务域")}
                    emptyAction={term ? clearSearch : undefined}
                  >
                    {() => (
                      <nav className="av-tree" aria-label={t("业务域对象")}>
                        {domainList.map((d) => (
                          <Link key={d.id} to={`/catalog/domains/${d.id}`} className="av-tree__item" aria-current={id === d.id ? "page" : undefined}>
                            <DomainDot id={d.id} /><span>{d.name}</span>
                          </Link>
                        ))}
                      </nav>
                    )}
                  </QueryState>
                ) : null}
              </div>
            )}
          </>
        ) : null}
      </section>

      <section className="av-pane av-catalog-page__main" aria-label={id ? t("对象详情") : t("对象列表")}>
        <div key={section} className="avu-view-enter flex min-h-0 flex-1 flex-col">
        {excluded ? (
          <div className="av-catalog-page__filter-note" role="status">
            <Icon name="info" />
            <span>{t("当前对象不在搜索结果中")}</span>
            {clearSearch}
          </div>
        ) : null}

        {current && hasRailList && !id ? (
          <>
            <header className="av-catalog-page__list-header">
              <h1>{current.label}</h1>
              <div className="av-actions">{section === "metrics" ? createMetric : section === "domains" ? createDomain : null}</div>
            </header>
            <div className="av-pane__body">
              {section === "metrics" ? (
                <>
                  <FilterBar
                    size="sm"
                    className="border-b border-line-subtle px-6 py-3"
                    search={{
                      value: query,
                      onChange: (v) => setQueries({ ...queries, [section]: v }),
                      placeholder: current.search,
                    }}
                  >
                    <Select
                      size="sm"
                      aria-label={t("按业务域筛选")}
                      value={metricDomainFilter || "__all__"}
                      onValueChange={(v) => setMetricDomainFilter(v === "__all__" ? "" : v)}
                      options={[
                        { value: "__all__", label: t("全部业务域") },
                        ...(domains.data ?? []).map((d) => ({ value: d.id, label: d.name })),
                      ]}
                    />
                    <Select
                      size="sm"
                      aria-label={t("按状态筛选")}
                      value={metricStatusFilter || "__all__"}
                      onValueChange={(v) => setMetricStatusFilter(v === "__all__" ? "" : v)}
                      options={[
                        { value: "__all__", label: t("全部状态") },
                        { value: "published", label: t("已发布") },
                        { value: "pending_review", label: t("待复核") },
                        { value: "affected", label: t("受影响") },
                        { value: "draft", label: t("草稿") },
                        { value: "unit_missing", label: t("单位待补") },
                      ]}
                    />
                  </FilterBar>
                  <Banner message={batchMsg} />
                  {canCreateMetric && selectedMetricIds.size > 0 ? (
                    <div className="av-gov-batch-bar mx-6 my-3">
                      <span className="text-caption-strong text-fg">
                        {t("已选 {{count}} 项", { count: selectedMetricIds.size })}
                      </span>
                      <div className="flex flex-wrap items-center gap-2">
                        <Button size="sm" variant="secondary" disabled={batchBusy} onClick={() => void runBatchMetrics("submit")}>
                          {t("批量提交复核")}
                        </Button>
                        <Button size="sm" variant="secondary" disabled={batchBusy} onClick={() => void runBatchMetrics("archive")}>
                          {t("批量归档")}
                        </Button>
                        <Select
                          size="sm"
                          aria-label={t("目标业务域")}
                          value={batchDomainId}
                          onValueChange={setBatchDomainId}
                          placeholder={t("移至业务域")}
                          options={(domains.data ?? []).map((d) => ({ value: d.id, label: d.name }))}
                        />
                        <Button size="sm" variant="primary" disabled={batchBusy || !batchDomainId} onClick={() => void runBatchMetrics("assign_domain")}>
                          {t("调整业务域")}
                        </Button>
                        <Button size="sm" variant="ghost" onClick={() => setSelectedMetricIds(new Set())}>
                          {t("取消")}
                        </Button>
                      </div>
                    </div>
                  ) : null}
                  <QueryState
                    query={metrics}
                    isEmpty={() => metricList.length === 0}
                    emptyIcon="chart"
                    emptyText={term ? t("没有匹配指标") : t("暂无指标")}
                    emptyAction={term ? clearSearch : createMetric}
                  >
                    {() => (
                      <MetricsTableBody
                        metricList={metricList}
                        canCreateMetric={canCreateMetric}
                        allMetricsSelected={allMetricsSelected}
                        selectedMetricIds={selectedMetricIds}
                        domainNames={domainNames}
                        toggleAllMetrics={toggleAllMetrics}
                        toggleMetricSelect={toggleMetricSelect}
                        rowLink={rowLink}
                      />
                    )}
                  </QueryState>
                </>
              ) : null}

              {section === "assets" ? (
                <>
                  <FilterBar
                    size="sm"
                    className="border-b border-line-subtle px-6 py-3"
                    search={{
                      value: query,
                      onChange: (v) => setQueries({ ...queries, [section]: v }),
                      placeholder: current.search,
                    }}
                  >
                    <Select
                      size="sm"
                      aria-label={t("数据源")}
                      value={assetSourceFilter || "__all__"}
                      onValueChange={(v) => setAssetSourceFilter(v === "__all__" ? "" : v)}
                      options={[
                        { value: "__all__", label: t("全部数据源") },
                        ...(datasources.data ?? []).map((ds) => ({ value: ds.id, label: ds.name })),
                      ]}
                    />
                    <Select
                      size="sm"
                      aria-label={t("业务域")}
                      value={assetDomainFilter || "__all__"}
                      onValueChange={(v) => setAssetDomainFilter(v === "__all__" ? "" : v)}
                      options={[
                        { value: "__all__", label: t("全部业务域") },
                        ...(domains.data ?? []).map((d) => ({ value: d.id, label: d.name })),
                      ]}
                    />
                    <Select
                      size="sm"
                      aria-label={t("类型")}
                      value={assetKindFilter || "__all__"}
                      onValueChange={(v) => setAssetKindFilter(v === "__all__" ? "" : v)}
                      options={[
                        { value: "__all__", label: t("全部类型") },
                        ...Object.entries(KIND_LABEL).map(([k, label]) => ({ value: k, label })),
                      ]}
                    />
                    <Link className="av-btn av-btn--ghost av-btn--sm ml-auto" to="/catalog/health">
                      <Icon name="activity" small />{t("血缘体检")}
                    </Link>
                  </FilterBar>
                  <QueryState
                    query={assets}
                    isEmpty={() => assetList.length === 0}
                    emptyIcon="db"
                    emptyText={term ? t("没有匹配资产") : t("暂无资产")}
                    emptyAction={term ? clearSearch : <Link className="av-btn av-btn--secondary" to="/settings/datasources">{t("查看数据源")}</Link>}
                  >
                    {() => (
                      <>
                        <div className="av-table-wrap">
                          <table className="av-table av-catalog-table">
                            <thead>
                              <tr>
                                <th>{t("资产")}</th>
                                <th>{t("类型")}</th>
                                <th>{t("业务域")}</th>
                                <th>{t("状态")}</th>
                              </tr>
                            </thead>
                            <tbody>
                              {[...groupBySource(assetList)].map(([sourceId, rows]) => {
                                const open = !collapsed.has(sourceId);
                                return [
                                  <tr key={`g-${sourceId}`} className="av-group-row" onClick={() => toggleGroup(sourceId)}>
                                    <td colSpan={4}>
                                      <button
                                        type="button"
                                        className="av-group-row__toggle"
                                        aria-expanded={open}
                                        onClick={(e) => { e.stopPropagation(); toggleGroup(sourceId); }}
                                      >
                                        <Icon name="chevron" small />
                                        <Icon name="db" small />
                                        {rows[0].datasource.name}
                                        <span className="av-count">{rows.length}</span>
                                      </button>
                                    </td>
                                  </tr>,
                                  ...(open ? rows.map((a) => (
                                    <tr key={a.id} className="is-link" onClick={rowLink(`/catalog/assets/${a.id}`)}>
                                      <td>
                                        <span className="av-cell">
                                          <Tile icon={a.kind === "view" || a.kind === "materialized_view" ? "view" : "table"} tone="collect" />
                                          <span className="av-cell__text">
                                            <Link to={`/catalog/assets/${a.id}`}>{a.qualified.split(".").pop()}</Link>
                                            <span>{a.qualified}</span>
                                          </span>
                                        </span>
                                      </td>
                                      <td>{KIND_LABEL[a.kind] ?? a.kind}</td>
                                      <td>
                                        {a.domain_id && domainNames.has(a.domain_id)
                                          ? <Badge tone="neutral" variant="soft"><DomainDot id={a.domain_id} /> {domainNames.get(a.domain_id)}</Badge>
                                          : <span className="text-fg-tertiary">—</span>}
                                      </td>
                                      <td><Status value={a.status} /></td>
                                    </tr>
                                  )) : []),
                                ];
                              })}
                            </tbody>
                          </table>
                        </div>
                        {renderAssetPager()}
                      </>
                    )}
                  </QueryState>
                </>
              ) : null}

              {section === "domains" ? (
                <>
                  <FilterBar
                    size="sm"
                    className="border-b border-line-subtle px-6 py-3"
                    search={{
                      value: query,
                      onChange: (v) => setQueries({ ...queries, [section]: v }),
                      placeholder: current.search,
                    }}
                  />
                  <QueryState
                    query={domains}
                    isEmpty={() => domainList.length === 0}
                    emptyIcon="users"
                    emptyText={term ? t("没有匹配业务域") : t("暂无业务域")}
                    emptyAction={term ? clearSearch : createDomain}
                  >
                    {() => (
                      <DomainsTableBody
                        domainList={domainList}
                        metrics={metrics.data ?? []}
                        rowLink={rowLink}
                      />
                    )}
                  </QueryState>
                </>
              ) : null}
            </div>
          </>
        ) : null}

        {section === "overview" ? <GovernanceOverview /> : null}
        {section === "health" ? <GlobalHealthView /> : null}
        {section === "interchange" ? <OssieCenter /> : null}
        {section === "metrics" && id ? <MetricDetail key={id} metricId={id} /> : null}
        {section === "assets" && id ? <AssetDetail key={id} assetId={id} /> : null}
        {section === "domains" && id ? <DomainDetail key={id} domainId={id} /> : null}
        {section === "joins" ? <JoinPaths /> : null}
        {section === "queries" ? <VerifiedQueries /> : null}
        {!current ? (
          <Empty text={t("目录分类不存在")} action={<Link className="av-btn av-btn--secondary" to="/catalog/overview">{t("治理总览")}</Link>} />
        ) : null}
        </div>
      </section>

      {creatingDomain && roles.has("admin") ? (
        <NewDomain onClose={() => setCreatingDomain(false)} onCreated={(did) => { setCreatingDomain(false); navigate(`/catalog/domains/${did}`); }} />
      ) : null}
      {(creating || (section === "metrics" && searchParams.get("create") === "1")) && canCreateMetric ? (
        <NewMetric onClose={closeMetric} onCreated={(mid) => { closeMetric(); navigate(`/catalog/metrics/${mid}`); }} />
      ) : null}
      {importing && canCreateMetric ? <OssieImportDrawer onClose={() => setImporting(false)} /> : null}
    </div>
  );
}

function groupBySource(assets: Asset[]): Map<string, Asset[]> {
  const groups = new Map<string, Asset[]>();
  for (const a of assets) groups.set(a.datasource.id, [...(groups.get(a.datasource.id) ?? []), a]);
  return groups;
}

function CatalogAssetTree({ assets, selectedId, searching }: { assets: Asset[]; selectedId?: string; searching: boolean }) {
  const sources = new Map<string, { name: string; catalogs: Map<string, Map<string, Asset[]>> }>();
  for (const asset of assets) {
    const parts = asset.qualified.split(".");
    const catalog = parts.length > 2 ? parts.slice(0, -2).join(".") : t("默认 Catalog");
    const schema = parts.length > 1 ? parts.at(-2)! : t("默认 Schema");
    const source = sources.get(asset.datasource.id) ?? { name: asset.datasource.name, catalogs: new Map<string, Map<string, Asset[]>>() };
    const schemas = source.catalogs.get(catalog) ?? new Map<string, Asset[]>();
    schemas.set(schema, [...(schemas.get(schema) ?? []), asset]);
    source.catalogs.set(catalog, schemas);
    sources.set(asset.datasource.id, source);
  }
  const containsSelected = (items: Asset[]) => searching || items.some((a) => a.id === selectedId);
  return (
    <nav className="av-catalog-asset-tree" aria-label={t("资产对象")}>
      {[...sources].map(([sourceId, source]) => {
        const sourceAssets = [...source.catalogs.values()].flatMap((schemas) => [...schemas.values()].flat());
        return (
          <details key={sourceId} className="av-disclosure" open={containsSelected(sourceAssets)}>
            <summary><Icon name="db" small /><span>{source.name}</span><Count n={sourceAssets.length} /></summary>
            {[...source.catalogs].map(([catalog, schemas]) => (
              <details key={catalog} className="av-disclosure" open={containsSelected([...schemas.values()].flat())}>
                <summary><span>{catalog}</span></summary>
                {[...schemas].map(([schema, items]) => (
                  <details key={schema} className="av-disclosure" open={containsSelected(items)}>
                    <summary><span>{schema}</span><Count n={items.length} /></summary>
                    {items.map((a) => (
                      <Link
                        key={a.id}
                        to={`/catalog/assets/${a.id}`}
                        className="av-tree__item"
                        title={a.qualified}
                        aria-current={selectedId === a.id ? "page" : undefined}
                      >
                        <Icon name={a.kind === "view" ? "view" : "table"} small />
                        <span className="av-mono">{a.qualified.split(".").pop()}</span>
                      </Link>
                    ))}
                  </details>
                ))}
              </details>
            ))}
          </details>
        );
      })}
    </nav>
  );
}

function MetricsTableBody({
  metricList,
  canCreateMetric,
  allMetricsSelected,
  selectedMetricIds,
  domainNames,
  toggleAllMetrics,
  toggleMetricSelect,
  rowLink,
}: {
  metricList: Metric[];
  canCreateMetric: boolean;
  allMetricsSelected: boolean;
  selectedMetricIds: Set<string>;
  domainNames: Map<string, string>;
  toggleAllMetrics: () => void;
  toggleMetricSelect: (id: string) => void;
  rowLink: (to: string) => (e: { target: EventTarget }) => void;
}) {
  const scrollRef = useRef<HTMLDivElement>(null);
  const virtualize = metricList.length > 60;
  const colSpan = canCreateMetric ? 6 : 5;
  const virtualizer = useVirtualizer({
    count: virtualize ? metricList.length : 0,
    getScrollElement: () => scrollRef.current,
    estimateSize: () => 56,
    overscan: 8,
  });

  const renderRow = (m: Metric) => (
    <tr key={m.id} className="is-link" onClick={rowLink(`/catalog/metrics/${m.id}`)}>
      {canCreateMetric ? (
        <td>
          <Checkbox
            aria-label={m.name}
            checked={selectedMetricIds.has(m.id)}
            onCheckedChange={() => toggleMetricSelect(m.id)}
          />
        </td>
      ) : null}
      <td>
        <span className="av-cell">
          <Tile icon="chart" tone="catalog" />
          <span className="av-cell__text">
            <span>
              <Link to={`/catalog/metrics/${m.id}`}>{m.name}</Link>
            </span>
            <span>{m.code}</span>
          </span>
        </span>
      </td>
      <td>
        {m.domain_id && domainNames.has(m.domain_id)
          ? <Link className="av-tag" to={`/catalog/domains/${m.domain_id}`}><DomainDot id={m.domain_id} /> {domainNames.get(m.domain_id)}</Link>
          : "—"}
      </td>
      <td>
        {m.versions[0]?.unit ? (
          <span className="text-body-compact text-fg-secondary">
            {m.versions[0].unit}
            {typeof m.versions[0].unit_scale === "number" && m.versions[0].unit_scale !== 1 ? (
              <span className="av-tag av-mono ml-1">×{m.versions[0].unit_scale}</span>
            ) : null}
          </span>
        ) : m.versions[0] ? (
          <Pill tone="warn" title={t("口径没有单位：报告里的数字不带单位，请在新版本中补上")}>{t("单位待补")}</Pill>
        ) : (
          <span className="text-fg-tertiary">—</span>
        )}
      </td>
      <td className="av-metric-list__status"><Status value={m.versions[0]?.status} /></td>
      <td>
        <span className="av-metric-list__owner-label" aria-hidden="true">{t("负责人")} </span>
        {m.owner.display_name}
      </td>
    </tr>
  );

  const virtualItems = virtualizer.getVirtualItems();
  const topPad = virtualize && virtualItems.length > 0 ? virtualItems[0].start : 0;
  const bottomPad = virtualize && virtualItems.length > 0
    ? Math.max(0, virtualizer.getTotalSize() - virtualItems[virtualItems.length - 1].end)
    : 0;

  return (
    <div ref={scrollRef} className={virtualize ? "av-table-wrap max-h-[68vh] overflow-y-auto" : "av-table-wrap"}>
      <table className="av-table av-catalog-table av-metric-list">
        <thead>
          <tr>
            {canCreateMetric ? (
              <th className="w-8">
                <Checkbox
                  aria-label={t("全选")}
                  checked={allMetricsSelected}
                  onCheckedChange={toggleAllMetrics}
                />
              </th>
            ) : null}
            <th>{t("指标")}</th>
            <th>{t("业务域")}</th>
            <th>{t("单位")}</th>
            <th>{t("状态")}</th>
            <th>{t("负责人")}</th>
          </tr>
        </thead>
        <tbody>
          {virtualize ? (
            <>
              {topPad > 0 ? <tr aria-hidden><td colSpan={colSpan} style={{ height: topPad, padding: 0, border: 0 }} /></tr> : null}
              {virtualItems.map((vi) => renderRow(metricList[vi.index]))}
              {bottomPad > 0 ? <tr aria-hidden><td colSpan={colSpan} style={{ height: bottomPad, padding: 0, border: 0 }} /></tr> : null}
            </>
          ) : metricList.map(renderRow)}
        </tbody>
      </table>
    </div>
  );
}

function DomainsTableBody({
  domainList,
  metrics,
  rowLink,
}: {
  domainList: Domain[];
  metrics: Metric[];
  rowLink: (to: string) => (e: { target: EventTarget }) => void;
}) {
  const overview = useGovernanceOverview();
  const users = useUsers();
  const countsByDomain = new Map(
    (overview.data?.domains ?? []).map((dom) => [dom.id, { assets: dom.asset_count, metrics: dom.metric_count }]),
  );
  const metricFallback = new Map<string, number>();
  for (const m of metrics) {
    if (m.domain_id) metricFallback.set(m.domain_id, (metricFallback.get(m.domain_id) ?? 0) + 1);
  }
  const ownerNameOf = (d: Domain) =>
    d.members.find((m) => m.user_id === d.owner_id)?.display_name
    ?? users.data?.find((u) => u.id === d.owner_id)?.display_name
    ?? null;

  return (
    <div className="av-table-wrap">
      <table className="av-table av-catalog-table">
        <thead>
          <tr>
            <th>{t("业务域")}</th>
            <th>{t("说明")}</th>
            <th>{t("负责人")}</th>
            <th className="num">{t("资产")}</th>
            <th className="num">{t("指标")}</th>
            <th className="num">{t("成员")}</th>
          </tr>
        </thead>
        <tbody>
          {domainList.map((d) => {
            const stat = countsByDomain.get(d.id);
            const owner = ownerNameOf(d);
            return (
              <tr key={d.id} className="is-link" onClick={rowLink(`/catalog/domains/${d.id}`)}>
                <td>
                  <span className="av-cell">
                    <Tile icon="users" tone="ask" />
                    <span className="av-cell__text">
                      <Link to={`/catalog/domains/${d.id}`}><DomainDot id={d.id} /> {d.name}</Link>
                      <span>{d.code}</span>
                    </span>
                  </span>
                </td>
                <td>{d.description || "—"}</td>
                <td>
                  {owner ? (
                    <span className="inline-flex items-center gap-1.5">
                      <span className="av-avatar size-5 text-micro" aria-hidden>{owner.slice(0, 1)}</span>
                      <span>{owner}</span>
                    </span>
                  ) : <span className="text-fg-tertiary">—</span>}
                </td>
                <td className="num">{stat ? stat.assets : "—"}</td>
                <td className="num">{stat ? stat.metrics : (metricFallback.get(d.id) ?? 0)}</td>
                <td className="num">{d.members.length}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

export { SWATCHES };
