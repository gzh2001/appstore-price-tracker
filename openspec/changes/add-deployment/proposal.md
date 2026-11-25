## Why

MVP 要求通过 Docker Compose 启动，容器重建后数据库与配置不丢失（NFR-08），后端异常退出后旧任务能恢复或被标记中断（AC-20）。部署方式还直接决定“单个任务执行进程”和“默认仅绑定受信任网络”两条约束能否成立，所以单独成一个变更完成并验收。

## What Changes

- 镜像与编排（需求文档 §11.1）：`backend/Dockerfile`、`frontend/Dockerfile` 和根目录 `compose.yaml`；后端只向前端容器暴露 8000 端口，前端只向宿主机发布 `127.0.0.1:8080`。
- 反向代理：`deploy/nginx.conf` 把 `/api/` 代理到 `backend:8000` 并支持前端路由回退，前后端同源访问。
- 数据持久化：数据库放在命名卷 `appstore_data`，`config/` 只读挂载，容器重建后数据保留。
- 启动行为（§11.2）：容器启动时校验配置并执行数据库迁移，关键配置无法读取时明确失败。
- 安全与运维（NFR-11、§11.1）：非 root 运行、健康检查、镜像版本固定、日志轮转和资源限制；`.env.example` 提供配置样例，密钥不进仓库。
- 文档：根目录 `README.md`，含启动、配置、已知限制和备份方式。

## Capabilities

### New Capabilities

- `deployment`: Docker Compose 部署、数据持久化目录与容器启动行为。

### Modified Capabilities

无。

## Impact

- 新增两个 Dockerfile、`compose.yaml`、`deploy/nginx.conf`、`.env.example` 和 `README.md`；不改动业务代码，但可能需要为容器环境补充配置项。
- 前置变更为 [add-web-frontend](../add-web-frontend/proposal.md)，须先归档。
- 验收对应 AC-20、NFR-08 和 NFR-11。7 个 P0 变更全部归档后，按需求文档 §13.1 的 MVP 完成定义做整体验收。
