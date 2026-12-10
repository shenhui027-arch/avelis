// 目录入口展示对象列表；只有明确的 URL id 才进入对象详情。
import { useEffect, useRef, useState } from "react";
import { Link, Navigate, useNavigate, useParams, useSearchParams } from "react-router";

import { useAssetSearch, useCatalogCounts, useDomains, useMetrics, type Asset } from "../../api/hooks";
import { useDebounced } from "../../components/AssetPicker";
import { Count, DomainDot, Empty, Icon, KIND_LABEL, Pager, Pill, QueryState, SWATCHES, Status, Tile } from "../../components/ui";
import { useRoles } from "../../layout/Shell";
import { AssetDetail } from "./AssetDetail";
import { DomainDetail, NewDomain } from "./DomainDetail";
import { JoinPaths } from "./JoinPaths";
import { MetricDetail, NewMetric } from "./MetricDetail";
import { OssieImportDrawer } from "./OssieInterchange";
import { VerifiedQueries } from "./VerifiedQueries";
import { t } from "../../i18n";

const ASSET_PAGE = 100;

// 导航与列表标题用 list 语境（英文复数），单值字段名用不带语境的单数
const SECTIONS = [
  { key: "metrics", label: t("指标", { context: "list" }), search: t("搜索指标"), icon: "chart" },
  { key: "assets", label: t("资产", { context: "list" }), search: t("搜索资产"), icon: "db" },
  { key: "domains", label: t("业务域", { context: "list" }), search: t("搜索业务域"), icon: "users" },
  { key: "joins", label: t("关联路径"), search: t("搜索关联路径"), icon: "link" },
  { key: "queries", label: t("标准查询", { context: "list" }), search: t("搜索标准查询"), icon: "check" },
] as const;
type Section = typeof SECTIONS[number]["key"];

export function CatalogPage() {
  const { section = "metrics", id } = useParams();
  const navigate = useNavigate();
  // 整行可点：名称仍是链接（键盘与读屏走它），点行其余位置也进详情；选中文字时不跳转
  const rowLink = (to: string) => (e: { target: EventTarget }) => {
    if ((e.target as Element).closest("a, button") || window.getSelection()?.toString()) return;
    navigate(to);
  };
  const [searchParams, setSearchParams] = useSearchParams();
  const roles = useRoles();
  const metrics = useMetrics();
  const domains = useDomains();
  const catalogCounts = useCatalogCounts();
  const sectionNav = useRef<HTMLElement>(null);
  useEffect(() => {
    const nav = sectionNav.current;
    if (nav && nav.scrollWidth > nav.clientWidth) {
      nav.querySelector('[aria-current="page"]')?.scrollIntoView({ inline: "nearest", block: "nearest" });
    }
  }, [section, catalogCounts.data]);
  const [queries, setQueries] = useState<Record<string, string>>({});
  // 资产随数据规模增长：按服务端搜索与分页取当前一页（多取一条判断有无下一页），不整表加载
  const [assetOffset, setAssetOffset] = useState(0);
  // 输入的是资产类型名（如“视图”）时按类型代码查；其余按限定名与数据源名称搜索
  const typed = useDebounced((queries.assets ?? "").trim());
  const assetTerm = Object.entries(KIND_LABEL).find(([, label]) => label === typed)?.[0] ?? typed;
  useEffect(() => setAssetOffset(0), [assetTerm]);
  const assets = useAssetSearch({ q: assetTerm || undefined, limit: ASSET_PAGE + 1, offset: assetOffset }, section === "assets");
  const [creating, setCreating] = useState(false);
  // 资产表按数据源分组，组可以收起（默认全部展开）
  const [collapsed, setCollapsed] = useState<Set<string>>(() => new Set());
  const toggleGroup = (key: string) => setCollapsed((prev) => { const next = new Set(prev); if (next.has(key)) next.delete(key); else next.add(key); return next; });
  const [creatingDomain, setCreatingDomain] = useState(false);
  const canCreateMetric = roles.has("steward") || roles.has("admin");
  const current = SECTIONS.find((item) => item.key === section);
  const query = queries[section] ?? "";
  const term = query.trim().toLocaleLowerCase();
  const matches = (...values: (string | null | undefined)[]) => !term || values.some((value) => value?.toLocaleLowerCase().includes(term));
  const metricList = (metrics.data ?? []).filter((m) => matches(m.name, m.code, ...m.aliases));
  // 业务域色点与全量重名指标集合：搜索只命中一个同名指标时也保留编码区分
  const domainNames = new Map((domains.data ?? []).map((d) => [d.id, d.name]));
  const metricNameCounts = new Map<string, number>();
  for (const m of metrics.data ?? []) metricNameCounts.set(m.name, (metricNameCounts.get(m.name) ?? 0) + 1);
  const dupNames = new Set([...metricNameCounts].filter(([, n]) => n > 1).map(([name]) => name));
  const assetList = (assets.data ?? []).slice(0, ASSET_PAGE);
  const moreAssets = (assets.data?.length ?? 0) > ASSET_PAGE;
  const renderAssetPager = (compact?: boolean) => <Pager offset={assetOffset} shown={assetList.length} page={ASSET_PAGE} hasNext={moreAssets}
    compact={compact} ariaLabel={compact ? t("资产树分页") : undefined} busy={assets.isPlaceholderData || assets.isFetching} onChange={setAssetOffset} />;
  // 翻到空页（例如数据在两次请求之间减少）时退回上一页，不停在没有翻页按钮的空状态
  useEffect(() => {
    if (assets.isSuccess && !assets.isPlaceholderData && assetOffset > 0 && !assets.data.length) setAssetOffset(Math.max(0, assetOffset - ASSET_PAGE));
  }, [assets.isSuccess, assets.isPlaceholderData, assets.data, assetOffset]);
  const domainList = (domains.data ?? []).filter((d) => matches(d.name, d.code, d.description));
  const currentQuery = section === "assets" ? assets : section === "domains" ? domains : metrics;
  const filteredIds = section === "assets" ? assetList : section === "domains" ? domainList : metricList;
  const excluded = section === "assets"
    ? !!id && !!term && assets.isSuccess && !assetList.some((item) => item.id === id)
    : !!id && !!term && currentQuery.isSuccess && currentQuery.data.some((item: { id: string }) => item.id === id)
      && !filteredIds.some((item) => item.id === id);
  const clearSearch = <button type="button" className="av-btn av-btn--secondary av-btn--sm" onClick={() => setQueries({ ...queries, [section]: "" })}>{t("清除搜索")}</button>;
  const [importing, setImporting] = useState(false);
  const createMetric = canCreateMetric ? <>
    <button type="button" className="av-btn av-btn--secondary" onClick={() => setImporting(true)}><Icon name="upload" />{t("导入 Ossie")}</button>
    <button type="button" className="av-btn av-btn--primary" onClick={() => setCreating(true)}><Icon name="plus" />{t("新建指标")}</button></> : null;
  const createDomain = roles.has("admin") ? <button type="button" className="av-btn av-btn--primary" onClick={() => setCreatingDomain(true)}><Icon name="plus" />{t("新建业务域")}</button> : null;
  const closeMetric = () => {
    setCreating(false);
    if (searchParams.has("create")) {
      const next = new URLSearchParams(searchParams);
      next.delete("create");
      setSearchParams(next, { replace: true });
    }
  };
  const c = catalogCounts.data;
  const counts: Record<Section, number | undefined> = { metrics: c?.metrics, assets: c?.assets, domains: c?.domains, joins: c?.join_paths, queries: undefined };
  const versionId = searchParams.get("version_id") ?? undefined;
  if (section === "metrics" && !id && versionId) {
    return <QueryState query={metrics}>{(rows) => {
      const metric = rows.find((m) => m.versions.some((v) => v.id === versionId));
      return metric ? <Navigate replace to={`/catalog/metrics/${metric.id}?${new URLSearchParams({ version_id: versionId })}`} />
        : <Empty text={t("版本不存在")} action={<Link className="av-btn av-btn--secondary" to="/catalog/metrics">{t("返回指标目录")}</Link>} />;
    }}</QueryState>;
  }

  return (
    <div className="av-catalog av-catalog-page" data-section={section}>
      <section className="av-pane av-pane--rail av-catalog-page__rail" aria-label={t("目录导航")}>
        <header className="av-catalog-page__rail-header"><h1>{t("目录")}</h1></header>
        <nav ref={sectionNav} className="av-catalog-nav" aria-label={t("目录分类")}>
          {SECTIONS.map((item) => <Link key={item.key} to={`/catalog/${item.key}`} aria-current={section === item.key ? "page" : undefined}>
            <Icon name={item.icon} /><span>{item.label}</span>{counts[item.key] !== undefined ? <Count n={counts[item.key]!} /> : null}
          </Link>)}
        </nav>
        {current && section !== "joins" && section !== "queries" ? <>
          <div className="av-catalog-page__search">
            <div className="av-search" role="search"><Icon name="search" />
              <input aria-label={current.search} placeholder={current.search} value={query}
                onChange={(e) => setQueries({ ...queries, [section]: e.target.value })} />
            </div>
          </div>
          {(id || !currentQuery.isSuccess || filteredIds.length > 0) && <div className="av-pane__body av-catalog-page__objects">
            {section === "metrics" ? <QueryState query={metrics} compact isEmpty={() => metricList.length === 0}
              emptyText={term ? t("没有匹配指标") : t("暂无指标")} emptyAction={term ? clearSearch : undefined}>
              {() => <nav className="av-tree" aria-label={t("指标对象")}>{metricList.map((m) => {
                const domainName = m.domain_id ? domainNames.get(m.domain_id) : undefined;
                return <Link key={m.id} to={`/catalog/metrics/${m.id}`} title={[`${m.name} (${m.code})`, domainName].filter(Boolean).join(" · ")}
                  className="av-tree__item" aria-current={id === m.id ? "page" : undefined}>
                  <Icon name="chart" small />
                  {m.domain_id && domainName ? <DomainDot id={m.domain_id} name={domainName} /> : null}
                  <span>{m.name}</span>
                  {dupNames.has(m.name) ? <span className="av-tag av-mono">{m.code}</span> : null}
                </Link>;
              })}</nav>}
            </QueryState> : null}
            {section === "assets" ? <QueryState query={assets} compact isEmpty={() => assetList.length === 0}
              emptyText={term ? t("没有匹配资产") : t("暂无资产")} emptyAction={term ? clearSearch : undefined}>
              {() => <><CatalogAssetTree key={`${id ?? "list"}:${term}:${assetOffset}`} assets={assetList} selectedId={id} searching={!!term} />{renderAssetPager(true)}</>}
            </QueryState> : null}
            {section === "domains" ? <QueryState query={domains} compact isEmpty={() => domainList.length === 0}
              emptyText={term ? t("没有匹配业务域") : t("暂无业务域")} emptyAction={term ? clearSearch : undefined}>
              {() => <nav className="av-tree" aria-label={t("业务域对象")}>{domainList.map((d) => <Link key={d.id} to={`/catalog/domains/${d.id}`}
                className="av-tree__item" aria-current={id === d.id ? "page" : undefined}>
                <DomainDot id={d.id} /><span>{d.name}</span></Link>)}</nav>}
            </QueryState> : null}
          </div>}
        </> : null}
      </section>
      <section className="av-pane av-panel av-catalog-page__main" aria-label={id ? t("对象详情") : t("对象列表")}>
        {excluded ? <div className="av-catalog-page__filter-note" role="status"><Icon name="info" /><span>{t("当前对象不在搜索结果中")}</span>{clearSearch}</div> : null}
        {current && section !== "joins" && section !== "queries" && !id ? <>
          <header className="av-catalog-page__list-header"><h1>{current.label}</h1>
            <div className="av-actions">{section === "metrics" ? createMetric : section === "domains" ? createDomain : null}</div>
          </header>
          <div className="av-pane__body">
            {section === "metrics" ? <QueryState query={metrics} isEmpty={() => metricList.length === 0}
              emptyText={term ? t("没有匹配指标") : t("暂无指标")} emptyAction={term ? clearSearch : createMetric}>
              {() => <div className="av-table-wrap"><table className="av-table av-catalog-table av-metric-list"><thead><tr><th>{t("指标")}</th><th>{t("业务域")}</th><th>{t("状态")}</th><th>{t("负责人")}</th></tr></thead>
                <tbody>{metricList.map((m) => <tr key={m.id} className="is-link" onClick={rowLink(`/catalog/metrics/${m.id}`)}><td><span className="av-cell"><Tile icon="chart" tone="catalog" />
                  <span className="av-cell__text"><span><Link to={`/catalog/metrics/${m.id}`}>{m.name}</Link>
                  {m.versions[0] && !m.versions[0].unit ? <> <Pill tone="warn" title={t("口径没有单位：报告里的数字不带单位，请在新版本中补上")}>{t("单位待补")}</Pill></> : null}</span><span>{m.code}</span></span></span></td>
                  <td>{m.domain_id && domainNames.has(m.domain_id)
                    ? <Link className="av-tag" to={`/catalog/domains/${m.domain_id}`}><DomainDot id={m.domain_id} /> {domainNames.get(m.domain_id)}</Link>
                    : "—"}</td>
                  <td className="av-metric-list__status"><Status value={m.versions[0]?.status} /></td><td><span className="av-metric-list__owner-label" aria-hidden="true">{t("负责人")} </span>{m.owner.display_name}</td></tr>)}</tbody></table></div>}
            </QueryState> : null}
            {section === "assets" ? <QueryState query={assets} isEmpty={() => assetList.length === 0}
              emptyText={term ? t("没有匹配资产") : t("暂无资产")} emptyAction={term ? clearSearch : <Link className="av-btn av-btn--secondary" to="/settings/datasources">{t("查看数据源")}</Link>}>
              {() => <><div className="av-table-wrap"><table className="av-table av-catalog-table"><thead><tr><th>{t("资产")}</th><th>{t("类型")}</th><th>{t("状态")}</th></tr></thead>
                <tbody>{[...groupBySource(assetList)].map(([sourceId, rows]) => {
                  const open = !collapsed.has(sourceId);
                  return [<tr key={`g-${sourceId}`} className="av-group-row" onClick={() => toggleGroup(sourceId)}><td colSpan={3}>
                    <button type="button" className="av-group-row__toggle" aria-expanded={open} onClick={(e) => { e.stopPropagation(); toggleGroup(sourceId); }}>
                      <Icon name="chevron" small /><Icon name="db" small />{rows[0].datasource.name}<span className="av-count">{rows.length}</span></button></td></tr>,
                  ...(open ? rows.map((a) => <tr key={a.id} className="is-link" onClick={rowLink(`/catalog/assets/${a.id}`)}><td><span className="av-cell"><Tile icon={a.kind === "view" || a.kind === "materialized_view" ? "view" : "table"} tone="collect" />
                    <span className="av-cell__text"><Link to={`/catalog/assets/${a.id}`}>{a.qualified.split(".").pop()}</Link><span>{a.qualified}{a.domain_id && domainNames.has(a.domain_id) ? <> · <DomainDot id={a.domain_id} /> {domainNames.get(a.domain_id)}</> : null}</span></span></span></td>
                    <td>{KIND_LABEL[a.kind] ?? a.kind}</td><td><Status value={a.status} /></td></tr>) : [])];
                })}</tbody></table></div>{renderAssetPager()}</>}
            </QueryState> : null}
            {section === "domains" ? <QueryState query={domains} isEmpty={() => domainList.length === 0}
              emptyText={term ? t("没有匹配业务域") : t("暂无业务域")} emptyAction={term ? clearSearch : createDomain}>
              {() => <div className="av-table-wrap"><table className="av-table av-catalog-table"><thead><tr><th>{t("业务域")}</th><th>{t("说明")}</th><th>{t("成员")}</th></tr></thead>
                <tbody>{domainList.map((d) => <tr key={d.id} className="is-link" onClick={rowLink(`/catalog/domains/${d.id}`)}><td><span className="av-cell"><Tile icon="users" tone="ask" />
                  <span className="av-cell__text"><Link to={`/catalog/domains/${d.id}`}><DomainDot id={d.id} /> {d.name}</Link><span>{d.code}</span></span></span></td><td>{d.description || "—"}</td>
                  <td className="num">{d.members.length}</td></tr>)}</tbody></table></div>}
            </QueryState> : null}
          </div>
        </> : null}
        {section === "metrics" && id ? <MetricDetail key={id} metricId={id} /> : null}
        {section === "assets" && id ? <AssetDetail key={id} assetId={id} /> : null}
        {section === "domains" && id ? <DomainDetail key={id} domainId={id} /> : null}
        {section === "joins" ? <JoinPaths /> : null}
        {section === "queries" ? <VerifiedQueries /> : null}
        {!current ? <Empty text={t("目录分类不存在")} action={<Link className="av-btn av-btn--secondary" to="/catalog/metrics">{t("返回指标目录")}</Link>} /> : null}
      </section>
      {creatingDomain && roles.has("admin") ? <NewDomain onClose={() => setCreatingDomain(false)} onCreated={(did) => { setCreatingDomain(false); navigate(`/catalog/domains/${did}`); }} /> : null}
      {(creating || (section === "metrics" && searchParams.get("create") === "1")) && canCreateMetric
        ? <NewMetric onClose={closeMetric} onCreated={(mid) => { closeMetric(); navigate(`/catalog/metrics/${mid}`); }} /> : null}
      {importing && canCreateMetric ? <OssieImportDrawer onClose={() => setImporting(false)} /> : null}
    </div>
  );
}

/** 按数据源分组，保持原有顺序。 */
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
  return <nav className="av-catalog-asset-tree" aria-label={t("资产对象")}>{[...sources].map(([sourceId, source]) => {
    const sourceAssets = [...source.catalogs.values()].flatMap((schemas) => [...schemas.values()].flat());
    return <details key={sourceId} className="av-disclosure" open={containsSelected(sourceAssets)}><summary><Icon name="db" small /><span>{source.name}</span><Count n={sourceAssets.length} /></summary>
      {[...source.catalogs].map(([catalog, schemas]) => <details key={catalog} className="av-disclosure" open={containsSelected([...schemas.values()].flat())}>
        <summary><span>{catalog}</span></summary>{[...schemas].map(([schema, items]) => <details key={schema} className="av-disclosure" open={containsSelected(items)}>
          <summary><span>{schema}</span><Count n={items.length} /></summary>{items.map((a) => <Link key={a.id} to={`/catalog/assets/${a.id}`}
            className="av-tree__item" title={a.qualified} aria-current={selectedId === a.id ? "page" : undefined}>
            <Icon name={a.kind === "view" ? "view" : "table"} small /><span className="av-mono">{a.qualified.split(".").pop()}</span></Link>)}
        </details>)}
      </details>)}
    </details>;
  })}</nav>;
}

export { SWATCHES };
