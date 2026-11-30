# ═══════════════════════════════════════════════════════════════════
# customer-service 镜像（SPEC-01 §7、开发计划 M2.7）
# ───────────────────────────────────────────────────────────────────
# 构建上下文是 customer-service/ 目录本身（compose 里 build: ./customer-service）。
# 同一个镜像有两个用途：
#   · customer-service：默认命令 python -m atguigu.main（对话服务，:8000）；
#   · mock-ai：compose 里覆盖命令为 python -m atguigu.mock_ai.app（阶段 2 的替身 AI，:8002），
#     因为 mock AI 就在 customer-service 的代码包里，不用再单独构建一个镜像。
#
# 构建思路、两个可选的构建参数（IMAGE_REGISTRY / PIP_INDEX_URL）都与 edu-service/Dockerfile 相同，
# 原因见那份文件的说明：国内云服务器访问不了 Docker Hub，访问 pypi.org 也极慢。
# ═══════════════════════════════════════════════════════════════════

ARG IMAGE_REGISTRY=
FROM ${IMAGE_REGISTRY}python:3.13-slim

# PYTHONDONTWRITEBYTECODE：不在容器里写 .pyc；PYTHONUNBUFFERED：日志立即输出，docker logs 才能实时看到；
# PIP_NO_CACHE_DIR / PIP_DISABLE_PIP_VERSION_CHECK：不留下载缓存、不联网检查 pip 版本
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

ARG PIP_INDEX_URL=

WORKDIR /app

# ① 先只拷贝依赖清单并安装依赖（依赖没变时这一层走缓存）。
#    用 uv 把 uv.lock 原样导出成带哈希的 requirements.txt，再交给 pip 从镜像安装，
#    理由同 edu-service/Dockerfile（uv sync 不认镜像设置）。--no-dev 不装测试依赖。
COPY pyproject.toml uv.lock ./
RUN pip install ${PIP_INDEX_URL:+--index-url ${PIP_INDEX_URL}} uv \
    && uv export --frozen --no-dev --no-emit-project --format requirements-txt -o /tmp/requirements.txt \
    && pip install ${PIP_INDEX_URL:+--index-url ${PIP_INDEX_URL}} -r /tmp/requirements.txt \
    && pip uninstall -y uv \
    && rm -f /tmp/requirements.txt

# ② 再拷贝代码
COPY atguigu ./atguigu

# 容器里必须监听所有网卡，宿主机才能通过端口映射访问到（本地直接运行时默认是 127.0.0.1）
ENV API_HOST=0.0.0.0

# 不用 root 运行：即使服务被攻破，攻击者在容器里的权限也很小
RUN useradd --create-home --uid 10001 appuser && chown -R appuser /app
USER appuser

EXPOSE 8000

# 健康检查：用 Python 标准库请求 /health（镜像里没有 curl）。mock-ai 容器会在 compose 里覆盖成 8002 的检查。
HEALTHCHECK --interval=15s --timeout=5s --start-period=30s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3).status == 200 else 1)"

# 用自建事件循环的入口启动（SPEC-01 §4.3：禁止直接 uvicorn.run）
CMD ["python", "-m", "atguigu.main"]
