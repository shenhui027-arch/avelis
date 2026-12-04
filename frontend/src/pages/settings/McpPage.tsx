// MCP 接入（ADR 0019、0023）：连接地址、两种开放模式与工具、我授权过的应用；管理员可切换模式、查看全部客户端并禁用。
import { useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { api, ApiError, apiFetch, unwrap } from "../../api/client";
import { errorText, useAction, useTimeZone } from "../../api/hooks";
import { Banner, ConfirmDialog, Crumbs, Empty, Hint, Pager, PaneHeader, Pill, QueryState, Switch, useMessage } from "../../components/ui";
import { formatTime } from "../../format";
import { t } from "../../i18n";
import { SettingsTabs, useRoles } from "../../layout/Shell";

const CLIENT_PAGE = 50;
const SOURCE_LABEL: Record<string, string> ={ cimd: t("元数据文档"), dynamic: t("动态注册"), pre_registered: t("预登记") };
type Mode = "context" | "delegation";
const MODES: { mode: Mode; tone: string; title: string; text: string }[] = [
  { mode: "context", tone: "tone-catalog", title: t("上下文模式"),
    text: t("外部工具读取口径、资产、标准查询与业务经验，按口径问数，或在治理校验下执行只读探索查询，由外部工具自己完成分析。") },
  { mode: "delegation", tone: "tone-ask", title: t("整次分析委派"),
    text: t("外部工具把整个问题交给 Avelis 分析，跟进进度、回答确认并取回报告；运行与费用记在授权用户名下，可在“分析”中回看。") },
];
const SCOPE_LABEL: Record<string, string> = {
  "metrics:read": t("读口径"), "lineage:read": t("读血缘"), "ask:execute": t("按口径问数"),
  "context:read": t("读上下文"), "query:execute": t("探索查询"), "analysis:run": t("委派分析"),
  "dashboard:write": t("建改看板"),
};
// 写工具按权限说明会改动什么；没有登记的权限只提示会写入
const WRITE_NOTE: Record<string, string> = {
  "analysis:run": t("会发起或改变运行"), "dashboard:write": t("会新建或修改看板"),
};

export function McpPage() {
  const roles = useRoles();
  const isAdmin = roles.has("admin");
  const tz = useTimeZone();
  const [message, setMessage] = useMessage();
  const [confirm, setConfirm] = useState<{ kind: "authorization" | "client"; id: string; name: string } | null>(null);
  const mine = useQuery({ queryKey: ["oauth-authorizations"], retry: false,
    queryFn: ({ signal }) => unwrap(api.GET("/api/oauth/authorizations", { signal })) });
  // 接口分页但不返回总数：多取一条判断是否还有下一页；翻页时不拿上一页占位，页码与数据始终对应
  const [offset, setOffset] = useState(0);
  const clients = useQuery({ queryKey: ["oauth-clients", offset], enabled: isAdmin, retry: false,
    queryFn: ({ signal }) => unwrap(api.GET("/api/oauth/clients", { params: { query: { limit: CLIENT_PAGE + 1, offset } }, signal })) });
  const hasNext = (clients.data?.length ?? 0) > CLIENT_PAGE;
  // 清理任务可能在翻页间隙删掉客户端：非第一页取回为空就退回上一页，免得停在没有翻页按钮的空页
  useEffect(() => {
    if (offset > 0 && clients.data && !clients.data.length) setOffset((o) => Math.max(0, o - CLIENT_PAGE));
  }, [offset, clients.data]);
  const revokeMine = useAction((id: string) => unwrap(api.DELETE("/api/oauth/authorizations/{authorization_id}",
    { params: { path: { authorization_id: id } } })), ["oauth-authorizations", "oauth-clients"]);
  const revokeClient = useAction((id: string) => unwrap(api.POST("/api/oauth/clients/{client_record_id}/revoke",
    { params: { path: { client_record_id: id } } })), ["oauth-authorizations", "oauth-clients"]);
  // 服务未开启时 OAuth 与 MCP 端点都返回 404
  const disabled = mine.error instanceof ApiError && mine.error.status === 404;
  // 连接地址以服务端声明的资源 URI 为准（RFC 9728 元数据里的 resource，即对外地址 + /mcp）；令牌只接受这个精确地址
  const resource = useQuery({ queryKey: ["mcp-resource"], enabled: !disabled, retry: false, staleTime: Infinity,
    queryFn: async ({ signal }) => {
      const resp = await apiFetch("/.well-known/oauth-protected-resource/mcp", { signal });
      return (await resp.json()) as { resource: string };
    } });
  const endpoint = resource.data?.resource ?? `${window.location.origin}/mcp`;
  const modes = useQuery({ queryKey: ["mcp-settings"], enabled: !disabled, retry: false,
    queryFn: ({ signal }) => unwrap(api.GET("/api/mcp/settings", { signal })) });
  const toggle = useAction((change: Partial<Record<Mode, boolean>>) => unwrap(api.PUT("/api/mcp/settings", { body: change })),
    ["mcp-settings"]);

  return (
    <div className="av-fill">
      <Crumbs back={{ label: t("工作台"), to: "/" }} items={[t("设置"), t("MCP 接入")]} />
      <div className="av-pagehd">
        <div className="av-pagehd__title"><h1>{t("设置")}</h1><SettingsTabs current="mcp" /></div>
      </div>
      <div className="av-workspace av-mcp">
        <section className="av-pane">
          <PaneHeader title={<>{t("连接地址")} <Hint text={`${t("在支持 MCP 的 AI 工具里添加远程服务器，填入这个地址；首次连接会跳到这里登录并确认授权")}
${t("外部工具按授权用户的权限读取上下文、查询数据或委派分析，不能修改口径、资产或经验。每次调用都记入审计。")}`} /></>}>
            {disabled ? <Pill tone="warn">{t("已关闭")}</Pill> : mine.isSuccess ? <Pill tone="ok">{t("已开启")}</Pill> : null}
          </PaneHeader>
          <div className="av-pane__body av-mcp__body">
            {/* 部署配置关闭提示改为书面表达 */}
            {disabled ? <Banner message={{ ok: false, text: t("MCP 服务已在部署配置中关闭（AVELIS_MCP_ENABLED=false），移除该配置项或设为 true 即可恢复") }} /> : null}
            <div className="av-mcp__endpoint">
              <code className="av-code av-mono">{endpoint}</code>
              <button type="button" className="av-btn av-btn--secondary av-btn--sm" onClick={() => {
                navigator.clipboard?.writeText(endpoint).then(() => setMessage({ ok: true, text: t("已复制") }), () => setMessage({ ok: false, text: t("复制失败，请手动选择") }));
              }}>{t("复制")}</button>
            </div>
            <Banner message={message} />
          </div>
        </section>

        {disabled ? null : <section className="av-pane">
          <PaneHeader title={<>{t("开放模式")} <Hint text={t("关闭某个模式后，外部工具看不到也调用不了该模式的工具；已授权的应用不受影响，重新开启后立即恢复")} /></>} />
          <div className="av-pane__body">
            <QueryState query={modes} rows={2}>
              {(data) => <div className="av-mcp__modes">{MODES.map(({ mode, tone, title, text }) => {
                const on = data.modes[mode];
                const tools = data.tools.filter((tool) => tool.mode === mode);
                return <div key={mode} className={`av-mcp__mode ${tone}`} data-on={on || undefined}>
                  <div className="av-mcp__mode-hd">
                    <h3>{title}</h3>
                    {data.can_edit
                      ? <label className="av-mcp__mode-switch"><span className="av-caption">{on ? t("已开启") : t("已关闭")}</span>
                        <Switch checked={on} disabled={toggle.isPending} label={t("开启{{title}}", { title })}
                          onChange={async (value) => {
                            try {
                              await toggle.mutateAsync({ [mode]: value });
                              setMessage({ ok: true, text: value ? t("已开启{{title}}", { title }) : t("已关闭{{title}}", { title }) });
                            } catch (error) {
                              setMessage({ ok: false, text: errorText(error) });
                            }
                          }} /></label>
                      : <Pill tone={on ? "ok" : "warn"}>{on ? t("已开启") : t("已关闭")}</Pill>}
                  </div>
                  <p className="av-mcp__mode-text">{text}</p>
                  <ul className="av-mcp__tools">{tools.map((tool) => <li key={tool.name}>
                    <code className="av-mono">{tool.name}</code>
                    <span className="av-tag" title={tool.scope}>{SCOPE_LABEL[tool.scope] ?? tool.scope}</span>
                    {tool.read_only ? null : <span className="av-caption">{WRITE_NOTE[tool.scope] ?? t("会写入数据")}</span>}
                  </li>)}</ul>
                </div>;
              })}</div>}
            </QueryState>
          </div>
        </section>}

        <section className="av-pane">
          <PaneHeader title={t("我授权的应用")} count={mine.data?.length} />
          <div className="av-pane__body">
            {disabled ? <Empty compact text={t("服务已关闭")} /> : <QueryState query={mine} isEmpty={(d) => !d.length} emptyText={t("暂无已授权的应用")}>
              {(items) => <table className="av-table">
                <thead><tr><th style={{ paddingLeft: 16 }}>{t("应用")}</th><th>{t("权限")}</th><th>{t("授权时间")}</th><th>{t("最近使用")}</th><th className="end" /></tr></thead>
                <tbody>{items.map((a) => <tr key={a.id}>
                  <td style={{ paddingLeft: 16 }}>{a.client_name}<div className="av-caption av-mono av-mcp__id" title={a.client_id}>{a.client_id}</div></td>
                  <td>{a.scopes.map((s) => <span key={s} className="av-tag">{s}</span>)}</td>
                  <td className="av-mono">{formatTime(a.created_at, tz)}</td>
                  <td className="av-mono">{a.last_used_at ? formatTime(a.last_used_at, tz) : "—"}</td>
                  <td className="end">{a.revoked_at ? <Pill>{t("已撤销")}</Pill> : <button type="button" className="av-btn av-btn--secondary av-btn--sm"
                    onClick={() => setConfirm({ kind: "authorization", id: a.id, name: a.client_name })}>{t("撤销")}</button>}</td>
                </tr>)}</tbody>
              </table>}
            </QueryState>}
          </div>
        </section>

        {isAdmin && !disabled ? <section className="av-pane">
          <PaneHeader title={<>{t("全部客户端")} <Hint text={t("禁用后，该客户端的所有令牌立即失效，用户需要重新授权也无法再连接")} /></>}
            count={offset === 0 && !hasNext ? clients.data?.length : undefined} />
          <div className="av-pane__body">
            <QueryState query={clients} isEmpty={(d) => !d.length} emptyText={t("暂无客户端连接")}>
              {(page) => { const items = page.slice(0, CLIENT_PAGE); return <><table className="av-table">
                <thead><tr><th style={{ paddingLeft: 16 }}>{t("客户端")}</th><th>{t("注册方式")}</th><th>{t("授权人数")}</th><th>{t("最近使用")}</th><th>{t("状态")}</th><th className="end" /></tr></thead>
                <tbody>{items.map((c) => <tr key={c.id}>
                  <td style={{ paddingLeft: 16 }}>{c.client_name}<div className="av-caption av-mono av-mcp__id" title={c.client_id}>{c.client_id}</div></td>
                  <td>{SOURCE_LABEL[c.source] ?? c.source}</td>
                  <td className="av-mono">{c.authorization_count}</td>
                  <td className="av-mono">{c.last_used_at ? formatTime(c.last_used_at, tz) : "—"}</td>
                  <td>{c.disabled_at ? <Pill tone="danger">{t("已禁用")}</Pill> : <Pill tone="ok">{t("可用")}</Pill>}</td>
                  <td className="end">{c.disabled_at ? null : <button type="button" className="av-btn av-btn--secondary av-btn--sm"
                    onClick={() => setConfirm({ kind: "client", id: c.id, name: c.client_name })}>{t("禁用")}</button>}</td>
                </tr>)}</tbody>
              </table>
              <Pager offset={offset} shown={items.length} page={CLIENT_PAGE} hasNext={hasNext} onChange={setOffset} /></>; }}
            </QueryState>
          </div>
        </section> : null}
      </div>
      {confirm ? <ConfirmDialog danger
        title={confirm.kind === "client" ? t("禁用客户端 {{name}}？", { name: confirm.name }) : t("撤销对 {{name}} 的授权？", { name: confirm.name })}
        body={confirm.kind === "client" ? t("所有用户在该客户端上的令牌立即失效，且无法再次连接。") : t("该应用持有的令牌立即失效，需要重新授权才能再次使用。")}
        confirm={confirm.kind === "client" ? t("禁用") : t("撤销")}
        onCancel={() => setConfirm(null)}
        onConfirm={async () => {
          if (confirm.kind === "client") await revokeClient.mutateAsync(confirm.id); else await revokeMine.mutateAsync(confirm.id);
          setConfirm(null);
          setMessage({ ok: true, text: confirm.kind === "client" ? t("已禁用") : t("已撤销") });
        }} /> : null}
    </div>
  );
}
