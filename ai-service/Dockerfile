# ═══════════════════════════════════════════════════════════════════
# ai-service 镜像（SPEC-01 §7、开发计划 M3.10）
# ───────────────────────────────────────────────────────────────────
# 构建上下文是 ai-service/ 目录本身（compose 里 build: ./ai-service）。
# 构建思路、两个可选的构建参数（IMAGE_REGISTRY / PIP_INDEX_URL）都与
# edu-service/Dockerfile、customer-service/Dockerfile 相同：国内云服务器
# 访问不了 Docker Hub，访问 pypi.org 也极慢，所以都留了镜像源前缀的口子。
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
#    用 uv 把 uv.lock 原样导出成带哈希的 requirements.txt，再交给 pip 从镜像安装——
#    直接 uv sync --frozen 不认 PIP_INDEX_URL 这个镜像设置，理由同另外两个 Dockerfile。
#    --no-dev 不装测试依赖（pytest/ruff 等生产镜像不需要）。
COPY pyproject.toml uv.lock ./
RUN pip install ${PIP_INDEX_URL:+--index-url ${PIP_INDEX_URL}} uv \
    && uv export --frozen --no-dev --no-emit-project --format requirements-txt -o /tmp/requirements.txt \
    && pip install ${PIP_INDEX_URL:+--index-url ${PIP_INDEX_URL}} -r /tmp/requirements.txt \
    && pip uninstall -y uv \
    && rm -f /tmp/requirements.txt

# ② 再拷贝代码（不拷贝 evals/、tests/：评测集和测试代码不是生产运行时需要的东西）
COPY atguigu ./atguigu

# 容器里必须监听所有网卡，宿主机才能通过端口映射访问到（本地直接运行时默认是 127.0.0.1）
ENV API_HOST=0.0.0.0

# 不用 root 运行：即使服务被攻破，攻击者在容器里的权限也很小
RUN useradd --create-home --uid 10001 appuser && chown -R appuser /app
USER appuser

EXPOSE 8002

# 健康检查：用 Python 标准库请求 /health（镜像里没有 curl）
HEALTHCHECK --interval=15s --timeout=5s --start-period=30s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8002/health', timeout=3).status == 200 else 1)"

# 用自建事件循环的入口启动（SPEC-01 §4.3：禁止直接 uvicorn.run，psycopg 异步模式在
# Windows 上要求 SelectorEventLoop，Linux 容器里虽然没有这个限制，但两边用同一个入口
# 保持行为一致，不要本地和容器跑两套启动逻辑）
CMD ["python", "-m", "atguigu.main"]
