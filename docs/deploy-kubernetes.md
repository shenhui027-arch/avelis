# 在 Kubernetes 上部署 Avelis

Chart 位于 `deploy/helm/avelis`。app 和 worker 默认各运行两个副本。选用 S3 时，Pod 可以调度到不同节点，丢失本地缓存后会从对象存储重新下载对应的技能版本。

## 准备外部服务

准备 Helm 3、可用的 Kubernetes 命名空间、集群能够拉取的 Avelis 镜像，以及以下服务。

- **PostgreSQL 18** 保存元数据与 LangGraph 检查点。连接账号需要在目标库执行 Alembic 迁移并创建 `avelis_agent` 模式。连接串使用 `postgresql+psycopg://`。
- **Redis 或 Valkey** 提供缓存、队列和 worker 心跳。准备带库号的 `redis://` 或 `rediss://` 连接串。
- **技能存储二选一**。S3 或 MinIO 需要预建 bucket，并允许指定前缀下的 GetObject、PutObject、DeleteObject 和上架复制。使用 local 时，准备同一命名空间内已绑定的 ReadWriteMany PVC，确认 UID/GID 10001 可写。已有技能的安装应继续使用原存储，直至另行完成归档及元数据的转存。切换后端不会自动搬运技能。

## 创建 Secret

以下命令从仓库根目录执行，示例 release 和命名空间都叫 `avelis`。先把两个完整连接串及至少 16 个字符的应用主密钥分别放入三个受控文件，每个文件只含原值，末尾不要加换行。已有部署请沿用原主密钥。

```sh
kubectl create namespace avelis
kubectl -n avelis create secret generic avelis-runtime \
  --from-file=AVELIS_DATABASE_URL=/secure/avelis/database-url \
  --from-file=AVELIS_REDIS_URL=/secure/avelis/redis-url \
  --from-file=AVELIS_SECRET=/secure/avelis/master-key
```

使用静态 S3 凭据时，在创建命令里一并传入 `--from-file=AVELIS_SKILLS_S3_ACCESS_KEY=/secure/avelis/s3-access-key` 和 `--from-file=AVELIS_SKILLS_S3_SECRET_KEY=/secure/avelis/s3-secret-key`。使用工作负载身份（如 IRSA）时省略这两个键，并指定已配置身份的 ServiceAccount。三个进程共用这个 Secret。也可将 `existingSecret` 留空，通过 Helm 的 `--set-string secrets.<键>=...` 或 `--set-file secrets.<键>=...` 提供值，由 Chart 创建 Secret。这种方式会把传入的值保存在 Helm release 记录中。

## 安装与升级

将下面的非敏感值保存为 `avelis-values.yaml`。把镜像仓库和 bucket 替换为实际名称。省略镜像 tag 时取 Chart 的 appVersion。使用 MinIO 时另填 `skills.s3.endpoint`，例如 `https://minio.example.org`。

```yaml
image:
  repository: registry.example.org/platform/avelis
existingSecret: avelis-runtime
skills:
  storage: s3
  s3:
    bucket: platform-skills
    region: us-east-1
    prefix: avelis/skills/
```

使用共享卷时，把上面的整个 `skills` 节替换为下面的内容。

```yaml
skills:
  storage: local
  persistence:
    existingClaim: avelis-skills-rwx
```

```sh
helm install avelis ./deploy/helm/avelis -n avelis -f avelis-values.yaml --wait --timeout 15m
kubectl -n avelis rollout status deployment/avelis-app
kubectl -n avelis rollout status deployment/avelis-worker
kubectl -n avelis port-forward service/avelis 8080:80
```

在另一终端访问 `http://localhost:8080/api/health/ready`。依赖可用且数据库版本匹配时返回 200，响应中的 `current` 和 `head` 分别是数据库和镜像中的 Alembic 版本。首次安装在库内没有启用的管理员时创建 **admin / 123456**，首次登录时必须修改口令。集群内能访问 Service 的任何来源都能用这组口令登录，启用 Ingress 或以其他方式让集群外访问之前，先登录修改口令。也可以在 Secret 中加入键 `AVELIS_INITIAL_ADMIN_PASSWORD`（12–128 个字符，至少 4 种不同字符，不含用户名），首个管理员改用这个口令创建，首次登录时须修改。

## 跨版本升级

**跨 0040 前必须停掉旧 app 和 worker。** v1.9.0（`0039_analysis_request_key`）的 worker 依赖卡片顶层的 `kind`。`0040_dashboard_surfaces` 将其移入 `presentation`，旧 worker 继续领取看板刷新任务会失败。v1.9.1 的 head 是 `0041_dashboard_widgets`，v1.10.0是 `0042_dashboard_presentation`。从 0039 可直接升级到目标 head，从 0041 升到 0042 只执行最后一步。两条路径都应先在隔离环境演练升级与恢复。

**从 v1.12.0 升级至 v1.13.0。** 迁移 Job 依次执行 `0043_client_action_receipts` 和 `0044_session_revocations`。启动新 Pod 前确认元数据库已到 0044。保留原 Redis 数据直至升级前已吊销的凭证全部过期。仍有未过期的吊销记录时，0044 会拒绝降级。参见[升级与恢复说明](deployment.md#8-升级)。

### 维护窗口内停写

1. 记录 `helm history avelis -n avelis` 中的正常发布序号、镜像摘要、原副本数、values、Secret 版本及调度设置。在 `avelis-values.yaml` 中显式指定目标 `image.tag`，使用唯一构建标签。Chart 的默认 `appVersion` 为 `1.13.0`，无法区分同标签重建的镜像。
2. 关闭外部入口和集群内业务调用，保留运维通道。暂停外部触发器和定时采集、分析、看板刷新，等在途请求结束。内置调度运行在 worker 中，保留旧 worker 排空存量任务时仍要检查是否有新任务。按[部署指南第 8.1 节](deployment.md#81-停写和排空)查询元数据库，记录版本，等 `queued` 和 `running` 任务都清零。
3. 暂停会自动恢复副本的控制器（如 HPA 或 GitOps 同步）。按下列示例缩容，等待旧 Pod 全部退出，包括处于 `Terminating` 的 Pod。对连接同一元数据库的其他 release 和集群外进程也要停写。

   ```sh
   kubectl -n avelis scale deployment/avelis-app deployment/avelis-worker --replicas=0
   kubectl -n avelis get pods -l 'app.kubernetes.io/instance=avelis,app.kubernetes.io/component in (app,worker)'
   ```

4. 再查任务和租约。若仍有任务或旧进程，先用原版排查并排空，暂停升级。确认停写后，同批备份完整 PostgreSQL 元数据库（含 `avelis_agent`）和 RWX 技能卷（含 `.versions`）或 S3 技能前缀（含 `versions/` 和 `published/`）。安全保存旧配置及原 `AVELIS_SECRET`，核对备份可还原。

### 单次迁移与验证

Chart 的 `pre-upgrade` 迁移 Job 在更新 Deployment **之前**运行，不会主动缩容或排空旧 Pod。即使旧 app 就绪探针变为 503，worker 仍可领取任务。确认上述步骤完成后，只从一个发布端执行升级，保持流量和调度关闭。values 中应填写要恢复的副本数。

```sh
helm upgrade avelis ./deploy/helm/avelis -n avelis -f avelis-values.yaml --wait --timeout 15m
kubectl -n avelis rollout status deployment/avelis-app
kubectl -n avelis rollout status deployment/avelis-worker
kubectl -n avelis get pods -l app.kubernetes.io/instance=avelis -o custom-columns='POD:.metadata.name,IMAGE:.status.containerStatuses[*].imageID'
```

安装和升级时，Helm 先准备配置与凭据，再等待一个迁移 Job 执行 `python -m avelis.bootstrap migrate`。成功后删除 Job，再部署 app 和 worker，两者可以同时启动。不要再手动并行迁移。三个进程从同一路径 `/etc/avelis/avelis.toml` 读取配置。迁移失败时用 `kubectl -n avelis logs job/avelis-migrate` 查看日志，超时后先确认 Job 是否还在运行。任一步失败都保持停写，按下文恢复。

核对所有 Pod 的实际镜像摘要，确认没有旧实例。按安装步骤转发端口，检查 `/api/health/ready` 返回 200 且 `current`、`head` 与目标版本一致。`/api/health` 仅用于 app 存活探针，`/api/health/worker` 仅汇总心跳。管理员通过 `GET /api/system/status` 核对活跃 worker，手动刷新测试看板，按[部署指南第 8.2 节](deployment.md#82-迁移和恢复服务)核对 `job.worker_id` 和逐卡刷新结果。用测试副本验证旧看板和新建看板的打开、刷新与版本恢复，核对布局与数据后再恢复自动控制、调度和流量。

## 主要 values

| 键 | 默认值 | 用途 |
| --- | --- | --- |
| `image.repository`、`image.tag`、`image.pullPolicy` | `avelis`、appVersion、`IfNotPresent` | 三个进程共用的镜像 |
| `config` | 含 `[server]` 的 TOML 字符串 | 非敏感应用配置；也可通过 `--set-file config=path/to/avelis.toml` 提供。Pod 内监听 8000 |
| `existingSecret`、`secrets` | 空 | 引用已有 Secret，或为 Chart 创建的 Secret 提供值 |
| `skills.storage`、`skills.persistence.existingClaim` | `local`、空 | local 必填已有 RWX 卷名 |
| `skills.s3.bucket`、`skills.s3.prefix` | 空、`avelis/skills/` | s3 必填桶名。版本对象位于前缀下的 `versions/<name>/<v>.zip`，上架副本位于 `published/<name>.zip` |
| `skills.s3.endpoint`、`skills.s3.region` | 空 | 端点留空时使用 AWS 默认端点；区域可空 |
| `app.replicas`、`worker.replicas` | 均为 2 | 各自超过一个副本时创建 `minAvailable: 1` 的 PDB |
| `app.shutdownGraceSeconds` | 20 | Uvicorn 关停宽限期，0–300 秒。Pod 在此基础上多留 10 秒 |
| `worker.slots`、`worker.terminationGracePeriodSeconds` | 2、60 | 前者注入 `AVELIS_WORKER_SLOTS`，后者是 Pod 停止宽限期 |
| `app.resources`、`worker.resources` | 各请求 250m CPU、512Mi 内存，上限 2 CPU、2Gi 内存 | 分别配置容器资源 |
| `service.port`、`ingress.enabled` | 80、false | 启用 Ingress 时填写 `ingress.host`，可配置 `className` 和 `tls` |
| `serviceAccount.create`、`name`、`annotations` | false、空、空 | 引用预建账号时三个进程共用。选择由 Chart 创建账号时 app 与 worker 使用该账号，前置迁移 Job 使用命名空间的默认账号 |

所有容器以 UID/GID 10001 和只读根文件系统运行，`/tmp` 使用独立的 emptyDir。S3 模式还为每个 Pod 的技能缓存挂载 emptyDir。轮换外部 Secret 的值后，重新滚动 app 和 worker，使新进程读取新值。

## 回滚与卸载

**`helm rollback` 只恢复发布资源，不会降级数据库或还原技能文件。** 0039 无法表示部分新布局，不能依赖直接降级。恢复会丢失备份后的写入，请先保留失败现场和日志。

1. 继续关闭入口和调度，按上文把所有新旧 app、worker 缩至零，确认迁移 Job、Pod 和集群外写入进程都已停止。
2. 用升级前同一批备份还原元数据库和技能存储，核对 `alembic_version` 与旧镜像 head 一致，确认技能版本齐全。恢复原外部 Secret 和主密钥。检查旧 release 的 values 和连接信息确实指向已恢复的库及卷或前缀，且原镜像仍可按记录的摘要取得。
3. 用 `helm history avelis -n avelis` 核对升级前的正常发布序号，再执行 `helm rollback avelis <目标序号> -n avelis --wait`。检查副本数、实际镜像、就绪版本和任务归属，复查旧看板数据、历史版本及技能，全部正常后再恢复自动控制、调度和流量。

为供前置迁移 Job 使用，ConfigMap 和 Chart 自建的 Secret 都是早于 Job 创建的 hook 资源，卸载后可能保留。执行 `helm uninstall avelis -n avelis` 后，可按 release 名核对并清理其专属 ConfigMap 和自建 Secret。外部 Secret、RWX 卷、数据库和 S3 归档由各自所有者管理。
