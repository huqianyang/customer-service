# 在线教育智能客服系统（edu-customer-service）

尚硅谷 AI 全能开发课程实战项目：三后端（Python / FastAPI）+ 两前端（Vue 3）。

## 子工程

| 目录 | 说明 | 端口 | 进度 |
|---|---|---|---|
| `edu-service` | 业务服务（课程、订单、退费、工单） | 8001 | ✅ 阶段 1 完成 |
| `customer-service` | 对话服务（会话、转人工、实时推送） | 8000 | ✅ 阶段 2 完成 |
| `ai-service` | 智能体服务（大模型、工具、知识库） | 8002 | ✅ 阶段 3 完成 |
| `user-frontend` | 学员端（含 AI 客服浮窗） | 5173 | ✅ 阶段 4 完成 |
| `admin-frontend` | 管理端（客服工作台、观测、知识库） | 5174 | ✅ 阶段 4 完成 |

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

## 本地启动（customer-service）

customer-service 需要 PostgreSQL（`customer_service` 库）和 Redis，用上面的 `docker compose up -d postgres redis` 起好即可。

```bash
cd customer-service
uv run python -m atguigu.main             # customer-service（:8000，自带 AI Worker 和 Realtime Worker）
```

- 健康检查：<http://127.0.0.1:8000/health>，接口文档：<http://127.0.0.1:8000/docs>
- 令牌用 edu-service 的 `POST /api/v1/auth/demo-token` 签发（三个服务共用 `JWT_SECRET`，默认都是 `edu-secret`）
- 实时推送是 WebSocket：`ws://127.0.0.1:8000/api/v1/realtime`，连接后第一帧发 `{"token": "<JWT>"}`
- 阶段 2 曾用 `atguigu.mock_ai.app`（规则："转人工"→转人工，"错误"→500，"慢"→延迟 3 秒）代替真实 AI；
  阶段 3 接入真实 ai-service 后 mock AI 已不再使用，但代码还留着，调试 customer-service 本身时可以继续用它顶替 AI 层。

**注意**：必须用 `python -m atguigu.main` 启动，不要直接 `uvicorn.run()`——customer-service 要求整个进程只有一个事件循环
（数据库连接池、Redis、两个后台 Worker 和 Web 请求共用它，Windows 上还必须是 selector 循环），入口里已经处理好了。

## 本地启动（ai-service）

ai-service 需要 PostgreSQL（`ai_customer_service` 库），用上面的 `docker compose up -d postgres redis` 起好即可；
另外还需要 edu-service 已经在跑（只读工具要调它）、以及一个真实的大模型 API Key。

```bash
cd ai-service
cp .env.example .env
# 编辑 .env，把 LLM_API_KEY 换成你自己的真实密钥（DeepSeek 或通义千问都可以，见 .env.example 里的说明）
# .env 不会被提交到 git（已在 .gitignore 里），也不要把真实密钥贴到聊天或文档里
uv run python -m atguigu.main              # ai-service（:8002）
```

- 健康检查：<http://127.0.0.1:8002/health>，接口文档：<http://127.0.0.1:8002/docs>
- 对外只有一个业务接口 `POST /internal/v1/agent/runs`（学员 JWT + 内部令牌缺一不可，customer-service 的 AI Worker 调用）；
  其余是管理端用的观测接口（`/api/v1/admin/metrics`、`/api/v1/runs`、`/api/v1/knowledge`，要求 admin 角色）
- 知识库是空的，需要通过 `POST /api/v1/knowledge/upload` 上传 `docs/knowledge/*.pdf` 才能让 `policy_service` 技能答得上来
  （这两份 PDF 不在 git 里，`docs/knowledge/make_pdfs.py` 可以重新生成）
- 评测集（SPEC-06 §5）：`uv run python evals/run_evals.py`，要求 edu-service、ai-service 都已启动且知识库已上传，
  每条用例跑 3 次统计通过率，`--case E-05` 只跑某一条、`--runs 1` 改次数

## 本地启动（前端）

前提：已安装 Node，后端三个服务已按上面的步骤启动。

```bash
cd user-frontend  && npm install && npm run dev     # 学员端 http://127.0.0.1:5173
cd admin-frontend && npm install && npm run dev     # 管理端 http://127.0.0.1:5174
npm test                                            # 单元测试（在各前端目录下）
```

演示账号在登录页选择：学员 `user_001`、`user_002`，客服 `agent_001`，管理员 `admin_001`。

## 常用命令（在 `edu-service/`、`customer-service/` 或 `ai-service/` 目录下）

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
git tag phase-4                      # 阶段号
deploy/deploy.sh deploy phase-4      # 会先列出要做的事并要求确认；失败自动回滚
```

当前线上版本是 `phase-4`：edu-service、customer-service、ai-service 绑定服务器 `127.0.0.1`，
nginx 对外开放 8010（学员端）、8011（管理端）。

服务器上的 `.env`（数据库密码、JWT 密钥、内部令牌、大模型 API Key）由你自己登录服务器填写，模板见 `deploy/server.env.example`。
首次部署 ai-service 后，需要在管理端"知识库"页（或 `POST /api/v1/knowledge/upload`）上传 `docs/knowledge/*.pdf`，否则 AI 答不了规则类问题。
部署后的冒烟测试是 `deploy/smoke.py`（只用标准库）：检查各服务和两个前端健康，并跑通"发消息 → AI 回复 → 转人工 → 接入 → 结束"。

已知注意事项：
- 服务被替换或删除时（如阶段 3 的 mock-ai），旧容器不会自动清理，可能占着端口导致新容器启动失败（部署会自动回滚）；需手动 `docker rm` 那一个旧容器后重新部署。
- 服务器上没有数据库备份，不要对本项目目录执行 `docker compose down -v` 或任何 prune 命令。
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
