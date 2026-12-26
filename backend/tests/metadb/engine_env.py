"""给真实引擎测试提供显式配置的服务，或只在 --metadb-docker 下创建临时服务。"""

from __future__ import annotations

import os
import secrets
import subprocess
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

_DEMO = Path(__file__).resolve().parents[3] / "deploy" / "demo"
_PORTS = {"hive": 10000, "spark": 10000, "tidb": 4000, "trino": 8080}


class _Endpoint(dict):
    """pytest 会显示夹具的 repr，避免在失败回溯中带出 LDAP 口令。"""

    def __repr__(self) -> str:
        return repr({k: v for k, v in self.items() if k != "password"})

    __str__ = __repr__


def configured_engine(name: str) -> dict:
    prefix = f"AVELIS_{name.upper()}_TEST_"
    port = os.environ.get(prefix + "PORT")
    if not port:
        pytest.skip(f"未设置 {prefix}PORT：先启动 deploy/demo/{name}/compose.yaml 或使用 --metadb-docker")
    endpoint = _Endpoint(host=os.environ.get(prefix + "HOST", "127.0.0.1"), port=int(port))
    if name == "hive":
        endpoint.update(
            auth=os.environ.get(prefix + "AUTH", "NONE"),
            user=os.environ.get(prefix + "USER", ""),
            password=os.environ.get(prefix + "PASSWORD", ""),
        )
    return endpoint


def _wait_for_sql(name: str, endpoint: dict, execute: Callable) -> None:
    # 端口监听早于 SQL 服务可用。Trino 还要等 pg Catalog 连上独立源库。
    sql = "SHOW SCHEMAS FROM pg" if name == "trino" else "SELECT 1"
    deadline = time.monotonic() + 180
    while True:
        try:
            execute(endpoint, sql)
            return
        except Exception as exc:
            if time.monotonic() >= deadline:
                raise RuntimeError(f"{name} 未通过 SQL 就绪检查（{type(exc).__name__}）") from None
            time.sleep(2)


@contextmanager
def docker_engine(name: str, execute: Callable) -> Iterator[dict]:
    """每个模块只启动该引擎及其依赖，元数据库由 metadb 夹具管理。"""
    target = _PORTS[name]
    # 端口在本机访问。远程上下文的同号端口可能属于另一个项目。
    daemon = subprocess.check_output(
        ["docker", "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"], text=True, timeout=15
    ).strip()
    if not daemon.startswith(("unix://", "npipe://")):
        raise RuntimeError("--metadb-docker 仅适用于本机 Docker 引擎")
    project = f"avelis-metadb-{name}-{secrets.token_hex(8)}"
    folder = _DEMO / name
    excluded = ("COMPOSE_", "AVELIS_", "HIVE_", "SPARK_", "TIDB_", "TRINO_")
    env = {k: v for k, v in os.environ.items() if not k.startswith(excluded)}
    env.update(
        COMPOSE_DISABLE_ENV_FILE="1",
        HIVE_AUTH="LDAP",
        HIVE_LDAP_PASSWORD=secrets.token_hex(24),
        TRINO_VERSION="482",
        TRINO_SOURCE_PG_PASSWORD=secrets.token_hex(24),
        TRINO_SOURCE_PG_PORT="0",
    )
    env[name.upper() + "_PORT"] = "0"
    # 即使不启动示例 meta-pg，Compose 仍会解析其必填变量。
    env[name.upper() + "_META_PG_PASSWORD"] = secrets.token_hex(24)

    def compose(*args: str) -> str:
        return subprocess.check_output(
            ["docker", "compose", "-p", project, "-f", "compose.yaml", *args],
            cwd=folder,
            env=env,
            text=True,
            timeout=1800 if args[0] == "up" else 90,
        ).strip()

    if compose("ps", "--all", "--quiet"):
        raise RuntimeError(f"临时项目 {project} 已存在")
    try:
        compose("up", "-d", "--quiet-pull", name)
        host, _, port = compose("port", name, str(target)).rpartition(":")
        if host != "127.0.0.1" or not port.isdigit() or not 0 < int(port) <= 65535:
            raise RuntimeError(f"{name} 没有独立的本地端口")
        endpoint = _Endpoint(host=host, port=int(port))
        if name == "hive":
            endpoint.update(auth="LDAP", user="admin", password=env["HIVE_LDAP_PASSWORD"])
        _wait_for_sql(name, endpoint, execute)
        yield endpoint
    finally:
        compose("down", "--volumes", "--timeout", "20")
