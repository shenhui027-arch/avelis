// MCP 授权确认（ADR 0019 §2）：统一对齐登录页的 AuthStage 分栏视觉语言。
// 复用 Avelis 已有的登录（Bearer 令牌，不用 Cookie）：同意或拒绝后由后端给出回调地址，再整页跳回客户端。
import { useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { useSearchParams } from "react-router";

import { api, unwrap } from "../../api/client";
import { errorText, useAuthConfig } from "../../api/hooks";
import { AuthStage, AuthTopControls } from "../../components/AuthShared";
import { Icon } from "../../components/Icon";
import { t } from "../../i18n";
import { Badge, Button, Notice, Skeleton } from "../../ui";
import "../../styles/login.css";

const SCOPE_LABEL: Record<string, string> = {
  "metrics:read": t("查看已发布的口径定义"),
  "lineage:read": t("查看资产血缘与结构变化"),
  "ask:execute": t("按口径查询数据（不能提交 SQL）"),
  "context:read": t("查看资产、标准查询与业务经验"),
  "query:execute": t("在治理校验下执行只读探索查询"),
  "analysis:run": t("以你的名义发起和跟进分析（费用计入你的用量）"),
  "dashboard:write": t("以你的名义新建看板、添加卡片和修改看板"),
};

export function OAuthConsent() {
  const [params] = useSearchParams();
  const ticket = params.get("ticket") ?? "";
  const authConfig = useAuthConfig();
  const brandName = authConfig.data?.branding?.brand_name?.trim() || "Avelis";
  useEffect(() => { document.title = `${t("授权确认")} · ${brandName}`; }, [brandName]);
  const request = useQuery({
    queryKey: ["oauth-consent", ticket],
    enabled: !!ticket,
    retry: false,
    queryFn: ({ signal }) => unwrap(api.GET("/api/oauth/consent/{ticket}", { params: { path: { ticket } }, signal })),
  });
  const [busy, setBusy] = useState<"approve" | "deny" | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function decide(choice: "approve" | "deny") {
    setBusy(choice);
    setError(null);
    try {
      const out = choice === "approve"
        ? await unwrap(api.POST("/api/oauth/consent/{ticket}/approve", { params: { path: { ticket } } }))
        : await unwrap(api.POST("/api/oauth/consent/{ticket}/deny", { params: { path: { ticket } } }));
      // 回调地址由后端按已登记的 redirect_uri 生成，整页跳转回客户端
      window.location.assign(out.redirect_to);
    } catch (e) {
      setError(errorText(e));
      setBusy(null);
    }
  }

  const r = request.data;
  return (
    <div className="av-root av-login">
      <AuthStage branding={authConfig.data?.branding} />
      <main className="av-login__side">
        <AuthTopControls />
        <section className="av-login__panel">
          <div className="av-login__card">
            {!ticket ? (
              <Notice tone="danger" title={t("授权请求无效")}>
                {t("授权请求无效：缺少票据")}
              </Notice>
            ) : request.isPending ? (
              <div className="flex flex-col gap-3">
                <Skeleton variant="text" lines={2} />
                <Skeleton variant="block" height={96} />
              </div>
            ) : request.isError ? (
              <Notice tone="danger" title={t("授权请求已失效")}>
                {t("授权请求已失效或不存在，请回到原应用重新发起")}
              </Notice>
            ) : r ? (
              <>
                <div className="av-login__card-hd">
                  <div className="mb-2 flex items-center gap-2">
                    <Badge tone="accent" variant="soft" icon={<Icon name="plug" small />}>
                      {t("MCP 授权")}
                    </Badge>
                  </div>
                  <h2>{t("授权 {{name}} 访问 Avelis", { name: r.client_name })}</h2>
                  <p>{t("该应用将以你的身份、按你现有的权限访问以下内容")}</p>
                </div>

                <div className="flex flex-col gap-3 rounded-lg border border-line-subtle bg-raised/50 p-4">
                  <div className="flex flex-col gap-1">
                    <span className="text-caption-strong text-fg-tertiary">{t("应用")}</span>
                    <div className="flex flex-wrap items-baseline gap-2">
                      <span className="text-body-strong text-fg">{r.client_name}</span>
                      <span className="truncate font-code text-caption text-fg-tertiary" title={r.client_id}>{r.client_id}</span>
                    </div>
                  </div>

                  <div className="border-t border-line-subtle pt-3">
                    <span className="text-caption-strong text-fg-tertiary">{t("权限")}</span>
                    <ul className="mt-2 flex list-none flex-col gap-2 p-0">
                      {r.scopes.map((s) => (
                        <li key={s.scope} className="flex flex-wrap items-center gap-2 text-body-compact text-fg-secondary">
                          <Badge tone="neutral" variant="outline" size="sm" className="font-code">{s.scope}</Badge>
                          <span>{SCOPE_LABEL[s.scope] ?? s.description}</span>
                        </li>
                      ))}
                    </ul>
                  </div>

                  <div className="border-t border-line-subtle pt-3">
                    <span className="text-caption-strong text-fg-tertiary">{t("业务域")}</span>
                    <div className="mt-2 flex flex-wrap gap-1.5">
                      {r.domains.length
                        ? r.domains.map((d) => <Badge key={d.id} tone="neutral" variant="soft" size="sm">{d.name}</Badge>)
                        : <span className="text-caption text-fg-tertiary">{t("（你目前没有可访问的业务域）")}</span>}
                    </div>
                  </div>
                </div>

                <p className="m-0 text-caption text-fg-tertiary">{t("可以随时在“设置 → MCP 接入”撤销授权")}</p>
                {error ? <Notice tone="danger">{error}</Notice> : null}

                <div className="flex items-center justify-end gap-2 pt-1">
                  <Button variant="secondary" size="lg" loading={busy === "deny"} disabled={!!busy} onClick={() => decide("deny")}>
                    {t("拒绝")}
                  </Button>
                  <Button variant="primary" size="lg" autoFocus loading={busy === "approve"} disabled={!!busy} onClick={() => decide("approve")}>
                    {t("同意并继续")}
                  </Button>
                </div>
              </>
            ) : null}
          </div>
        </section>
      </main>
    </div>
  );
}
