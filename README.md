# 在线教育智能客服系统（edu-customer-service）

尚硅谷 AI 全能开发课程实战项目：三后端（Python / FastAPI）+ 两前端（Vue 3）。

## 子工程

| 目录 | 说明 | 端口 |
|---|---|---|
| `edu-service` | 业务服务（课程、订单、退费、工单） | 8001 |
| `customer-service` | 对话服务（会话、转人工、实时推送） | 8000 |
| `ai-service` | 智能体服务（大模型、工具、知识库） | 8002 |
| `user-frontend` | 学员端 | 5173 |
| `admin-frontend` | 管理端 | 5174 |

## 启动说明

> 占位：各模块完成后在此补充。

1. 启动本地 PostgreSQL / Redis：`docker compose up -d`（M0.2 后可用）
2. 各后端：进入子目录 `uv sync` 后 `uv run ...`
3. 各前端：进入子目录 `npm install` 后 `npm run dev`

## 文档

见 `docs/`：`PRD.md`、`spec/`、`开发计划.md`、`prototype/index.html`。
