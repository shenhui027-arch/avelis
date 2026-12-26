# ADR 0031：技能对象存储、优雅关停与 Kubernetes 部署

- 状态：已采纳（2026-12-03）。
- 发布版本：v1.8.0（M5）。
- 相关：ADR 0030（作业租约与多槽 worker）

## 背景

多副本部署还差三件事：

1. **技能存储**：技能包与解包文件存在本地目录。app 与 worker 需要共享同一个卷，这个卷还必须支持原子改名。Kubernetes 上这意味着 ReadWriteMany 存储，很多集群没有。
2. **关停**：进程退出时不释放数据库引擎、Redis 客户端和智能体状态连接池，滚动更新时连接只能等数据库端超时回收。
3. **迁移**：迁移在 app 启动时执行。多副本同时启动靠咨询锁排队，但升级失败和迁移耗时都会拖住 app 就绪，而且无法把迁移作为部署前的独立步骤。

## 决定

### 1. 技能存储：local 与 s3

- 新增配置 `[skills] storage`：
  - `local`：默认值，行为不变。
  - `s3`：兼容 S3 / MinIO。
- s3 模式下，版本归档写在 `{prefix}versions/<名称>/<版本>.zip`，用条件写入，避免同一版本被并发写两次，对象元数据里记下 sha256。上架时复制为 `{prefix}published/<名称>.zip`，下架时删除。
- 读取时下载到本地缓存目录，先校验 sha256，再用与上传相同的路径校验规则解包。之后的读取都走缓存，缓存删掉会重新下载。
- 访问密钥属于敏感配置，不出现在日志与配置导出中。不配密钥时使用云环境默认凭据，例如 Kubernetes 服务账号绑定的角色。

### 2. 优雅关停

- 新增进程级关闭登记 `avelis.lifecycle`。数据库引擎、Redis 客户端、智能体状态连接池各自登记关闭函数，按逆序执行，单个失败不影响其他。
- app 的 lifespan 结束时调用。uvicorn 的优雅关停时间取配置 `shutdown_grace_seconds`，默认 20 秒。
- worker 的停止流程见 ADR 0030。

### 3. 迁移是独立步骤

- `python -m avelis.bootstrap migrate` 作为部署前的迁移入口。
- `auto_migrate = false` 时，app 不在启动时迁移；就绪检查会比较数据库的迁移版本与代码的 head，不一致时返回 503，并在 failed 里写 `migrations`。滚动更新时，新副本在迁移完成前不会接流量。
- Docker Compose 部署保持 `auto_migrate = true`，行为不变。

### 4. Helm Chart

`deploy/helm/avelis` 提供以下内容：

- app 与 worker 两个 Deployment：
  - 默认各 2 个副本；
  - app 滚动更新时不减少可用副本，并配了存活与就绪探针；
  - 两者都配了 PodDisruptionBudget。
- 迁移 Job：作为 `pre-install` / `pre-upgrade` 钩子先于新版本运行。
- avelis.toml 放在 ConfigMap，数据库、Redis、主密钥等放在 Secret（可引用已有 Secret）。
- 容器以非 root 用户运行，根文件系统只读。
- 技能存储：
  - 选 s3：注入对象存储配置；
  - 选 local：必须提供 ReadWriteMany 的持久卷；
  - 两者都不满足时，模板直接报错。

Chart 不内置 PostgreSQL 与 Redis，使用外部服务。首次启动仍会创建 admin/123456。首次改密策略更新后，所有新建本地账号（包括使用默认口令的管理员）必须先修改密码才能进入业务页面。部署步骤见 `docs/deploy-kubernetes.md`。

## 后果

- 选择 s3 存储的部署不再需要共享卷，app 与 worker 可以分布在不同节点。
- 本地缓存不需要持久化：重建 Pod 后，第一次读取某个技能版本会重新下载。
- 迁移失败时，Helm 升级停在钩子这一步，旧版本的 Pod 继续服务。迁移不可逆时，回滚前要先恢复数据库备份。
- CI 增加 `helm lint` 与 `helm template` 检查。
