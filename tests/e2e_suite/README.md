# Avelis 291 项回归

编号沿用原始用例，部分历史函数名描述的是当时的方案。断言以当前业务规则、权限和部署契约为准。T1 有 125 项，T2 有 124 项，T3 有 28 项，T4 有 14 项。完整验收使用同一份源码、同一进程顺序执行这四组，核对 JUnit 中 291 个唯一用例均通过，无跳过、错误或预期失败。

## 隔离环境

- 在包含 `.github`、`deploy`、`docs`、前后端和测试的临时源码副本中运行。保留工作树中的用例和变更，不带入个人 `.env`、演示数据和生产配置。不要设置 `AVELIS_E2E_BASE_URL`，外部模式会对目标服务执行写操作。
- 使用一次性 PostgreSQL 和 Valkey。PostgreSQL 需要支持 `pg_trgm`、建库、创建只读测试角色和迁移。Valkey 使用独立实例，配置至少 128 个空逻辑库，连接地址使用数字路径。每个应用分配独立逻辑库，不会清空已有库。测试结束后回收这两个临时实例即可。
- 仅在当前进程中注入测试专用 `AVELIS_DATABASE_URL`（`postgresql+psycopg`）、`AVELIS_REDIS_URL` 和随机 `AVELIS_SECRET`。不要传入生产连接、签名密钥、外部追踪地址或模型密钥。关闭外部追踪，测试内的 OTLP 接收器只监听回环地址。
- 使用 Python 3.12 和 `backend/uv.lock` 的开发依赖。测试环境另需 Playwright Python、可启动的 Chromium / Edge / Chrome、OpenTelemetry SDK、FastAPI instrumentation、OTLP HTTP exporter 和 Helm 3。由后端虚拟环境的 Python 运行，子进程须可导入此副本中的 `avelis`。
- 在 `frontend` 用项目指定的 Node 和 pnpm 安装锁定依赖并执行 `pnpm build`。浏览器打开实际构建产物，发布门禁还会执行前端检查、测试和构建。

## 运行

以下 PowerShell 命令从临时副本根目录执行，假设已激活专用 Python 环境并注入上述临时参数。

```powershell
$env:AVELIS_E2E_MODE = 'live_pg'
$env:AVELIS_E2E_BASE_URL = ''
$env:AVELIS_ENV_FILE = Join-Path $PWD 'no-project-env'
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
$env:PYTHONPATH = "$PWD\tests\e2e_suite;$PWD\backend\src;$PWD\scripts;$PWD\backend;$env:PYTHONPATH"
$env:PYTEST_ADDOPTS = ''
$env:AVELIS_EVAL_OFFLINE = '1'
$env:AVELIS_E2E_EVAL_REPORT = ''
$env:OTEL_TRACES_EXPORTER = 'none'
$env:OTEL_METRICS_EXPORTER = 'none'
$env:OTEL_LOGS_EXPORTER = 'none'
$env:LANGSMITH_TRACING = 'false'
$env:LANGCHAIN_TRACING_V2 = 'false'
$env:CI = '1'
python -B -m pytest -v -p no:cacheprovider --tb=short --show-capture=no --durations=12 -rs -W error::pytest.PytestUnhandledThreadExceptionWarning -W error::pytest.PytestUnraisableExceptionWarning --junitxml regression.xml tests/e2e_suite
if ($LASTEXITCODE) { throw '回归执行未通过' }
```

未显式选择 `live_pg` 时默认使用离线模式，数据库专项会跳过。定位问题可使用 `-k` 指定用例，验收时移除筛选。缺少浏览器、缺少服务、用例未收集或带有跳过均不能算完整通过。

## 证据范围

- PostgreSQL、Valkey、迁移、HTTP、浏览器、队列、事件流与 OTLP 均在隔离环境执行。会验证首次改密、会话吊销、权限拒绝、行过滤、列脱敏、失败审计及回滚。
- 模型使用本地协议服务和仓库的确定性回放器，运行实际分析图、工具、Ask 评测及重新评分。分析总通过率门槛为 70%，探索和负例还需分别高于 12.5% 和 25%，Ask 回放要求全部通过。如要额外核验外部报告，可将上述 `AVELIS_E2E_EVAL_REPORT` 改为对应文件路径。提供路径后，还会校验该次外部评测报告。离线通过不能证明线上模型质量。
- 对象存储走 boto3 和本地 S3 协议服务。部分外部数据源用驱动替身校验只读与方言契约。Helm 验证本地存储与 S3 配置的 lint 和渲染。实际供应商、外部数据库集群、Kubernetes 和生产发布需独立验收。
