"""初始化命令。

  uv run python -m avelis.bootstrap migrate        迁移元数据库到最新版本
  uv run python -m avelis.bootstrap init-admin     创建首个启用的管理员（AVELIS_INITIAL_ADMIN_USERNAME 默认 admin，
                                                   未配置时沿用初始口令，新建账号首次登录均须改密）
  uv run python -m avelis.bootstrap admin          创建自动化管理员 ops_admin（密码取自 AVELIS_DEMO_USER_PASSWORD），
                                                   并按 AVELIS_ADMIN_PASSWORD 初始化本地超级管理员 admin（重设其密码）
  uv run python -m avelis.bootstrap demo [--reset] [--metrics]  演示走查用：经 API 建好用户、业务域、数据源并采集
                                                   可用 AVELIS_DEMO_SOURCE_HOST 指定演示库主机（默认 127.0.0.1）
  uv run python -m avelis.bootstrap openapi PATH   导出 OpenAPI 文档（前端据此生成类型）
  uv run python -m avelis.bootstrap model          按配置（[model] 或 AVELIS_MODEL_*）登记一个模型提供方并设为问数模型
                                                   （之后在“模型配置”页面维护）
  uv run python -m avelis.bootstrap verify-history 核验历史哈希链（断链时退出码 1，打印位置与原因）
  uv run python -m avelis.bootstrap purge-history [--dry-run] [--days N]
                                                   按保留期清理超期历史（默认 AVELIS_HISTORY_RETENTION_DAYS）
  uv run python -m avelis.bootstrap rotate-secret [--dry-run]
                                                   使用 MultiFernet 将旧密钥密文重加密为当前 AVELIS_SECRET

其余对象（用户、业务域、数据源、指标）都通过界面或 API 维护，不需要手改数据库。
"""

from __future__ import annotations

import logging
import secrets
import sys
from functools import lru_cache

from alembic import command
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.pool import NullPool

from avelis import audit
from avelis.config import get_settings
from avelis.db import get_engine, session_scope, utcnow
from avelis.devtools import alembic_config
from avelis.governance.access import ROLES
from avelis.models import AppSetting, DatasourceCredential, ModelProvider, User, UserRole, WebhookSubscription
from avelis.security import (
    hash_password,
    normalize_username,
    rotate_secret_token,
    session_cutoff_now,
    verify_password,
)

# 演示准备与验收脚本经 API 操作时使用的管理员；不占用给人登录的 admin
AUTOMATION_ADMIN = "ops_admin"
SUPERADMIN = "admin"
MIGRATION_LOCK_KEY = "avelis:bootstrap:migrate"
logger = logging.getLogger(__name__)


class InitialAdminError(ValueError):
    """可直接向操作者展示的初始管理员校验错误，不含口令。"""


@lru_cache(maxsize=1)
def _schema_head() -> str | None:
    return ScriptDirectory.from_config(alembic_config()).get_current_head()


def schema_status() -> dict:
    head = _schema_head()
    with get_engine().connect() as connection:
        revisions = MigrationContext.configure(connection).get_current_heads()
    # 未初始化的库返回 null；遇到分叉保留所有版本，便于定位。
    current = revisions[0] if len(revisions) == 1 else list(revisions) or None
    return {"current": current, "head": head, "ok": current == head}


def migrate() -> None:
    """串行执行元数据库迁移与智能体状态建表，多个副本同时启动时等待同一把锁。"""
    # 锁用连接池之外的独立连接：迁移本身还要从池里取连接，池只有一个连接时也不会互相等待
    lock_engine = create_engine(get_engine().url, poolclass=NullPool)
    with lock_engine.connect() as connection:
        connection = connection.execution_options(isolation_level="AUTOCOMMIT")
        try:
            connection.execute(text("SELECT pg_advisory_lock(hashtextextended(:key, 0))"), {"key": MIGRATION_LOCK_KEY})
            try:
                command.upgrade(alembic_config(), "head")
                from avelis.ask.agent import graph

                graph()  # 在请求事务之外建好智能体会话状态表，见 devtools.reset_metadata_db
            finally:
                connection.execute(
                    text("SELECT pg_advisory_unlock(hashtextextended(:key, 0))"), {"key": MIGRATION_LOCK_KEY}
                )
        except BaseException:
            connection.invalidate()
            raise


def validate_initial_admin_password(username: str, password: str) -> None:
    """首个管理员的口令策略；报错中不包含口令。"""
    if not username.strip():
        raise InitialAdminError("AVELIS_INITIAL_ADMIN_USERNAME 不能为空")
    if not 12 <= len(password) <= 128:  # 上限与改密接口一致，否则首次登录后无法完成改密
        raise InitialAdminError("AVELIS_INITIAL_ADMIN_PASSWORD 长度须为 12–128 个字符")
    if username.casefold() in password.casefold():
        raise InitialAdminError("AVELIS_INITIAL_ADMIN_PASSWORD 不能包含用户名（不区分大小写）")
    if len(set(password)) < 4:
        raise InitialAdminError("AVELIS_INITIAL_ADMIN_PASSWORD 至少包含 4 种不同字符")


def init_admin() -> str | None:
    """仅在没有启用的管理员时创建首个管理员，不修改已有账号。"""
    env = get_settings().env
    raw_username = env.get("AVELIS_INITIAL_ADMIN_USERNAME", "admin")
    username = normalize_username(raw_username)
    configured_password = env.get("AVELIS_INITIAL_ADMIN_PASSWORD", "")
    with session_scope() as session:
        session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": "avelis:bootstrap:init-admin"}
        )
        existing = session.scalar(
            select(User.id)
            .join(UserRole, UserRole.user_id == User.id)
            .where(User.is_active.is_(True), UserRole.role == "admin")
            .limit(1)
        )
        if existing is not None:
            print("已存在管理员，跳过")
            return None
        if not username:
            raise InitialAdminError("AVELIS_INITIAL_ADMIN_USERNAME 不能为空")
        if session.scalar(select(User.id).where(func.lower(User.username) == username)) is not None:
            raise InitialAdminError("初始管理员的同名用户已存在，未修改该用户")
        if configured_password:
            validate_initial_admin_password(username, configured_password)
        user = User(
            username=username,
            display_name="管理员",
            password_hash=hash_password(configured_password or "123456"),
            is_active=True,
            must_change_password=True,
        )
        session.add(user)
        session.flush()
        session.add(UserRole(user_id=user.id, role="admin"))
        audit.record(session, None, "user.create", "user", user.id, username=username, roles=["admin"], via="cli")
        user_id = user.id
    if not configured_password:
        logger.warning("使用默认初始管理员 %s，首次登录必须修改密码", username)
    print("初始管理员已创建，首次登录必须修改密码")
    return user_id


def ensure_admin(
    username: str = AUTOMATION_ADMIN, display_name: str = "自动化管理员", *, superadmin: bool = True
) -> str:
    """自动化管理员（演示准备、验收脚本用）；superadmin=True 时同时补齐本地超级管理员。"""
    password = get_settings().env.get("AVELIS_DEMO_USER_PASSWORD", "")
    if len(password) < 8:
        raise SystemExit("AVELIS_DEMO_USER_PASSWORD 未设置或过短；运行 uv run scripts/demo.py init-env")
    username = normalize_username(username)
    temporary = None
    with session_scope() as session:
        user = session.scalar(select(User).where(func.lower(User.username) == username))
        if user is None:
            temporary = secrets.token_hex(24)
            user = User(
                username=username,
                display_name=display_name,
                password_hash=hash_password(temporary),
                must_change_password=True,
            )
            session.add(user)
            session.flush()
            session.add(UserRole(user_id=user.id, role="admin"))
        user_id = user.id
    if temporary is not None:
        from fastapi.testclient import TestClient

        from avelis.api.app import create_app
        from avelis.demo_setup import complete_demo_login

        client = TestClient(create_app())
        try:
            complete_demo_login(client, username, temporary, password)
        finally:
            client.close()
    if superadmin:
        ensure_superadmin()
    return user_id


LOCAL_ONLY = "本地超级管理员只用于本机元数据库（回环地址或本机 socket）；当前连接的元数据库不在本机，已拒绝"


def is_local_target(host: str | None, hostaddr: str | None) -> bool:
    """连接实际使用的目标是否在本机：TCP 连接看实际的 IP（hostaddr），Unix socket 连接的 host 是 socket 目录。"""
    import ipaddress

    if hostaddr:
        try:
            return ipaddress.ip_address(hostaddr.strip("[]")).is_loopback
        except ValueError:
            return False
    return bool(host) and host.startswith("/")


def _connection_is_local(session) -> bool:
    """读这条连接实际连上的地址（libpq 解析完连接串、服务文件、环境变量与多主机之后的结果），
    而不是解析连接串：连接串的写法太多，解析难免与驱动不一致。"""
    from sqlalchemy import text

    info = session.connection().connection.driver_connection.info
    hostaddr = getattr(info, "hostaddr", None)
    if not is_local_target(info.host, hostaddr):
        return False
    if not hostaddr:
        # 驱动报告为 socket 连接：再由服务器确认（TCP 连接的 inet_server_addr() 一定非空），
        # 避免 libpq 未能记录实际 IP 时把远端 TCP 误当作本机 socket
        return session.scalar(text("SELECT inet_server_addr() IS NULL")) is True
    return True


def ensure_superadmin(reset_password: bool = False) -> str | None:
    """本地超级管理员 admin：拥有全部角色，密码取自 AVELIS_ADMIN_PASSWORD；未配置时不创建。

    只用于本地开发（用户决定，2026-10-29）：这里直接写入密码，不经过界面的密码策略校验，
    所以允许 123456 这样的弱密码。只在元数据库位于本机时执行：判断用的是执行写入的同一条连接的实际地址；
    非本机时，补齐调用直接跳过，显式重设（bootstrap admin）报错退出，都不写入。

    已存在时只补齐角色，不改启用状态、首次改密标记与密码；reset_password=True 时恢复为可用状态，
    并把密码重设为配置值。新建或显式重设后，首次登录均须改密。"""
    password = get_settings().env.get("AVELIS_ADMIN_PASSWORD", "")
    if not password:
        return None
    with session_scope() as session:
        if not _connection_is_local(session):
            if reset_password:
                raise SystemExit(LOCAL_ONLY)
            return None
        user = session.scalar(select(User).where(func.lower(User.username) == SUPERADMIN))
        if user is None:
            user = User(
                username=SUPERADMIN,
                display_name="超级管理员",
                password_hash=hash_password(password),
                must_change_password=True,
            )
            session.add(user)
            session.flush()
        elif reset_password:
            if not verify_password(password, user.password_hash):
                user.password_hash = hash_password(password)
                user.password_changed_at = utcnow()
            # 即使显式重设为相同口令，也要吊销重设前的会话。
            user.sessions_valid_after = session_cutoff_now()
            user.is_active = True
            user.must_change_password = True
        have = set(session.scalars(select(UserRole.role).where(UserRole.user_id == user.id)))
        for role in ROLES:
            if role not in have:
                session.add(UserRole(user_id=user.id, role=role))
        return user.id


def model_operator() -> str:
    """登记模型时记在审计里的操作人。

    演示环境（配置了 AVELIS_DEMO_USER_PASSWORD）沿用自动化管理员 ops_admin；部署环境不建任何演示账号，
    用已存在的启用管理员：优先初始管理员账号（AVELIS_INITIAL_ADMIN_USERNAME），否则最早创建的那个。"""
    env = get_settings().env
    if len(env.get("AVELIS_DEMO_USER_PASSWORD", "")) >= 8:
        return ensure_admin(superadmin=False)  # 登记模型不需要本地超级管理员
    preferred = normalize_username(env.get("AVELIS_INITIAL_ADMIN_USERNAME", "")) or "admin"
    with session_scope() as session:
        admins = (
            select(User)
            .join(UserRole, UserRole.user_id == User.id)
            .where(UserRole.role == "admin", User.is_active.is_(True))
        )
        admin = session.scalar(admins.where(func.lower(User.username) == preferred)) or session.scalar(
            admins.order_by(User.created_at, User.id).limit(1)
        )
        if admin is None:
            raise SystemExit("没有可用的管理员：先执行 python -m avelis.bootstrap init-admin 创建首个管理员")
        return admin.id


def model_from_env() -> str:
    """把配置中的模型（[model] 或 AVELIS_MODEL_*）登记为提供方，并指定为问数理解与导入推断模型。"""
    from avelis import modelcfg
    from avelis.models import ModelProvider

    env = get_settings().env
    provider, name, key = (
        env.get(k, "").strip() for k in ("AVELIS_MODEL_PROVIDER", "AVELIS_MODEL_NAME", "AVELIS_MODEL_API_KEY")
    )
    if not (provider and name and key):
        raise SystemExit("缺少 AVELIS_MODEL_PROVIDER / AVELIS_MODEL_NAME / AVELIS_MODEL_API_KEY")
    admin_id = model_operator()
    with session_scope() as session:
        admin = session.get(User, admin_id)
        p = session.scalar(select(ModelProvider).where(ModelProvider.code == "env-default"))
        kind = "anthropic" if provider == "anthropic" else "openai_compatible"
        if p is None:
            p = modelcfg.create_provider(
                session,
                admin,
                code="env-default",
                preset="custom",
                name=f"{provider}（来自配置）",
                kind=kind,
                base_url=env.get("AVELIS_MODEL_BASE_URL") or None,
                api_key=key,
                models=[{"id": name, "enabled": True}],
            )
        modelcfg.check(session, admin, p.id, name)
        modelcfg.save_settings(
            session,
            admin,
            {
                "ask": {"provider_id": p.id, "model_id": name},
                "import": {"provider_id": p.id, "model_id": name},
                "analysis": {"provider_id": p.id, "model_id": name},
            },
            None,
        )
        return p.id


def rotate_secrets(session=None, *, dry_run: bool = False) -> dict[str, object]:
    """用 MultiFernet 将旧主密钥（AVELIS_SECRET_PREVIOUS）加密的密文重加密为当前 AVELIS_SECRET。"""

    def _run(db) -> dict[str, object]:
        counts: dict[str, int] = {
            "datasource_credential": 0,
            "model_provider": 0,
            "webhook_subscription": 0,
            "user_totp": 0,
            "auth_config": 0,
        }

        for cred in db.scalars(select(DatasourceCredential)).all():
            if cred.secret_enc:
                new_val, changed = rotate_secret_token(cred.secret_enc)
                if changed:
                    counts["datasource_credential"] += 1
                    if not dry_run:
                        cred.secret_enc = new_val

        for prov in db.scalars(select(ModelProvider)).all():
            if prov.api_key_enc:
                new_val, changed = rotate_secret_token(prov.api_key_enc)
                if changed:
                    counts["model_provider"] += 1
                    if not dry_run:
                        prov.api_key_enc = new_val

        for sub in db.scalars(select(WebhookSubscription)).all():
            if sub.secret_enc:
                new_val, changed = rotate_secret_token(sub.secret_enc)
                if changed:
                    counts["webhook_subscription"] += 1
                    if not dry_run:
                        sub.secret_enc = new_val

        for user in db.scalars(select(User)).all():
            for attr in ("totp_secret_enc", "totp_pending_secret_enc"):
                val = getattr(user, attr, None)
                if val:
                    new_val, changed = rotate_secret_token(val)
                    if changed:
                        counts["user_totp"] += 1
                        if not dry_run:
                            setattr(user, attr, new_val)

        cfg = db.get(AppSetting, "auth_config")
        if cfg is not None and isinstance(cfg.value, dict):
            updated = dict(cfg.value)
            cfg_changed = False
            fw = updated.get("forward_auth_secret_enc")
            if isinstance(fw, str) and fw:
                new_fw, changed = rotate_secret_token(fw)
                if changed:
                    counts["auth_config"] += 1
                    updated["forward_auth_secret_enc"] = new_fw
                    cfg_changed = True
            oidc = updated.get("oidc")
            if isinstance(oidc, dict):
                oidc_copy = dict(oidc)
                oidc_sec = oidc_copy.get("client_secret_enc")
                if isinstance(oidc_sec, str) and oidc_sec:
                    new_oidc, changed = rotate_secret_token(oidc_sec)
                    if changed:
                        counts["auth_config"] += 1
                        oidc_copy["client_secret_enc"] = new_oidc
                        updated["oidc"] = oidc_copy
                        cfg_changed = True
            if cfg_changed and not dry_run:
                cfg.value = updated

        if not dry_run:
            db.flush()
        return {"dry_run": dry_run, "counts": counts, "total_rotated": sum(counts.values())}

    if session is not None:
        return _run(session)
    with session_scope() as db:
        return _run(db)


def main(argv: list[str]) -> None:
    from avelis.config import ConfigError, report_config_error

    sys.stdout.reconfigure(encoding="utf-8")
    cmd = argv[0] if argv else ""
    try:
        if cmd == "migrate":
            migrate()
            print("元数据库已迁移到最新版本")
        elif cmd == "init-admin":
            try:
                init_admin()
            except InitialAdminError as exc:
                raise SystemExit(str(exc)) from None
        elif cmd == "demo":
            from avelis.demo_setup import setup

            setup(reset="--reset" in argv, metrics="--metrics" in argv, ec=False if "--no-ec" in argv else None)
            if get_settings().env.get("AVELIS_MODEL_API_KEY"):
                model_from_env()
                print("已按 .env 登记模型提供方（密钥加密存储，未打印）")
        elif cmd == "openapi":
            import json
            from dataclasses import replace
            from pathlib import Path

            from avelis.api.app import create_app

            target = Path(argv[1])
            # 离线契约包含可选模块，避免显式关闭 MCP 时删除前端管理页面所需类型。
            # 只覆盖本次导出的工厂参数，不改变运行配置，也不启动子应用 lifespan。
            schema_settings = replace(get_settings(), mcp_enabled=True, public_url="https://avelis.invalid")
            spec = json.dumps(create_app(settings=schema_settings).openapi(), ensure_ascii=False, indent=1)
            target.write_text(spec + "\n", encoding="utf-8", newline="\n")
            print(f"已导出 {target}")
        elif cmd == "model":
            model_from_env()
            print("已按 .env 登记模型提供方并设为问数理解、导入推断模型（密钥已加密存储，未打印）")
        elif cmd == "verify-history":
            import json

            from avelis import audit
            from avelis.db import session_factory
            from avelis.history import integrity

            session = session_factory()()
            try:
                session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
                report = integrity.verify(session)
            finally:
                session.rollback()
                session.close()
            with session_scope() as session:
                audit.record(
                    session,
                    None,
                    "history.verify",
                    "history",
                    None,
                    ok=report["ok"],
                    via="cli",
                    issue_count=report["issue_count"],
                    head=report["head"],
                    first_break=report["first_break"],
                )
            print(json.dumps(report, ensure_ascii=False, indent=1))
            raise SystemExit(0 if report["ok"] else 1)
        elif cmd == "purge-history":
            import json

            from avelis.history import retention

            days = int(argv[argv.index("--days") + 1]) if "--days" in argv else None
            try:
                result = retention.purge(retention_days=days, dry_run="--dry-run" in argv)
            except retention.PurgeRefused as exc:
                print(json.dumps(exc.report, ensure_ascii=False, indent=1))
                raise SystemExit("历史哈希链核验未通过，未执行清理") from exc
            print(json.dumps(result, ensure_ascii=False, indent=1, default=str))
            if result["status"] == "partial":
                raise SystemExit(2)
        elif cmd == "rotate-secret":
            import json

            from avelis import audit

            with session_scope() as session:
                result = rotate_secrets(session, dry_run="--dry-run" in argv)
                if not result["dry_run"] and result["total_rotated"]:
                    audit.record(
                        session,
                        None,
                        "security.rotate_secret",
                        "security",
                        via="cli",
                        total_rotated=result["total_rotated"],
                    )
            print(json.dumps(result, ensure_ascii=False, indent=1))
        elif cmd == "anonymize-user":
            import json

            from avelis.governance.anonymize import anonymize_user

            target = argv[1] if len(argv) > 1 else ""
            if not target:
                raise SystemExit("用法：uv run python -m avelis.bootstrap anonymize-user <username_or_id>")
            with session_scope() as session:
                try:
                    result = anonymize_user(session, target, actor=None)
                except (LookupError, ValueError) as exc:
                    raise SystemExit(str(exc)) from None
            print(json.dumps(result, ensure_ascii=False, indent=1))
        elif cmd == "admin":
            if get_settings().env.get("AVELIS_ADMIN_PASSWORD"):
                # 先检查：连到的元数据库不在本机就直接拒绝，不写入任何账号。随后每个写入步骤用的是各自的连接，
                # 写 admin 时还会在那条连接上再检查一次
                with session_scope() as session:
                    if not _connection_is_local(session):
                        raise SystemExit(LOCAL_ONLY)
            ensure_admin()
            ready = ensure_superadmin(reset_password=True)
            print(f"自动化管理员 {AUTOMATION_ADMIN} 已就绪（密码见 .env 的 AVELIS_DEMO_USER_PASSWORD，未打印）")
            print(
                f"超级管理员 {SUPERADMIN} 已就绪，拥有全部角色（密码见 .env 的 AVELIS_ADMIN_PASSWORD，未打印）"
                if ready
                else "未配置 AVELIS_ADMIN_PASSWORD，未创建超级管理员 admin"
            )
        else:
            print(__doc__)
            raise SystemExit(2)
    except ConfigError as exc:
        report_config_error(exc)
        raise SystemExit(2) from None


if __name__ == "__main__":
    main(sys.argv[1:])
