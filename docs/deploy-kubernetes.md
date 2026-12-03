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

在另一终端访问 `http://localhost:8080/api/health/ready`。依赖可用且数据库版本匹配时返回 200，响应中的 `current` 和 `head` 分别是数据库和镜像中的 Alembic 版本。首次安装在库内没有启用的管理员时创建 **admin / 123456**，首次登录后请修改口令。集群内能访问 Service 的任何来源都能用这组口令登录，启用 Ingress 或以其他方式让集群外访问之前，先登录修改口令。也可以在 Secret 中加入键 `AVELIS_INITIAL_ADMIN_PASSWORD`（12–128 个字符，至少 4 种不同字符，不含用户名），首个管理员改用这个口令创建，首次登录时须修改。

升级前备份 PostgreSQL，更新 values 中的镜像版本，再执行：

```sh
helm upgrade avelis ./deploy/helm/avelis -n avelis -f avelis-values.yaml --wait --timeout 15m
```

安装和升级时，Helm 先准备配置与凭据，再等待迁移 Job 执行 `python -m avelis.bootstrap migrate`。成功后删除 Job，再部署 app 和 worker。迁移失败时发布停止，可以用 `kubectl -n avelis logs job/avelis-migrate` 查看失败原因。三个进程从同一路径 `/etc/avelis/avelis.toml` 读取配置。

app 的存活探针访问 `/api/health`。就绪探针另行检查数据库、Redis 和 Alembic 版本。升级跨越 Alembic 版本时，旧 app Pod 在迁移完成后可能全部返回 503，直至新版副本就绪。请为这类升级安排维护窗口。worker 的心跳接口汇总多个实例，无法判断指定 Pod 是否存活，因此 worker 使用 Kubernetes 进程退出后的重启机制，不配置 HTTP 或心跳存活探针。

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

用 `helm history avelis -n avelis` 查找目标发布序号。如果升级进行了不可逆迁移，先安排停写、停止访问新库的 app 和 worker，再从升级前的备份恢复数据库。确认数据库版本与目标镜像的 head 一致，再执行 `helm rollback avelis <目标序号> -n avelis --wait`。Helm 回滚不执行数据库降级。

为供前置迁移 Job 使用，ConfigMap 和 Chart 自建的 Secret 都是早于 Job 创建的 hook 资源，卸载后可能保留。执行 `helm uninstall avelis -n avelis` 后，可按 release 名核对并清理其专属 ConfigMap 和自建 Secret。外部 Secret、RWX 卷、数据库和 S3 归档由各自所有者管理。
