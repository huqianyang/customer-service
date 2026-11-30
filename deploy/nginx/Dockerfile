# ═══════════════════════════════════════════════════════════════════
# 前端 + nginx 多阶段构建镜像（阶段 4：M4.9）
# ───────────────────────────────────────────────────────────────────
# 三阶段：
#   1. user-build  ：用 Node 24 构建学员端静态文件（API 前缀写死为同源 /edu、/customer）
#   2. admin-build ：用 Node 24 构建管理端静态文件（API 前缀写死为同源 /edu、/customer、/ai）
#   3. 运行镜像     ：nginx:1.27-alpine 只放静态文件和配置，不含 Node 和源码，内存占用 < 20MB
#
# 国内云服务器构建加速参数（与 edu-service/Dockerfile 保持一致）：
#   IMAGE_REGISTRY ：Docker 镜像源前缀（如 docker.m.daocloud.io/），默认空直连 Docker Hub
#   NPM_REGISTRY   ：npm 镜像源，默认淘宝镜像（npmmirror），避免服务器上安装前端依赖超时
# ═══════════════════════════════════════════════════════════════════
ARG IMAGE_REGISTRY=
ARG NPM_REGISTRY=https://registry.npmmirror.com

# ─── 阶段 1：构建学员端（user-frontend）───
FROM ${IMAGE_REGISTRY}node:24-alpine AS user-build
ARG NPM_REGISTRY
WORKDIR /app

# 先只复制 package*.json 利用 Docker 层缓存：依赖不变时改源码不用重新 npm ci
COPY user-frontend/package.json user-frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund --registry=${NPM_REGISTRY}

COPY user-frontend/ ./
# Vite 在构建期把 VITE_* 静态内联到 JS 里：生产走 nginx 同源代理，免 CORS
ENV VITE_EDU_SERVICE_URL=/edu
ENV VITE_CUSTOMER_SERVICE_URL=/customer
RUN npm run build

# ─── 阶段 2：构建管理端（admin-frontend）───
FROM ${IMAGE_REGISTRY}node:24-alpine AS admin-build
ARG NPM_REGISTRY
WORKDIR /app

COPY admin-frontend/package.json admin-frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund --registry=${NPM_REGISTRY}

COPY admin-frontend/ ./
ENV VITE_EDU_SERVICE_URL=/edu
ENV VITE_CUSTOMER_SERVICE_URL=/customer
ENV VITE_AI_SERVICE_URL=/ai
RUN npm run build

# ─── 阶段 3：nginx 运行时 ───
FROM ${IMAGE_REGISTRY}nginx:1.27-alpine

# 去掉默认 80 端口站点，只监听 8010（学员端）和 8011（管理端）
RUN rm -f /etc/nginx/conf.d/default.conf

COPY --from=user-build /app/dist /usr/share/nginx/html/user
COPY --from=admin-build /app/dist /usr/share/nginx/html/admin
COPY deploy/nginx/default.conf.template /etc/nginx/templates/default.conf.template

# envsubst 过滤器：只替换 AI_UPSTREAM，保留 nginx 内置变量（$uri、$host、$http_upgrade 等）
ENV NGINX_ENVSUBST_FILTER=^AI_UPSTREAM$
# 默认指向 compose.prod.yml 里的 mock-ai:8002；接入真实 ai-service 后由编排传 ai-service:8002
ENV AI_UPSTREAM=mock-ai:8002

EXPOSE 8010 8011

# 健康检查：确认两个前端首页都能正常返回 HTTP 200
HEALTHCHECK --interval=15s --timeout=5s --retries=3 --start-period=10s \
  CMD wget -qO- http://127.0.0.1:8010/ >/dev/null && wget -qO- http://127.0.0.1:8011/ >/dev/null || exit 1
