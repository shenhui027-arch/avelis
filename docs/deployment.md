# 部署指南

[English](deployment.en.md) | 简体中文 | [繁體中文](deployment.zh-TW.md)

本文说明如何把 Avelis 部署为一个可访问的服务：Docker Compose 一键部署、单容器运行、使用外部 PostgreSQL / Redis、不用 Docker 部署，以及升级、备份与排障。全部配置项见 [configuration.md](configuration.md)。

> 本文的部署编排（`deploy/docker/`，Compose 项目名 `avelis`）与本地开发用的演示环境（`deploy/demo/`，项目名 `avelis-demo`）相互独立：项目名、网络、数据卷都不同，部署不会重建或删除演示容器。

## 1. 部署形态

```mermaid
flowchart LR
  B[浏览器] -->|http://IP:端口| APP
  subgraph Compose[Compose 项目 avelis]
    CFG[config<br/>一次性：校验 avelis.toml]
    APP[app<br/>API + 前端静态资源<br/>单端口]
    W[worker<br/>采集、定时分析、清理]
    PG[(postgres<br/>元数据库)]
    RD[(redis<br/>Valkey)]
  end
  CFG -.口令.-> PG
  CFG -.口令.-> RD
  APP --> PG
  APP --> RD
  W --> PG
  W --> RD
  APP -->|只读账号| SRC[(被治理的数据库)]
  W -->|采集账号| SRC
```

- **config**：一次性容器。校验 `avelis.toml`，有错误就打印中文说明并退出（其余服务不会启动）；通过后把元数据库与 Redis 的口令交给内置的 postgres、redis 服务，所以口令只需要在 `avelis.toml` 里写一次。
- **app**：`python -m avelis.server`。同一端口提供 `/api`（接口，文档在 `/api/docs`）与构建好的前端（其他路径回退到 `index.html`，由前端路由处理）。启动时自动迁移元数据库、创建首个管理员。
- **worker**：`python -m avelis.jobs`。执行采集任务、定时采集与定时分析、超期历史清理。与 app 同一镜像、同一配置，单独一个容器。
  worker 启动后每轮向 Redis 写入 UTC ISO 时间心跳（`avelis:worker:heartbeat`，TTL 60 秒，正常退出时删除），可通过无需登录的 `GET /api/health/worker` 查询 `alive` 与 `last_seen`；心跳缺失或 Redis 不可用时返回 `false` 与 `null`，HTTP 状态始终为 200。
- **postgres**：元数据库（只支持 PostgreSQL，也存放问数智能体的会话状态）。
- **redis**：Redis 协议服务（镜像为 Valkey 8），用于任务唤醒、缓存、锁、令牌吊销，以及分析运行中的实时过程（推理文字与正在执行的工具，仅用于显示，自动过期）。

镜像由仓库根目录的多阶段 `Dockerfile` 构建：pnpm 构建前端 → uv 按锁文件安装后端依赖 → 运行镜像（Python 3.12，非 root 用户 `avelis`，UID 10001，带健康检查与中文字体）。

部署目录 `deploy/docker/` 里的文件：

| 文件 | 用途 |
|---|---|
| `avelis.example.toml` | 配置样例（带中文注释）。复制为 `avelis.toml` 后填写 |
| `compose.yaml` | 编排：config、app、worker、postgres、redis |
| `compose.external.yaml` | 叠加文件：使用外部 PostgreSQL / Redis 时停用内置服务 |
| `.env.example` | 可选的编排参数（对外端口、镜像名），不含应用配置 |

## 2. 用 Docker Compose 部署

### 2.1 前置条件

- Docker Engine 24+ 与 Compose v2.24+（Docker Desktop 亦可）。
- 内存：应用与 worker 合计约 1 GB，PostgreSQL 与 Redis 另计。
- 能从服务器访问被治理的数据库（采集账号、只读查询账号）与模型服务（如使用真实模型）。

### 2.2 复制配置样例

```bash
cd deploy/docker
cp avelis.example.toml avelis.toml
```

### 2.3 填写配置

用文本编辑器打开 `avelis.toml`，填写标为【必填】的 3 项（生成随机值：`openssl rand -hex 32`）：

| 配置 | 说明 |
|---|---|
| `[security] secret` | 主密钥，至少 16 个字符。加密数据源口令、模型密钥并签发登录令牌。**上线后不要更换**，否则已保存的口令与密钥无法解密 |
| `[database] password` | 元数据库口令。使用内置 postgres 时，它首次启动就用这个口令初始化 |
| `[redis] password` | Redis 口令。使用内置 redis 时，它用这个口令启动 |

`[bootstrap] initial_admin_password` 可选：未配置或留空时，首个管理员默认使用 `admin` / `123456`。新建的本地账号首次登录必须修改密码。显式填写时须为 12–128 个字符、不包含用户名、至少 4 种不同字符。用户名可通过 `initial_admin_username` 修改。

`bootstrap.auto_migrate` 与 `bootstrap.auto_init_admin` 默认均为 `true`，不写 `[bootstrap]` 段也会自动迁移并初始化管理员。MCP 默认开启，部署后可直接使用“设置 → MCP 接入”及 `/mcp`、`/oauth/*`、`/.well-known/*`，无需设置 `AVELIS_MCP_ENABLED=true` 或先填写对外地址。未配置 `AVELIS_PUBLIC_URL` 时，后端用请求经 uvicorn 处理后的 scheme、Host 与 ASGI `root_path` 推导 issuer 和资源地址；在完整授权与访问流程中保持同一主机名。若不需要 MCP，可显式设置 `AVELIS_MCP_ENABLED=false`。

其余各项（业务时区、登录时长、查询超时与行数上限、分析预算、日志级别、是否自动迁移等）都有默认值，按需修改。`avelis.toml` 含口令，请限制读取权限，并确保容器用户（UID 10001）能读到：

```bash
chmod 640 avelis.toml && sudo chgrp 10001 avelis.toml    # Linux；Docker Desktop 不需要
```

改端口（默认 8080）时，复制 `.env.example` 为 `.env` 并修改 `AVELIS_HTTP_PORT`。

### 2.4 启动

```bash
docker compose up -d --build
docker compose ps
```

首次启动会构建镜像（约数分钟，需要联网下载依赖；构建机要经代理上网时，先单独构建：`docker compose build --build-arg HTTP_PROXY=http://代理:端口 --build-arg HTTPS_PROXY=http://代理:端口`，代理只用于构建，不会写进镜像，再执行 `docker compose up -d`）。启动顺序：config 校验配置 → postgres、redis 就绪 → app 迁移元数据库、创建首个管理员、开始监听 → 就绪检查 `/api/health/ready` 通过后 app 变为 `healthy` → 启动 worker。

配置有误时 `docker compose up` 会提示 config 服务失败，用下面的命令查看哪一项、怎么改：

```bash
docker compose logs config
```

### 2.5 浏览器访问

编排默认只监听 `127.0.0.1`，在服务器本机浏览器打开 `http://127.0.0.1:8080`。未配置初始口令时，用默认 `admin` / `123456` 登录后在界面修改口令；显式配置了初始口令时，用该口令登录并按提示改密。从其他机器访问时，先修改默认管理员口令，再在 `.env` 把 `AVELIS_BIND_ADDRESS` 设为 `0.0.0.0` 或具体网卡地址，访问 `http://<服务器 IP>:8080`；生产环境建议放在 HTTPS 反向代理之后。之后在界面里依次：配置模型（设置 → 模型配置）→ 登记数据源并采集 → 建业务域与用户 → 发布口径。

### 2.6 常用操作

```bash
docker compose logs -f app worker                                  # 查看日志
docker compose run --rm app python -m avelis.config check          # 查看生效配置（口令脱敏）
docker compose exec app python -m avelis.bootstrap migrate         # 首次安装时手动迁移，已有站点见第 8 节
docker compose exec app python -m avelis.bootstrap init-admin      # 手动创建首个管理员
docker compose exec app python -m avelis.bootstrap verify-history  # 核验变更留底的哈希链
docker compose down                                                # 停止（保留数据卷）
```

修改 `avelis.toml` 后，用 `docker compose up -d --force-recreate` 让配置生效：它会重新运行 config 校验并重建全部容器（数据保留在数据卷）。只执行 `docker compose up -d` 不会重建已在运行的容器，新配置不生效。

- **改 Redis 口令**：直接改 `[redis] password` 后执行上面的命令即可（redis 随之用新口令重启）。
- **改元数据库口令**：内置 postgres 只在首次初始化时读取口令。先在库里改：`docker compose exec postgres psql -U avelis -d avelis -c "ALTER USER avelis PASSWORD '新口令'"`，再改 `[database] password` 并执行上面的命令。
- **不要改 `[security] secret`**：已保存的数据源口令与模型密钥都用它加密。

### 2.7 访问被治理的数据库

数据源的主机地址是从**容器内部**连接的：

- 数据库在其他服务器上：直接填它的主机名或 IP。
- 数据库在部署 Avelis 的同一台机器上：填 `host.docker.internal`（Compose 已为 Linux 配好 `host-gateway` 映射；Docker Desktop 自带）。不要填 `127.0.0.1`，那是容器自己。
- 数据库也在 Docker 里：可以把它所在的网络加到 `app` 与 `worker`（Compose 覆盖文件里的 `networks`），再用服务名访问。

## 3. 使用外部 PostgreSQL / Redis

1. 在外部 PostgreSQL 建好库与账号（账号需要能在该库建表与模式；智能体会话状态存放在模式 `avelis_agent`）。
2. 在 `avelis.toml` 的 `[database]`、`[redis]` 填外部服务的地址、端口、账号、口令（以及 `sslmode`、`ssl`）。
3. 叠加 `compose.external.yaml` 启动，内置的 postgres、redis 不再启动：

   ```bash
   docker compose -f compose.yaml -f compose.external.yaml up -d --build
   ```

   也可以在 `.env` 写 `COMPOSE_FILE=compose.yaml:compose.external.yaml`（Windows 用分号），之后照常 `docker compose up -d`。只有一个用外部服务时，删掉 `compose.external.yaml` 里另一个服务的配置。

## 4. 单容器运行

已有外部 PostgreSQL 与 Redis 时，可以只运行镜像：

```bash
docker build -t avelis:1.13.0 .                       # 在仓库根目录构建
docker run -d --name avelis -p 8080:8000 \
  -v "$PWD/avelis.toml:/etc/avelis/avelis.toml:ro" \
  -v avelis-skills:/var/lib/avelis/skills \
  avelis:1.13.0
docker run -d --name avelis-worker --no-healthcheck \
  -v "$PWD/avelis.toml:/etc/avelis/avelis.toml:ro" \
  -v avelis-skills:/var/lib/avelis/skills \
  avelis:1.13.0 python -m avelis.jobs
```

镜像默认读取 `/etc/avelis/avelis.toml`；镜像自带的健康检查针对 API，worker 容器用 `--no-healthcheck` 关闭。`[database]`、`[redis]` 写外部服务的地址；`[bootstrap] auto_migrate`、`auto_init_admin` 默认均为 `true`，可省略。也可以不挂载配置文件，全部用 `-e AVELIS_*` 环境变量传入。
技能包保存在 `[skills] dir`（默认 `/var/lib/avelis/skills`）。Compose 将命名卷 `skills` 同时挂载到 `app` 与 `worker`。多实例部署须让所有 app 和 worker 共享同一存储目录，并确保它们拥有读写权限。若更改存储路径，挂载位置也须同步调整。

## 5. 反向代理与 HTTPS

生产环境建议在前面放一个反向代理（Nginx、Caddy、云负载均衡）终止 HTTPS，并保持 `AVELIS_BIND_ADDRESS` 的默认值 `127.0.0.1` 只让本机代理访问。登录失败限流按“账号 + 来源地址”计数；MCP 未配置对外地址时还要使用正确的外部 scheme 与 Host。代理须保留 Host（含端口），传递 `X-Forwarded-For` 与 `X-Forwarded-Proto`，并把代理地址写进 `avelis.toml` 的 `[server] forwarded_allow_ips`（或 `AVELIS_FORWARDED_ALLOW_IPS`，只写可信代理，`"*"` 表示全部信任）。`python -m avelis.server` 默认将代理头处理放在 ASGI 应用内，从而在 `X-Forwarded-For` 生效前保留直连代理对端 IP 给 Forward Auth 校验；若脱离 `avelis.server` 直接启动 `uvicorn`，请加 `--no-proxy-headers` 或为 Forward Auth 配置 `X-Forwarded-Auth-Secret`。也可直接把 `[server] public_url`（`AVELIS_PUBLIC_URL`）设为用户实际访问的地址（如 `https://avelis.example.com`）。后端不额外信任 `X-Forwarded-Host` 等转发头；使用路径前缀时须正确设置 ASGI `root_path` 并让代理保留相应公开路径。

Nginx 示例（同步分析接口最长等待约 7 分钟，读超时要留足）：

```nginx
location / {
    proxy_pass http://127.0.0.1:8080;
    proxy_set_header Host $http_host;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_read_timeout 600s;
    client_max_body_size 10m;
}
```

## 6. 不用 Docker 部署

适用于已有 Python 3.12、Node.js 24 与 pnpm 的服务器。裸机安装还需准备 [Pillow 构建依赖](development.md#前置条件)。

```bash
# 1. 构建前端
cd frontend
pnpm install --frozen-lockfile
pnpm build                                   # 产物在 frontend/dist

# 2. 安装后端
cd ../backend
uv sync --frozen --no-dev

# 3. 配置：复制样例并填写，另外取消注释 [server] 的 host、port、frontend_dir
cp ../deploy/docker/avelis.example.toml /etc/avelis/avelis.toml
#    [server] host = "0.0.0.0"、port = 8000、frontend_dir = "frontend/dist"
#    [database] / [redis] 填实际地址

# 4. 检查配置并启动（/etc/avelis/avelis.toml 会被自动读取；其他位置用 AVELIS_CONFIG 指定）
uv run python -m avelis.config check
uv run python -m avelis.server               # API + 前端，单端口；按配置自动迁移与创建管理员
uv run python -m avelis.jobs                 # worker，另起一个进程
```

两个进程建议交给 systemd 或其他进程管理器托管并设置自动重启。

## 7. 离线交付（服务器不能访问外网）

> 已有站点请先看第 7.1 和第 8 节，在备份和停写前不要启动新镜像。

镜像是自包含的：前端构建产物、全部 Python 依赖、中文字体与 tiktoken 编码表都在构建时装进镜像，运行镜像里没有 uv / pnpm，启动与运行时不会下载任何依赖。服务器不能访问外网时，在能联网的机器上构建并导出镜像，拷到服务器导入：

```bash
# 联网机器（仓库根目录）
docker build -t avelis:1.13.0 .
docker pull postgres:18-alpine
docker pull valkey/valkey:8-alpine
docker save avelis:1.13.0 postgres:18-alpine valkey/valkey:8-alpine | gzip > avelis-1.13.0-images.tar.gz   # 约 260 MB

# 服务器（把镜像包与 deploy/docker 目录拷过去）
docker load -i avelis-1.13.0-images.tar.gz
cd deploy/docker
cp avelis.example.toml avelis.toml   # 填写
docker compose up -d --no-build --pull never
```

`--no-build --pull never` 保证只使用已导入的镜像，缺镜像时直接报错，而不会尝试联网。使用外部 PostgreSQL 或 Redis 时，归档只需包含实际启用的镜像，不必打包已停用的内置依赖。

**架构与跨平台打包**：最简单的做法是在与目标服务器相同 CPU 架构的机器上构建并打包。若必须在其他架构的宿主机上跨平台打包（例如在 arm64 机器上为 x86_64 服务器出包），应用镜像构建与所有启用的内置依赖拉取都必须显式指定**同一个**目标平台，避免出现 `amd64` 应用混配 `arm64` 数据库或缓存的混合归档：

```bash
# 跨平台打包示例（目标服务器为 linux/amd64）
docker build --platform=linux/amd64 -t avelis:1.13.0 .
docker pull --platform=linux/amd64 postgres:18-alpine
docker pull --platform=linux/amd64 valkey/valkey:8-alpine

# 打包前在干净的目标架构镜像库中核对每个待导出镜像的架构，确认全部一致后再用普通 docker save 导出（无需依赖较新 Docker API 的 docker save --platform）
for img in avelis:1.13.0 postgres:18-alpine valkey/valkey:8-alpine; do
  docker image inspect --format '{{.Os}}/{{.Architecture}} {{.Id}}' "$img"
done
docker save avelis:1.13.0 postgres:18-alpine valkey/valkey:8-alpine | gzip > avelis-1.13.0-images.tar.gz
```

### 7.1 离线升级已有站点

**已有站点先按第 8 节安排维护。** 第 7 节整栈启动命令仅用于新装。跨版本构建请为每个提交使用独立镜像标签，保留旧镜像及其 ID。

已有站点保留原来的 `deploy/docker` 目录与 `.env` 时，Compose 优先使用 `.env` 里非空的 `AVELIS_IMAGE`。早期版本的样例（如 v1.0.11）把它写死成当时的版本号，导入新镜像不会改变这一项：旧镜像还在本机时，服务会继续用旧镜像启动，健康检查照样通过；旧镜像已删除时则因缺镜像报错。停机前、启动后各检查一次：

```bash
cd deploy/docker
# 停机前：在与正式启动相同的目录、环境和参数下，列出实际要用的镜像
docker compose config --images
# 结果里的 avelis 镜像应与本次导入的版本一致（如 avelis:1.13.0）。不一致时只改 .env 里的 AVELIS_IMAGE 这一行
# （或删掉它，使用 Compose 的默认值），不要用样例覆盖整个 .env 或 avelis.toml

# 按第 8 节完成停写、备份、迁移与分批启动后，再执行下列检查
# 启动后：核对 app 与 worker 实际运行的镜像 ID，应与导入的镜像相同
docker compose ps --format '{{.Service}} {{.Image}}'
docker image inspect --format '{{.Id}}' avelis:1.13.0
docker inspect --format '{{.Name}} {{.Image}}' $(docker compose ps -q app worker)
```

最后在界面上手动采集一个数据源，确认 worker 能领取并执行任务。

## 8. 升级

**跨 0040 必须安排维护窗口，禁止新旧进程混跑。** 0040 将全部看板历史版本中卡片顶层的 `kind` 和 `preference` 移入 `presentation`。v1.9.0 的 worker 刷新看板时仍会读取 `card["kind"]`，迁移后领取任务会失败。Compose 的启动依赖和迁移锁均不会停止已在运行的旧 worker。Kubernetes 部署请按[专用步骤](deploy-kubernetes.md)操作。

| 构建 | Alembic head | 从上一行升级时的变化 |
|---|---|---|
| v1.9.0 | `0039_analysis_request_key` | 旧版卡片格式 |
| v1.9.1 | `0041_dashboard_widgets` | 经过 `0040_dashboard_surfaces`，再拆分多组件卡片 |
| v1.10.0–v1.12.0 | `0042_dashboard_presentation` | 补齐历史卡片坐标，转换分析检查点 |
| v1.13.0 | `0044_session_revocations` | 经 `0043_client_action_receipts` 新增操作回执，再持久化会话吊销记录 |

从 v1.12.0（0042）升级至 v1.13.0 会依次执行 0043、0044。可从 0039 或 0041 直接迁移到目标版本，无需启动中间版本。升级前按当前起点在隔离环境演练迁移和恢复，核对目标镜像的摘要和迁移文件。同名的 `avelis:1.13.0` 镜像可能来自不同构建。

**升级至 `0044_session_revocations`。** 0043 新增客户端操作回执。0044 在元数据库新增 `session_revocation`，仅保存退出或续期时吊销的凭证编号和 UTC 过期时间，worker 分批清理过期记录。按下文停写、备份并迁移后，再启动新版 app 和 worker。升级前仅在 Redis 中的吊销记录不会回填，保留旧缓存直至相应凭证全部过期。验收时用测试账号续期一次，确认旧凭证返回 401，新凭证仍可访问。

回退会丢失吊销记录。只要仍有未过期的记录，0044 就会拒绝降级。请保持停写，待记录过期后再回退，避免已退出的会话恢复访问。

### 8.1 停写和排空

1. 保存旧镜像、配置、主密钥和调度设置，准备好目标镜像。关闭外部流量（包括 API 和 MCP），保留运维通道。暂停外部触发器和定时采集、分析、看板刷新，等在途请求结束。内置调度随 worker 运行，关闭入口后仍可能入队。
2. 保留旧 worker 处理已有任务。在元数据库执行以下只读查询，记录版本，等第二条查询返回零行。Redis 队列长度和汇总心跳都不能证明已排空。

   ```sql
   SELECT version_num FROM alembic_version;
   SELECT id, kind, status, worker_id, lease_until FROM job WHERE status IN ('queued', 'running');
   ```

3. 停掉连接该库的所有旧 app 和 worker（含其他主机、手动进程和副本），暂停可能拉起它们的进程管理器。在 `deploy/docker` 下执行下列命令，确认无旧实例，再复查上面的 SQL。若还有任务或旧进程，先在原版本上查清并排空，暂停升级。确认停写后按第 9 节做配对备份。

   ```bash
   docker compose stop app worker
   docker compose ps --all app worker
   ```

### 8.2 迁移和恢复服务

保持 PostgreSQL 和 Redis 可用。将 `.env` 的 `AVELIS_IMAGE` 指向准备好的目标镜像，在 `avelis.toml` 的 `[bootstrap]` 下设置 `auto_migrate = false`，由一个一次性容器执行迁移。外部服务沿用第 3 节的叠加参数。每一步成功后再继续，失败时保持停写并按第 9 节恢复。

```bash
docker compose config --images
docker compose run --rm --no-deps --pull never app python -m avelis.bootstrap migrate
# 复查 alembic_version 与目标 head 一致，再启动 app
docker compose up -d --no-deps --no-build --pull never --force-recreate --wait app
curl -fsS http://127.0.0.1:8080/api/health/ready
```

按实际监听地址和端口检查，等待 HTTP 200 且 `current` 和 `head` 都等于预期版本。仅在关闭自动迁移时该接口才返回版本。确认 app 镜像 ID 正确且旧进程已退出，再启动 worker。

```bash
docker compose up -d --no-deps --no-build --pull never --force-recreate worker
```

按 7.1 核对所有实例的镜像 ID。管理员通过 `GET /api/system/status` 查看活跃 worker。用测试副本确认升级前的看板和新建看板均能打开、刷新、恢复历史版本，核对布局与数据。保留 `auto_migrate = false` 时，后续升级也需显式迁移。

刷新任务可能在部分卡片失败时仍返回 `job.status = succeeded`。请手动刷新含数据卡片的测试看板，将下方 `<job_id>` 替换为刷新接口返回的任务 ID。核对 `worker_id` 属于新版实例，两个状态均为 `succeeded`，`cards_total` 大于零且 `cards_failed` 为零，再恢复调度和流量。

```sql
SELECT worker_id, status, result->>'status' AS refresh_status,
       result->>'cards_total' AS cards_total, result->>'cards_failed' AS cards_failed
FROM job WHERE kind = 'dashboard_refresh' AND id = '<job_id>';
```

## 9. 备份与恢复

**升级失败时，不要只切回旧镜像或直接降级数据库。** 0039 无法表示部分新布局，0040 的降级可能被拒绝。恢复会丢失备份后的写入，先保留失败现场和日志。

停写后，同批备份完整 PostgreSQL 元数据库（含 `avelis_agent`）、技能卷（含隐藏的 `.versions`）和配置（`avelis.toml`、`.env`）。使用对象存储时快照整个技能前缀，包含 `versions/` 和 `published/`。妥善保存原 `[security] secret`，否则无法解密已存口令。记录镜像 ID、数据库版本和备份编号，在隔离环境验证可恢复性。

只有确认数据库已回到迁移 `0026` 之前且技能表均已不存在时，才可将旧技能卷移出使用路径，并另行保留整个卷。

```bash
# 内置 PostgreSQL 备份示例，在本批专用的受保护目录保存文件
docker compose exec -T postgres pg_dump -U avelis -d avelis -Fc > avelis.dump
```

恢复时保持入口和调度关闭，停止所有新旧 app、worker 和迁移进程。将数据库备份还原到空库，技能备份还原到空卷或独立前缀。以下示例假设已准备好名为 `avelis_restore` 的空库。

```bash
docker compose exec -T postgres pg_restore -U avelis -d avelis_restore --exit-on-error < avelis.dump
```

恢复到新的 Compose 命名卷时，在 Compose 配置中将 app 和 worker 的技能挂载都指向该卷。仅修改 `[skills] dir` 不会切换卷。

核对原数据库版本和技能文件后，恢复旧配置与密钥，指向已还原的库和技能存储，固定原镜像并关闭自动迁移。跳过迁移命令，按 8.2 的顺序重建 app、核对版本、再重建 worker。确认旧看板数据、历史版本、技能和任务正常后再恢复调度和流量。

## 10. 排障

| 现象 | 排查 |
|---|---|
| `docker compose up` 报 `bind source path does not exist: …avelis.toml` | 还没有复制配置样例，执行 `cp avelis.example.toml avelis.toml` |
| `service "config" didn't complete successfully` | 配置有误：`docker compose logs config` 列出每一项问题与修改方法 |
| app 一直不是 `healthy` | `docker compose logs app`；`/api/health/ready` 会给出元数据库或 Redis 哪一项不通 |
| 登录页能打开但没有管理员 | 查看 app 日志：检查 `auto_init_admin` 是否启用、显式配置的初始口令是否合规、是否有同名用户冲突或元数据库错误。修正后执行 `docker compose exec app python -m avelis.bootstrap init-admin`；初始口令留空时使用默认 `123456` |
| 内置 postgres 报口令错误 | 内置 postgres 只在**首次**初始化时使用口令；之后改了 `[database] password`，需要先在库里 `ALTER USER avelis PASSWORD '…'` |
| 采集或问数连不上数据库 | 数据源地址是从容器里连接的，见 2.7 |
| 更换 `secret` 后数据源报口令错误 | 已保存的口令无法用新密钥解密：换回原密钥，或在数据源详情里重新填写口令 |
