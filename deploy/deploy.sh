#!/usr/bin/env bash
# ═══════════════════════════════════════════════════════════════════
# 部署脚本：把一个【已提交并打了 tag】的版本部署到服务器，失败自动回滚
# ───────────────────────────────────────────────────────────────────
# 对应：开发计划 M1.13、§10.5（每阶段部署流程）、§10.6（共用服务器防护规则）；CLAUDE.md"服务器"一节。
#
# 用法（在本地仓库根目录，用 Git Bash 运行）：
#   deploy/deploy.sh deploy   phase-1     # 部署 tag phase-1
#   deploy/deploy.sh rollback phase-0     # 手动回滚到服务器上已有的某个 release
#   选项：-y 跳过确认提示（只在你已经同意部署之后使用）
#
# 流程：
#   本地：检查 tag 存在、工作区干净 → git archive 打包（只含已提交内容，.env 与 docs 都不在里面）
#   服务器：解压到 releases/<tag>/ → 检查 .env 在 → 切换 current 软链接 → docker compose up -d --build
#           → 冒烟检查 /health → 失败则把 current 指回上一个 release 并重新 up
#
# 安全约束（写进脚本是为了不会被误操作）：
#   · 只用 SSH 密钥登录（BatchMode=yes：密钥不通就直接失败，绝不会弹出密码提示、也不会去试密码）；
#   · 只操作 /opt/edu-customer-service 和 edu 编排项目，不触碰 sub2api、v2raya 等其他项目；
#   · 脚本里没有 prune、没有 down、没有 -v：不会删除任何容器、网络或数据卷；
#   · 服务器上的 .env（密码、API Key）由用户自己填写，脚本只检查文件是否存在，不读取、不打印、不上传。
#
# ⚠ 运行这个脚本会改变服务器状态。按 CLAUDE.md 约定，必须先把要做的事告诉用户并得到同意再运行。
# ═══════════════════════════════════════════════════════════════════
set -euo pipefail

# ── 配置（可用环境变量覆盖） ──
SERVER="${DEPLOY_SERVER:-root@42.192.76.246}"
REMOTE_DIR="${DEPLOY_REMOTE_DIR:-/opt/edu-customer-service}"
# 冒烟检查访问的地址：服务器上后端只绑 127.0.0.1:8001，所以在服务器本机检查
HEALTH_URL="http://127.0.0.1:8001/health"
SMOKE_URL="http://127.0.0.1:8001/api/v1/demo/users"
# 等待服务就绪的最长秒数（首次启动要建表并导入种子，会慢一些）
HEALTH_TIMEOUT="${DEPLOY_HEALTH_TIMEOUT:-90}"

SSH_OPTS=(-o BatchMode=yes -o ConnectTimeout=10)

usage() {
  cat >&2 <<'EOF'
用法：
  deploy/deploy.sh deploy   <tag> [-y]    部署一个已提交并打了 tag 的版本
  deploy/deploy.sh rollback <tag> [-y]    手动回滚到服务器上已有的某个 release
选项：-y 跳过确认提示（只在你已经同意部署之后使用）
EOF
  exit 2
}

# ── 参数解析 ──
ASSUME_YES=0
ARGS=()
for a in "$@"; do
  case "$a" in
    -y) ASSUME_YES=1 ;;
    *) ARGS+=("$a") ;;
  esac
done
[ "${#ARGS[@]}" -eq 2 ] || usage
ACTION="${ARGS[0]}"
TAG="${ARGS[1]}"
case "$ACTION" in deploy | rollback) ;; *) usage ;; esac
# tag 只允许字母数字和 - _ .，防止拼进远程命令时出现注入
[[ "$TAG" =~ ^[A-Za-z0-9._-]+$ ]] || { echo "tag 只能包含字母、数字、. _ -"; exit 2; }

confirm() {
  [ "$ASSUME_YES" -eq 1 ] && return 0
  read -r -p "确认执行？输入 yes 继续：" answer
  [ "$answer" = "yes" ] || { echo "已取消"; exit 1; }
}

remote() { ssh "${SSH_OPTS[@]}" "$SERVER" "$@"; }

# 在服务器上切换到某个 release 并启动，然后做冒烟检查；成功返回 0，失败返回 1。
# 参数：release 标签。这段逻辑 deploy 和 rollback 共用。
remote_up_and_check() {
  local tag="$1"
  remote bash -s -- "$REMOTE_DIR" "$tag" "$HEALTH_URL" "$SMOKE_URL" "$HEALTH_TIMEOUT" <<'REMOTE'
set -euo pipefail
remote_dir="$1"; tag="$2"; health_url="$3"; smoke_url="$4"; timeout="$5"

# 软链接 current 指向 release 目录；-n 避免把已存在的链接当目录再往里建，-f 覆盖旧链接
ln -sfn "releases/$tag" "$remote_dir/current"
cd "$remote_dir/current"

# 编排项目名由 compose.prod.yml 里的 name: edu 固定，所以换 release 数据卷不变。
# --build 在服务器上构建本 release 的镜像；RELEASE_TAG 决定镜像标签，便于回滚时直接复用旧镜像。
RELEASE_TAG="$tag" docker compose -f compose.prod.yml --env-file "$remote_dir/.env" up -d --build

# 冒烟检查。
# 这个 release 自带 deploy/smoke.py（阶段 2 起）就运行它：检查各服务健康，并跑通聊天主流程
# （发消息 → AI 回复 → 转人工 → 接入 → 结束）。没有它的老 release（阶段 1）走简单检查：
# 等 /health 正常，再请求一个真正查库的接口。
if [ -f deploy/smoke.py ]; then
  if python3 deploy/smoke.py --wait "$timeout"; then
    echo "冒烟检查通过：$tag"
    exit 0
  fi
else
  for _ in $(seq 1 "$timeout"); do
    if curl -fsS "$health_url" >/dev/null 2>&1; then
      curl -fsS "$smoke_url" >/dev/null
      echo "冒烟检查通过：$tag"
      exit 0
    fi
    sleep 1
  done
  echo "冒烟检查失败：$health_url 在 ${timeout}s 内没有就绪" >&2
fi
# 失败时把各服务最近的日志打出来，方便排查
RELEASE_TAG="$tag" docker compose -f compose.prod.yml --env-file "$remote_dir/.env" logs --tail=40 >&2 || true
exit 1
REMOTE
}

# ═════════════════ rollback ═════════════════
if [ "$ACTION" = "rollback" ]; then
  echo "将在 $SERVER 上把 $REMOTE_DIR/current 切换到已有的 release：$TAG，并重新启动服务。"
  confirm
  remote test -d "$REMOTE_DIR/releases/$TAG" || { echo "服务器上没有 release：$TAG"; exit 1; }
  remote_up_and_check "$TAG"
  exit 0
fi

# ═════════════════ deploy ═════════════════
cd "$(git rev-parse --show-toplevel)"

# ① 只部署已提交并打了 tag 的版本（开发计划 §10.5）
git rev-parse -q --verify "refs/tags/$TAG" >/dev/null || {
  echo "本地没有 tag：$TAG。请先提交代码并执行：git tag $TAG"
  exit 1
}
if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
  echo "工作区有未提交的改动，请先提交（本地未提交的内容不会上服务器）。"
  exit 1
fi
COMMIT="$(git rev-parse --short "$TAG^{commit}")"

cat <<EOF
即将部署：
  版本    $TAG（提交 $COMMIT）
  服务器  $SERVER
  目录    $REMOTE_DIR/releases/$TAG
步骤：
  1. git archive 打包该 tag 的已提交内容并上传（不含 .env、docs/）
  2. 服务器上解压，检查 $REMOTE_DIR/.env 已由你填好
  3. 切换 current 软链接，docker compose -f compose.prod.yml up -d --build（项目名 edu）
  4. 冒烟检查（运行 release 里的 deploy/smoke.py，或简单的 /health）；失败则自动回滚到上一个 release
EOF
confirm

# ② 打包。git archive 只包含该 tag 下被 git 跟踪的文件，所以密钥、.env、本地缓存不会被带上去
ARCHIVE="$(mktemp -t edu-release-XXXXXX)"  # 内容是 tar.gz，临时文件不需要后缀
trap 'rm -f "$ARCHIVE"' EXIT
git archive --format=tar.gz -o "$ARCHIVE" "$TAG"

# ③ 上传并解压
remote mkdir -p "$REMOTE_DIR/releases/$TAG" "$REMOTE_DIR/backups"
scp "${SSH_OPTS[@]}" -q "$ARCHIVE" "$SERVER:$REMOTE_DIR/releases/$TAG.tgz"
remote "tar -xzf '$REMOTE_DIR/releases/$TAG.tgz' -C '$REMOTE_DIR/releases/$TAG' && rm -f '$REMOTE_DIR/releases/$TAG.tgz'"

# ④ .env 必须由用户在服务器上填好（脚本只检查存在，不读内容）
remote test -f "$REMOTE_DIR/.env" || {
  echo "服务器上还没有 $REMOTE_DIR/.env。请登录服务器，参照 deploy/server.env.example 自己创建并填写密码/密钥后重试。"
  exit 1
}

# ⑤ 记下上一个 release，用于失败回滚（首次部署时没有）
PREVIOUS="$(remote "readlink '$REMOTE_DIR/current' 2>/dev/null || true")"
PREVIOUS="${PREVIOUS##*/}"  # readlink 得到 releases/phase-0，只取最后的 phase-0

# ⑥ 切换并启动；失败则回滚
if remote_up_and_check "$TAG"; then
  echo "部署成功：$TAG（上一个 release：${PREVIOUS:-无}）"
else
  echo "部署失败。" >&2
  if [ -n "$PREVIOUS" ] && [ "$PREVIOUS" != "$TAG" ]; then
    echo "回滚到上一个 release：$PREVIOUS" >&2
    remote_up_and_check "$PREVIOUS" || echo "回滚后的冒烟检查也失败了，请登录服务器排查。" >&2
  else
    echo "没有上一个 release 可以回滚，请登录服务器查看日志（docker compose logs）。" >&2
  fi
  exit 1
fi
