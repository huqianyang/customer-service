# 在线教育智能客服系统（edu-customer-service）

尚硅谷 AI 全能开发课程实战项目：三后端（Python / FastAPI）+ 两前端（Vue 3）。

## 子工程

| 目录 | 说明 | 端口 | 进度 |
|---|---|---|---|
| `edu-service` | 业务服务（课程、订单、退费、工单） | 8001 | ✅ 阶段 1 完成 |
| `customer-service` | 对话服务（会话、转人工、实时推送） | 8000 | ✅ 阶段 2 完成（用 mock AI） |
| `ai-service` | 智能体服务（大模型、工具、知识库） | 8002 | 待开发 |
| `user-frontend` | 学员端 | 5173 | 待开发 |
| `admin-frontend` | 管理端 | 5174 | 待开发 |

## 本地启动（edu-service）

前提：已安装 Docker Desktop（需先启动）、uv。

```bash
# 1. 起数据库和缓存（PostgreSQL 16 + pgvector、Redis）
docker compose up -d postgres redis

# 2. 启动 edu-service，二选一（都占 8001 端口，不要同时开）：
#    a) 宿主机运行（开发时用，改代码后重启即可）
cd edu-service
uv run python -m edu_service.server
#    b) 容器运行（和服务器上的方式一致）
docker compose up -d --build edu-service
```

首次启动会自动建表并导入演示数据（219 门课、621 个班次、4 个账号和一批场景订单）。启动后访问：

- 健康检查：<http://127.0.0.1:8001/health>
- 接口文档（Swagger）：<http://127.0.0.1:8001/docs>，先调 `POST /api/v1/auth/demo-token`
  （例如 `{"user_id": "user_001", "role": "user"}`）拿到 token，再点右上角 Authorize 填入。

演示账号：学员 `user_001` 李明、`user_002` 王芳；客服 `agent_001`（role=staff）；管理员 `admin_001`（role=admin）。

## 本地启动（customer-service + mock AI）

customer-service 需要 PostgreSQL（`customer_service` 库）和 Redis，用上面的 `docker compose up -d postgres redis` 起好即可。
阶段 2 还没有真实的 ai-service，用 mock AI 代替（同样监听 8002，接口与真实 ai-service 一致）：

```bash
cd customer-service
uv run python -m atguigu.mock_ai.app      # 终端 1：mock AI（:8002）
uv run python -m atguigu.main             # 终端 2：customer-service（:8000，自带 AI Worker 和 Realtime Worker）
```

- 健康检查：<http://127.0.0.1:8000/health>，接口文档：<http://127.0.0.1:8000/docs>
- 令牌用 edu-service 的 `POST /api/v1/auth/demo-token` 签发（两个服务共用 `JWT_SECRET`，默认都是 `edu-secret`）
- mock AI 的规则：消息含"转人工"→ 转人工；含"错误"→ 返回 500；含"慢"→ 等 3 秒再回复；其他 → 普通回复
- 实时推送是 WebSocket：`ws://127.0.0.1:8000/api/v1/realtime`，连接后第一帧发 `{"token": "<JWT>"}`

**注意**：必须用 `python -m atguigu.main` 启动，不要直接 `uvicorn.run()`——customer-service 要求整个进程只有一个事件循环
（数据库连接池、Redis、两个后台 Worker 和 Web 请求共用它，Windows 上还必须是 selector 循环），入口里已经处理好了。

## 常用命令（在 `edu-service/` 或 `customer-service/` 目录下）

```bash
uv run pytest                                              # 全部测试（需要本地 PostgreSQL 和 Redis 已启动）
uv run pytest --cov=edu_service --cov-report=term-missing  # 带覆盖率
uv run ruff check .                                        # 代码风格检查
uv run python -m edu_service.seed.reset --yes              # 清库重建并重新导入演示数据（会删除库里全部数据）
```

演示数据里的日期都相对"导入当天"推算，放几天后"已上几节课"等数字会漂移，需要时用上面的重置命令重新对齐。

## 部署

服务器部署只部署**已提交并打了 tag** 的版本：

```bash
git tag phase-2                      # 阶段号
deploy/deploy.sh deploy phase-2      # 会先列出要做的事并要求确认；失败自动回滚
```

服务器上的 `.env`（数据库密码、JWT 密钥、内部令牌）由你自己登录服务器填写，模板见 `deploy/server.env.example`。
部署后的冒烟测试是 `deploy/smoke.py`（只用标准库）：检查各服务健康，并跑通"发消息 → AI 回复 → 转人工 → 接入 → 结束"。
生产编排见 `compose.prod.yml`（内存上限、日志上限、自动重启、端口只绑 127.0.0.1）。

**服务器网络的坑**：这台国内云服务器访问不了 Docker Hub，访问 pypi.org 也极慢（17MB 的包下了 11 分钟没下完）。
所以服务器 `.env` 里必须设置两个镜像源（都是公开地址，不是密钥）：

```
IMAGE_REGISTRY=docker.m.daocloud.io/
PIP_INDEX_URL=https://mirrors.cloud.tencent.com/pypi/simple
```

不要通过修改 Docker 守护进程的 registry-mirrors 来解决——那需要重启 Docker，会连带重启同一台服务器上的其他项目。

**访问部署后的服务**：后端只绑定服务器的 `127.0.0.1:8001`，公网访问不到，通过 SSH 隧道调试：

```bash
ssh -L 8001:127.0.0.1:8001 root@42.192.76.246
# 然后在本机浏览器打开 http://127.0.0.1:8001/docs
```

## 文档

`docs/` 目录（`PRD.md`、`spec/`、`开发计划.md`、`prototype/index.html`）只在本地保留，不进 git。
