# ═══════════════════════════════════════════════════════════════════
# edu-service 镜像（SPEC-01 §7.1、开发计划 M1.12）
# ───────────────────────────────────────────────────────────────────
# 构建上下文是 edu-service/ 目录本身（compose 里 build: ./edu-service）。
# 本地用 compose.yml 启动，服务器用 compose.prod.yml 启动，用的是同一个镜像定义。
#
# 分层思路：依赖变化少、代码变化多，所以先单独装依赖（只要 pyproject.toml / uv.lock 没变，
# 这一层就走缓存），再拷贝代码，改代码后重新构建很快。
#
# 两个可选的构建参数（都不传时直接访问 Docker Hub 和 PyPI，本地开发就是这样）：
#   IMAGE_REGISTRY  基础镜像的镜像源前缀（以 / 结尾，如 docker.m.daocloud.io/）
#   PIP_INDEX_URL   PyPI 镜像地址（如 https://mirrors.cloud.tencent.com/pypi/simple）
# 国内云服务器访问不了 Docker Hub、访问 pypi.org 也极慢（实测 17MB 的包下了 11 分钟还没下完），
# 所以服务器上在 .env 里设置这两项，见 deploy/server.env.example。
# ═══════════════════════════════════════════════════════════════════

# ARG 要写在 FROM 之前才能用在 FROM 里；不传就是空字符串，等价于 FROM python:3.13-slim。
ARG IMAGE_REGISTRY=
FROM ${IMAGE_REGISTRY}python:3.13-slim

# PYTHONDONTWRITEBYTECODE：不在容器里写 .pyc（镜像里的代码不会变，没必要）；
# PYTHONUNBUFFERED：日志立即输出，不被缓冲，docker logs 才能实时看到；
# PIP_NO_CACHE_DIR / PIP_DISABLE_PIP_VERSION_CHECK：不留下载缓存、不联网检查 pip 版本，镜像更小也更快。
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# FROM 之后重新声明才能在下面的 RUN 里用。
ARG PIP_INDEX_URL=

WORKDIR /app

# ① 先只拷贝依赖清单并安装依赖。
#    为什么不直接 `uv sync`：uv 严格按 uv.lock 里记录的 files.pythonhosted.org 地址下载，
#    不认镜像设置（实测），在国内服务器上会非常慢。所以这里用 uv 把锁文件**原样导出**成
#    requirements.txt（版本、哈希完全一致，不重新解析），再交给 pip 从镜像安装：
#      · --frozen        只按 uv.lock 导出，不联网、不重新解析；
#      · --no-dev        不含 pytest、ruff 等开发依赖；
#      · --no-emit-project  本工程不是可安装的包（pyproject 里 package=false），只导出依赖。
#    导出的每一行都带 sha256 哈希，pip 会据此校验下载内容，镜像不会改变安全性。
#    ${PIP_INDEX_URL:+--index-url ${PIP_INDEX_URL}} 的意思是：变量非空才加上这个参数。
#    uv 只用来导出，装完依赖就卸载（不留在运行镜像里）。
COPY pyproject.toml uv.lock ./
RUN pip install ${PIP_INDEX_URL:+--index-url ${PIP_INDEX_URL}} uv \
    && uv export --frozen --no-dev --no-emit-project --format requirements-txt -o /tmp/requirements.txt \
    && pip install ${PIP_INDEX_URL:+--index-url ${PIP_INDEX_URL}} -r /tmp/requirements.txt \
    && pip uninstall -y uv \
    && rm -f /tmp/requirements.txt

# ② 再拷贝代码和种子 CSV。seeds/ 必须在镜像里：服务启动时库为空会从它导入课程数据，
#    路径由代码按"相对 edu_service 包"推算（/app/seeds），所以目录结构要保持一致。
COPY edu_service ./edu_service
COPY seeds ./seeds

# API_HOST=0.0.0.0：容器里必须监听所有网卡，宿主机才能通过端口映射访问到；
#   （本地直接运行时默认是 127.0.0.1，见 common/config.py）。
ENV API_HOST=0.0.0.0

# 不用 root 运行：即使服务被攻破，攻击者在容器里的权限也很小。
RUN useradd --create-home --uid 10001 appuser && chown -R appuser /app
USER appuser

EXPOSE 8001

# 健康检查：用 Python 标准库请求 /health（镜像里没有 curl，不额外装）。
# start-period 给启动时建表、导入种子数据留出时间（首次启动要几秒）。
HEALTHCHECK --interval=15s --timeout=5s --start-period=40s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8001/health', timeout=3).status == 200 else 1)"

CMD ["python", "-m", "edu_service.server"]
