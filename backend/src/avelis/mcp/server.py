"""MCP SDK 无状态 HTTP 子应用；宿主负责根挂载并进入本应用 lifespan。"""

from __future__ import annotations

import inspect
import json
from functools import wraps
from typing import Annotated, get_type_hints
from urllib.parse import urlsplit

import anyio
from fastapi import HTTPException
from mcp.server.auth.handlers.metadata import ProtectedResourceMetadataHandler
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.routes import build_resource_metadata_url, cors_middleware
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ResourceError, ToolError
from mcp.server.transport_security import RequestBodyLimitMiddleware, TransportSecuritySettings
from mcp.shared.auth import ProtectedResourceMetadata
from pydantic import AnyHttpUrl, Field, ValidateAs
from starlette.middleware import Middleware
from starlette.routing import Route

from avelis import audit, db
from avelis.governance.errors import GovernanceError
from avelis.i18n import gettext, translate
from avelis.mcp import apps, modes
from avelis.mcp.auth import (
    MAX_BODY_BYTES,
    SCOPES,
    TOOL_SCOPES,
    RequestAuthMiddleware,
    ToolScopeGate,
    audit_tool_call,
    audited_tool_call,
)
from avelis.mcp.tools import ToolService
from avelis.models import User
from avelis.oauth.urls import request_settings

# MCP SDK 会对非 str 字段中的字符串尝试 JSON 解码。让它原样传递 "null" 等请求键，
# 再由 Pydantic 按 str | None 校验，保留显式 JSON null 和省略参数的语义。
RequestKeyInput = Annotated[
    str,
    ValidateAs(str | None, lambda value: value),
    Field(description="同一调用方用同一个键重试会返回第一次创建的运行，不会重复分析。更改参数时请换一个键。"),
]

DESCRIPTIONS = {
    "search_metrics": "检索有权访问的已发布口径摘要。Search published metric metadata.",
    "get_metric": "读取口径完整定义、版本与依赖资产。Read a governed metric definition.",
    "ask_metric": (
        "按结构化意图编译并执行受治理的多指标问数，支持排序（order）、限制行数（limit）及筛选取值对齐，"
        "支持占比（share_by）与按时间分组的逐期对比。默认最多 200 行且不超过页面上限。"
        "Execute a governed single/multi-metric query with sorting, filter alignment, shares (share_by), "
        "and period-by-period comparisons grouped by time. SQL input is not accepted."
    ),
    "lineage_neighbors": "读取有权访问的资产或列的上下游血缘。Read authorized lineage neighbors.",
    "list_changes": "读取资产或口径近期的结构变化与影响。Read authorized structural changes and impacts.",
    "search_assets": "检索有权访问的表与视图，可按字段名和注释匹配。Search permitted tables and views.",
    "get_asset": (
        "读取一张表的字段、说明、上下游与使用它的口径；参数为资产 id 或 catalog.db.name。"
        "Read a permitted table's columns, notes, neighbors and metrics."
    ),
    "search_verified_queries": (
        "检索已批准的标准查询（问题与 SQL），作为写查询的参考。Search approved verified queries as references."
    ),
    "search_experiences": (
        "检索本人与所属业务域已批准的业务经验（口径约定、纠正与否定）。Search permitted business experiences."
    ),
    "query_data": (
        "在治理校验下执行一条只读 SELECT：允许清单校验、来源与行级权限、脱敏，最多 200 行、60 秒；"
        "被拒时返回原因与修改提示。数据源须开启探索查询。"
        "Run one governed read-only SELECT through the exploration allow-list; returns reasons when rejected."
    ),
    "list_dashboards": "列出可访问的看板。List accessible dashboards.",
    "get_dashboard": "读取看板定义与刷新状态。Read dashboard definition and refresh status.",
    "create_dashboard": "创建个人看板。Create a dashboard.",
    "add_dashboard_card": "把自己的问数回答固定到看板。Pin your own metric answer to a dashboard.",
    "update_dashboard": (
        "保存看板标题、说明和卡片顺序。传入卡片列表时，省略的卡片会删除，空说明可清除说明。"
        "Save metadata and card order at a base version. Omitted cards in a supplied list are removed."
    ),
    "start_analysis": (
        "把一个问题交给 Avelis 做整次分析，立即返回 run_id；之后用 get_analysis 查询进度。"
        "可用 request_key 重试同一次分析。Delegate a full analysis to Avelis and return a run_id. "
        "Retries by the same caller with the same request_key return the original run without repeating the analysis. "
        "Use a new key when changing arguments."
    ),
    "get_analysis": (
        "查询分析进度与结果；可等待最多 20 秒。等待确认时返回待确认事项，完成后返回 Markdown 报告。"
        "Get analysis status, pending confirmations or the report; may wait up to 20 seconds."
    ),
    "answer_analysis": (
        "回答分析中的确认：逐项 confirmed/rejected，或回答澄清问题，可附补充说明。"
        "Answer a pending confirmation or clarification of your own analysis."
    ),
    "cancel_analysis": "停止一次进行中或等待确认的分析。Stop your running or waiting analysis.",
}


def _resource_denial(
    spec: apps.McpAppResourceSpec, scopes: list[str], enabled: set[str], user: User | None
) -> str | None:
    """列表和读取共享资源可见性规则，批量列举时不逐项查询。"""
    if spec.required_scope not in scopes:
        return json.dumps(
            {"error": "insufficient_scope", "error_description": f"Required scope: {spec.required_scope}"}
        )
    if spec.tool_name not in enabled:
        return gettext("此模式未启用")
    if user is None or not user.is_active:
        return gettext("用户不存在或已停用")
    if user.must_change_password:
        return gettext("首次登录或密码重置后必须修改密码")
    return None


class ModeAwareServer(MCPServer):
    """tools/list 与 resources/list 只列出当前已开启模式的工具与 MCP Apps 资源（ADR 0023）。"""

    def __init__(self, *args, session_maker, apps_enabled: bool = True, **kwargs):
        super().__init__(*args, **kwargs)
        self._session_maker = session_maker
        self._apps_enabled = apps_enabled

    async def list_tools(self):
        def enabled():
            with self._session_maker() as session:
                return modes.enabled_tools(session)

        names = await anyio.to_thread.run_sync(enabled)
        return [tool for tool in await super().list_tools() if tool.name in names]

    async def list_resources(self):
        if not self._apps_enabled:
            return []

        token = get_access_token()
        if token is None:
            return []

        def visible_uris():
            with self._session_maker() as session:
                user = session.get(User, token.subject)
                enabled = modes.enabled_tools(session)
                return {
                    spec.uri
                    for spec in apps.APP_RESOURCES
                    if _resource_denial(spec, token.scopes, enabled, user) is None
                }

        allowed_uris = await anyio.to_thread.run_sync(visible_uris)
        return [resource for resource in await super().list_resources() if str(resource.uri) in allowed_uris]


def _rate_limit_error(exc: HTTPException) -> ToolError:
    detail = exc.detail if isinstance(exc.detail, dict) else {"detail": str(exc.detail)}
    return ToolError(
        json.dumps(
            {
                "error": detail.get("code") or "http_error",
                "retry_after": detail.get("retry_after"),
                "error_description": detail.get("detail") or detail.get("message") or str(exc.detail),
            },
            ensure_ascii=False,
        )
    )


def protected_resource_routes(settings):
    async def metadata(request):
        current = request_settings(settings, request)
        return await ProtectedResourceMetadataHandler(
            ProtectedResourceMetadata(
                resource=current.mcp_resource_url,
                authorization_servers=[current.public_url],
                scopes_supported=list(SCOPES),
            )
        ).handle(request)

    path = (
        urlsplit(str(build_resource_metadata_url(AnyHttpUrl(settings.mcp_resource_url)))).path
        if settings.public_url
        else "/.well-known/oauth-protected-resource/mcp"
    )
    return [Route(path, endpoint=cors_middleware(metadata, ["GET", "OPTIONS"]), methods=["GET", "OPTIONS"])]


def create_mcp_app(settings, session_maker=None):
    session_maker = session_maker or (lambda: db.session_factory()())
    apps_enabled = bool(getattr(settings, "mcp_apps_enabled", True))
    server = ModeAwareServer(
        "Avelis",
        version="1.12.0",
        subscriptions=False,
        session_maker=session_maker,
        apps_enabled=apps_enabled,
    )
    tool_arguments = {}

    def register_app_resource(spec: apps.McpAppResourceSpec) -> None:
        def read_ui() -> str:
            token = get_access_token()
            if token is None:
                raise ResourceError("OAuth authentication context missing")
            with session_maker() as session:
                user = session.get(User, token.subject)
                denial = _resource_denial(spec, token.scopes, modes.enabled_tools(session), user)
                if denial:
                    raise ResourceError(denial)
                audit.record(
                    session,
                    user,
                    "mcp.resource.read",
                    "mcp_resource",
                    spec.uri,
                    client_id=token.client_id,
                    token_id=token.claims.get("token_id"),
                )
                session.commit()
            return apps.render_app_html(spec.uri)

        server.resource(
            spec.uri,
            name=spec.name,
            title=spec.title,
            description=spec.description,
            mime_type=apps.MCP_APP_MIME_TYPE,
            meta=apps.resource_meta(prefers_border=spec.prefers_border),
        )(read_ui)

    if apps_enabled:
        for spec in apps.APP_RESOURCES:
            register_app_resource(spec)

    def register(name):
        method = getattr(ToolService, name)
        signature = inspect.signature(method, eval_str=True)
        parameters = [p for key, p in signature.parameters.items() if key != "self"]
        if name == "start_analysis":
            parameters = [p.replace(annotation=RequestKeyInput) if p.name == "request_key" else p for p in parameters]
        tool_arguments[name] = {p.name for p in parameters}

        @wraps(method)
        def invoke(**arguments):
            token = get_access_token()
            if token is None:
                raise ToolError("OAuth authentication context missing")
            if audited_tool_call.get() != (token, name):
                audit_tool_call(session_maker, token, name, arguments)
            required = TOOL_SCOPES[name]
            if required not in token.scopes:
                raise ToolError(
                    json.dumps({"error": "insufficient_scope", "error_description": f"Required scope: {required}"})
                )
            app_payload = None
            with session_maker() as session:
                if not modes.tool_enabled(session, name):
                    raise ToolError(gettext("此模式未启用"))
                user = session.get(User, token.subject)
                if user is None or not user.is_active:
                    raise ToolError(gettext("用户不存在或已停用"))
                if user.must_change_password:
                    raise ToolError(gettext("首次登录或密码重置后必须修改密码"))
                resource = token.resource or ""
                web_base = resource[: -len("/mcp")] if resource.endswith("/mcp") else resource
                service = ToolService(session, user, settings, web_base=web_base)
                try:
                    result = getattr(service, name)(**arguments)
                    if apps_enabled and name in apps.TOOL_UI_RESOURCES and isinstance(result, dict):
                        app_payload = service.project_mcp_app(name, arguments, result)
                    session.commit()
                except GovernanceError as exc:
                    session.rollback()
                    raise ToolError(translate(exc.message)) from exc
                except HTTPException as exc:  # 限流与配额（usage.enforce_llm_preflight）
                    session.rollback()
                    raise _rate_limit_error(exc) from exc
            # 唤醒 worker、实时通知必须在提交之后，否则 worker 可能读不到刚提交的运行
            for callback in service.after_commit:
                callback()
            if apps_enabled and name in apps.TOOL_UI_RESOURCES and isinstance(result, dict):
                return apps.build_tool_call_result(name, result, app_payload)
            return result

        invoke.__signature__ = signature.replace(parameters=parameters)
        invoke.__annotations__ = get_type_hints(method)
        annotations = (
            {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False}
            if name in modes.WRITE_TOOLS
            else {"readOnlyHint": True}
        )
        tool_meta = apps.tool_ui_meta(name) if apps_enabled else None
        server.add_tool(invoke, name=name, description=DESCRIPTIONS[name], annotations=annotations, meta=tool_meta)

    for name in TOOL_SCOPES:
        register(name)
    app = server.streamable_http_app(
        streamable_http_path="/mcp",
        stateless_http=True,
        json_response=True,
        max_request_body_size=MAX_BODY_BYTES,
        # 地址和 Origin 在 RequestAuthMiddleware 中逐请求校验，SDK 仍检查协议和 Content-Type。
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )
    app.user_middleware.extend(
        [
            Middleware(RequestBodyLimitMiddleware, max_body_size=MAX_BODY_BYTES),
            Middleware(RequestAuthMiddleware, settings=settings, session_maker=session_maker),
            Middleware(ToolScopeGate, settings=settings, session_maker=session_maker, tool_arguments=tool_arguments),
        ]
    )
    app.state.mcp_server = server
    return app
