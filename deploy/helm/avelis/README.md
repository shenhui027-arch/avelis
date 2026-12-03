# Avelis Helm Chart

安装前指定外部 PostgreSQL、Redis/Valkey 的连接信息，并选择 S3 bucket 或已有 ReadWriteMany PVC。Secret、values、安装升级及数据库回滚步骤见 [Kubernetes 部署说明](../../../docs/deploy-kubernetes.md)。

app 的存活和就绪探针分别访问 `/api/health` 与 `/api/health/ready`。worker 的心跳接口汇总所有实例，不能用作单个 Pod 的存活判断，因此 worker 不配置存活探针；进程退出后由 Kubernetes 重启。
