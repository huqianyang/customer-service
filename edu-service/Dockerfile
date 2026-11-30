# ═══════════════════════════════════════════════════════════════════
# edu-service 镜像（SPEC-01 §7.1、开发计划 M1.12）
# ───────────────────────────────────────────────────────────────────
# 构建上下文是 edu-service/ 目录本身（compose 里 build: ./edu-service）。
# 本地用 compose.yml 启动，服务器用 compose.prod.yml 启动，用的是同一个镜像定义。
#
# 分层思路：依赖变化少、代码变化多，所以先单独装依赖（只要 pyproject.toml / uv.lock 没变，
# 这一层就走缓存），再拷贝代码，改代码后重新构建很快。
# ═══════════════════════════════════════════════════════════════════

# 镜像源前缀（可选，以 / 结尾，如 docker.m.daocloud.io/）。国内服务器访问不了 Docker Hub 时用；
# 不传就是空字符串，等价于 FROM python:3.13-slim。ARG 要写在 FROM 之前才能用在 FROM 里。
ARG IMAGE_REGISTRY=
FROM ${IMAGE_REGISTRY}python:3.13-slim

# PYTHONDONTWRITEBYTECODE：不在容器里写 .pyc（镜像里的代码不会变，没必要）；
# PYTHONUNBUFFERED：日志立即输出，不被缓冲，docker logs 才能实时看到；
# UV_LINK_MODE=copy：uv 默认用硬链接装包，跨文件系统层时会告警，这里直接复制。
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy

# uv 是项目的包管理器（CLAUDE.md 已定决策），用 pip 把它装进构建环境。
RUN pip install --no-cache-dir uv

WORKDIR /app

# ① 先只拷贝依赖清单并安装依赖。
#    --frozen：严格按 uv.lock 的版本安装，不重新解析（保证和本地测试过的版本完全一致）；
#    --no-dev：不装 pytest、ruff 等开发依赖，镜像更小；
#    --no-install-project：本工程不是可安装的包（pyproject 里 package=false），只装依赖。
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

# ② 再拷贝代码和种子 CSV。seeds/ 必须在镜像里：服务启动时库为空会从它导入课程数据，
#    路径由代码按"相对 edu_service 包"推算（/app/seeds），所以目录结构要保持一致。
COPY edu_service ./edu_service
COPY seeds ./seeds

# 把虚拟环境放进 PATH，后面直接用 python 即可（不必再经过 uv run）。
# API_HOST=0.0.0.0：容器里必须监听所有网卡，宿主机才能通过端口映射访问到；
#   （本地直接运行时默认是 127.0.0.1，见 common/config.py）。
ENV PATH="/app/.venv/bin:$PATH" \
    API_HOST=0.0.0.0

# 不用 root 运行：即使服务被攻破，攻击者在容器里的权限也很小。
RUN useradd --create-home --uid 10001 appuser && chown -R appuser /app
USER appuser

EXPOSE 8001

# 健康检查：用 Python 标准库请求 /health（镜像里没有 curl，不额外装）。
# start-period 给启动时建表、导入种子数据留出时间（首次启动要几秒）。
HEALTHCHECK --interval=15s --timeout=5s --start-period=40s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8001/health', timeout=3).status == 200 else 1)"

CMD ["python", "-m", "edu_service.server"]
