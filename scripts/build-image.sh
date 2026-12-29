#!/usr/bin/env bash
# =============================================================================
# ICD 工具原型 · 服务器交付包构建脚本
#
# **构建方在本机执行**，服务器运维用不到它（服务器按交付包内 部署说明.md
# 逐条手工部署，不执行任何随包脚本）。
# 本机（Windows 的 Git Bash）与 Linux 均可运行，需要 docker 与 node/npm。
#
# 为什么不能只给一句 `docker compose build`：
#   服务器形态是「backend（API + 前端页面，ICD_STATIC_DIR=/app/static）+ worker
#   （Celery）+ redis + mongo 四个容器」，前端**不打成镜像**，而是把 `npm run build`
#   生成的 frontend/dist 挂进 backend 容器。服务器无外网，Redis 与 Mongo 镜像也必须
#   随包离线提供。所以一次可交付的构建 = 后端镜像归档 + Redis 镜像归档 +
#   Mongo 镜像归档 + 前端构建产物 + 编排文件 + 部署说明（与 更新说明.md），
#   缺一不可。上一轮就踩过「重建了前端镜像，但服务器用的 dist 没更新」。
#
# 出包前置：先更新仓库根的 更新说明.md（本版相比上一版的部署层变化、需 root 的
# 步骤、回滚方式——构建时会核对它的日期并提醒）。构建还会在包内版本末尾自动
# 追加「与上一版交付包的机械对比」附录（文件级差异，不代替人工判断）。
#
# 用法（在仓库根目录执行）：
#   bash scripts/build-image.sh
#   VERSION=4.1.2 bash scripts/build-image.sh         # 临时覆盖 VERSION 文件中的版本号
#   STAMP=20261209-153012 bash scripts/build-image.sh # 指定出包时间（默认当前时间）
#   SKIP_FRONTEND=1 bash scripts/build-image.sh       # 前端产物没动过，只重建后端镜像
#   PLATFORM=linux/amd64 bash scripts/build-image.sh  # 显式指定目标架构
#   MONGO_IMAGE=mongo:7.0.14 bash scripts/build-image.sh  # 指定随包的 Mongo 镜像
#   NO_TAR=1 bash scripts/build-image.sh              # 不额外打单文件包（只留目录）
#
# 镜像 tag 规则：icd-tool-backend:v<版本>-<YYYYMMDD-HHMMSS>
# 实例项目名规则：icd-tool-server-v<版本去点>-<YYYYMMDD-HHMMSS>
#   （Compose 项目名只允许小写字母 / 数字 / 连字符 / 下划线；版本号里的点要换成连字符，
#     否则 4.1.1 会被 Compose 直接删点成 411，与 4.11 冲突。项目名写入 BUILD_INFO 的
#     instance_project=，部署说明 §5.4 会读取它生成根 .env。）
# 版本号来源：仓库根 VERSION 文件（出包前更新），也可用 VERSION=... 临时覆盖。
#
# 产物（交付目录内含后端镜像、Redis 镜像与 Mongo 镜像三个归档）：
#   dist/icd-deploy-<日期-时间>/          可直接拷到服务器的交付目录
#   dist/icd-deploy-<日期-时间>.tar       同一份内容的单文件形式（未压缩，内含镜像已压缩）
# =============================================================================
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

# 版本号单一来源：仓库根 VERSION 文件；VERSION=... 可临时覆盖。
VERSION_FILE="$ROOT/VERSION"
if [ ! -f "$VERSION_FILE" ]; then
  printf '\n[错误] 找不到版本文件 %s\n' "$VERSION_FILE" >&2
  exit 1
fi
FILE_VERSION="$(tr -d '[:space:]' < "$VERSION_FILE")"
VERSION="${VERSION:-$FILE_VERSION}"
VERSION="${VERSION#v}"
VERSION="${VERSION#V}"
if [ -z "$VERSION" ]; then
  printf '\n[错误] VERSION 文件为空；请写入版本号，例如 4.1.1\n' >&2
  exit 1
fi
case "$VERSION" in
  *[!0-9A-Za-z._-]*)
    printf '\n[错误] 版本号包含 Docker tag 不允许的字符：%s\n' "$VERSION" >&2
    exit 1
    ;;
esac

# 出包时间精确到秒：同一天多次出包时，镜像 tag 与交付目录都可区分。
STAMP="${STAMP:-$(date +%Y%m%d-%H%M%S)}"
IMAGE_REPO="${IMAGE_REPO:-icd-tool-backend}"
IMAGE_TAG="v${VERSION}-${STAMP}"
IMAGE="${IMAGE_REPO}:${IMAGE_TAG}"
# Compose 项目名/卷名不允许点号：先把版本号转成小写连字符形式（4.1.1 → 4-1-1），
# 再拼出包时间，保证每次出包的项目名、容器名、卷名都可区分。
INSTANCE_VERSION="$(printf '%s' "$VERSION" | tr 'A-Z' 'a-z' | sed 's/[^a-z0-9]/-/g')"
INSTANCE_SUFFIX="v${INSTANCE_VERSION}-${STAMP}"
INSTANCE_PROJECT="icd-tool-server-${INSTANCE_SUFFIX}"
BUNDLE="$ROOT/dist/icd-deploy-${STAMP}"
BUILD_TIME_UTC="$(date -u '+%Y-%m-%dT%H:%M:%SZ')"
GIT_REV="$(git -C "$ROOT" rev-parse --short HEAD 2>/dev/null || echo unknown)"
GIT_DIRTY=""
if ! git -C "$ROOT" diff --quiet HEAD 2>/dev/null; then
  GIT_DIRTY="-dirty"
fi
ARCHIVE_NAME="icd-tool-backend.tar.gz"
# 服务器无外网，Redis 镜像需与后端镜像一起离线交付（编排文件 pull_policy: never）
REDIS_IMAGE="${REDIS_IMAGE:-redis:7-alpine}"
REDIS_ARCHIVE_NAME="redis-7-alpine.tar.gz"
# 随包提供的 Mongo 镜像：服务器离线 docker load；版本固定，避免构建机差异
MONGO_IMAGE="${MONGO_IMAGE:-mongo:7.0.14}"
MONGO_ARCHIVE_NAME="mongo-image.tar.gz"

say() { printf '\n==> %s\n' "$*"; }
info() { printf '    %s\n' "$*"; }
die() {
  printf '\n[错误] %s\n' "$*" >&2
  exit 1
}

# 压缩流：有 pigz 就用（大镜像快很多），否则退回 gzip
compress_stream() {
  if command -v pigz >/dev/null 2>&1; then pigz -9; else gzip -9; fi
}

# ===== 更新说明.md 附录用（emit_prev_diff 及其辅助函数，可单独抽取做回归）=====

# 文件对比 → 一句话结论（未变化 / 已变化（字节数） / 上一版无此文件）
compare_file() {
  local prev="$1" cur="$2"
  if [ ! -f "$prev" ]; then
    printf '上一版无此文件'
  elif cmp -s "$prev" "$cur"; then
    printf '未变化'
  else
    printf '已变化（%s → %s 字节）' "$(wc -c < "$prev" | tr -d ' ')" "$(wc -c < "$cur" | tr -d ' ')"
  fi
}

# 目录内容树哈希（只看文件内容，与文件系统顺序无关）
tree_hash() {
  ( cd "$1" && find . -type f -print0 | sort -z | xargs -0 sha256sum | sha256sum | cut -d' ' -f1 )
}

# 与上一版交付包的部署层对比：追加到本包 更新说明.md 末尾（构建时自动生成）。
# 单独成函数，便于不跑完整构建也能抽取它做回归。
emit_prev_diff() {
  local prev="" d
  if [ -d "$ROOT/dist" ]; then
    for d in "$ROOT/dist"/icd-deploy-*/; do
      d="${d%/}"
      if [ "$d" != "$BUNDLE" ] && [ -f "$d/BUILD_INFO" ]; then
        prev="$d"
      fi
    done
  fi
  local out="$BUNDLE/更新说明.md"
  local prev_time prev_src prev_sha cur_sha sha_line
  local prev_mongo_sha cur_mongo_sha mongo_line fh
  {
    printf '\n---\n\n'
    printf '## 附：与上一版交付包的机械对比（构建时自动生成，请勿手改本节）\n\n'
    if [ -z "$prev" ]; then
      printf '本包是 dist/ 下第一个交付包，无对比基准。\n'
    else
      prev_time="$(sed -n 's/^构建时间：//p' "$prev/BUILD_INFO" | tr -d '\r')"
      prev_src="$(sed -n 's/^源码版本：//p' "$prev/BUILD_INFO" | tr -d '\r')"
      printf '对比基准：`%s`（构建时间 %s，源码版本 %s）\n\n' \
        "$(basename "$prev")" "${prev_time:-未知}" "${prev_src:-未知}"
      prev_sha="$(sed -n 's/^sha256=//p' "$prev/BUILD_INFO" | tr -d '\r')"
      cur_sha="$(sed -n 's/^sha256=//p' "$BUNDLE/BUILD_INFO" | tr -d '\r')"
      if [ -n "$prev_sha" ] && [ "$prev_sha" = "$cur_sha" ]; then
        sha_line='未变化'
      elif [ -n "$prev_sha" ] && [ -n "$cur_sha" ]; then
        sha_line="已变化（${prev_sha:0:12}… → ${cur_sha:0:12}…）"
      else
        sha_line='已变化（一侧 BUILD_INFO 缺 sha256= 行）'
      fi
      prev_mongo_sha="$(sed -n 's/^mongo_sha256=//p' "$prev/BUILD_INFO" | tr -d '\r')"
      cur_mongo_sha="$(sed -n 's/^mongo_sha256=//p' "$BUNDLE/BUILD_INFO" | tr -d '\r')"
      if [ -n "$prev_mongo_sha" ] && [ "$prev_mongo_sha" = "$cur_mongo_sha" ]; then
        mongo_line='未变化'
      elif [ -n "$prev_mongo_sha" ] && [ -n "$cur_mongo_sha" ]; then
        mongo_line="已变化（${prev_mongo_sha:0:12}… → ${cur_mongo_sha:0:12}…）"
      else
        mongo_line='已变化（一侧 BUILD_INFO 缺 mongo_sha256= 行）'
      fi
      if [ -d "$prev/frontend/dist" ] && [ -d "$BUNDLE/frontend/dist" ]; then
        if [ "$(tree_hash "$prev/frontend/dist")" = "$(tree_hash "$BUNDLE/frontend/dist")" ]; then
          fh='未变化'
        else
          fh='已变化（内容哈希不同）'
        fi
      else
        fh='无法比对（一侧缺目录）'
      fi
      printf '| 项目 | 结果 |\n| --- | --- |\n'
      printf '| 后端镜像归档 sha256 | %s |\n' "$sha_line"
      printf '| Redis 镜像归档 | %s |\n' "$(compare_file "$prev/$REDIS_ARCHIVE_NAME" "$BUNDLE/$REDIS_ARCHIVE_NAME")"
      printf '| Mongo 镜像归档 | %s |\n' "$mongo_line"
      printf '| docker-compose.server.yml | %s |\n' "$(compare_file "$prev/docker-compose.server.yml" "$BUNDLE/docker-compose.server.yml")"
      printf '| backend/.env.example | %s |\n' "$(compare_file "$prev/backend/.env.example" "$BUNDLE/backend/.env.example")"
      printf '| backend/models.example.yaml | %s |\n' "$(compare_file "$prev/backend/models.example.yaml" "$BUNDLE/backend/models.example.yaml")"
      printf '| 部署说明.md | %s |\n' "$(compare_file "$prev/部署说明.md" "$BUNDLE/部署说明.md")"
      printf '| frontend/dist | %s |\n' "$fh"
      printf '| 更新说明.md | %s |\n' "$(compare_file "$prev/更新说明.md" "$BUNDLE/更新说明.md")"
      printf '\n> 本表只说明「文件是否变化」，部署影响以正文第 1 节人工判断为准。\n'
    fi
  } >> "$out"
}

cd "$ROOT"

command -v docker >/dev/null 2>&1 || die "找不到 docker 命令"
docker info >/dev/null 2>&1 || die "docker 守护进程没有响应（Docker Desktop 启动了吗？）"

# ---------------------------------------------------------------- 1. 前端产物
if [ "${SKIP_FRONTEND:-0}" = "1" ]; then
  say "[1/7] 跳过前端构建（SKIP_FRONTEND=1）"
  [ -f "$ROOT/frontend/dist/index.html" ] || die "frontend/dist 不存在或为空，不能跳过前端构建"
else
  say "[1/7] 构建前端产物（npm run build → frontend/dist）"
  command -v npm >/dev/null 2>&1 || die "找不到 npm 命令（需要 Node.js 环境）"
  if [ ! -d "$ROOT/frontend/node_modules" ]; then
    info "首次构建：先安装前端依赖"
    (cd "$ROOT/frontend" && npm install)
  fi
  (cd "$ROOT/frontend" && npm run build)
  [ -f "$ROOT/frontend/dist/index.html" ] || die "前端构建结束但没有产出 frontend/dist/index.html"
  info "前端产物：$(find "$ROOT/frontend/dist" -type f | wc -l | tr -d ' ') 个文件，$(du -sh "$ROOT/frontend/dist" | cut -f1)"
fi

# ---------------------------------------------------------------- 2. 后端镜像
# 目标架构取本机 docker 的架构（交付镜像必须与服务器架构一致，
# 部署时按 部署说明.md §5.1 用 uname -m 与 BUILD_INFO 的 arch= / mongo_arch= 复核）。
# PLATFORM 显式给出时，Mongo 镜像也按同一平台拉取；未给出时保持原有默认流程。
PLATFORM_WAS_SET="${PLATFORM:+1}"
PLATFORM="${PLATFORM:-linux/$(docker version --format '{{.Server.Arch}}')}"
say "[2/7] 准备 Mongo 镜像并构建后端镜像 $IMAGE（$PLATFORM）"
# Mongo 镜像随包离线交付：本机没有时先拉取；离线构建机必须预先 docker pull。
if docker image inspect "$MONGO_IMAGE" >/dev/null 2>&1; then
  info "Mongo 镜像已存在：$MONGO_IMAGE"
else
  info "本机没有 $MONGO_IMAGE，尝试 docker pull"
  if [ -n "$PLATFORM_WAS_SET" ]; then
    docker pull --platform "$PLATFORM" "$MONGO_IMAGE" || die "拉取 Mongo 镜像 $MONGO_IMAGE（$PLATFORM）失败；离线构建机需预先 docker pull 该镜像后重试"
  else
    docker pull "$MONGO_IMAGE" || die "拉取 Mongo 镜像 $MONGO_IMAGE 失败；离线构建机需预先 docker pull 该镜像后重试"
  fi
fi
MONGO_ARCH="$(docker image inspect --format '{{.Os}}/{{.Architecture}}' "$MONGO_IMAGE")"
info "Mongo 镜像 $MONGO_IMAGE（$MONGO_ARCH）"
# 归档必须与后端同架构，否则服务器上启动即失败：这里直接停，避免把坏包发出去。
if [ "$MONGO_ARCH" != "$PLATFORM" ]; then
  die "Mongo 镜像架构（$MONGO_ARCH）与目标平台（$PLATFORM）不一致；请执行 docker pull --platform $PLATFORM $MONGO_IMAGE 后重试"
fi
info "构建上下文 backend/：.dockerignore 已排除 output/ 与 .env"
docker build --platform "$PLATFORM" \
  --label "org.opencontainers.image.title=EoICD和软件高层需求一致性智能检查工具(受控)" \
  --label "org.opencontainers.image.version=$VERSION" \
  --label "org.opencontainers.image.revision=$GIT_REV$GIT_DIRTY" \
  --label "org.opencontainers.image.created=$BUILD_TIME_UTC" \
  --label "com.icd.package=$STAMP" \
  -t "$IMAGE" "$ROOT/backend"

IMAGE_ID="$(docker image inspect --format '{{.Id}}' "$IMAGE")"
IMAGE_ARCH="$(docker image inspect --format '{{.Os}}/{{.Architecture}}' "$IMAGE")"
info "镜像 $IMAGE_ID（$IMAGE_ARCH，tag=$IMAGE_TAG）"

# ---------------------------------------------------------------- 3. 导出归档
say "[3/7] 导出镜像归档（后端 + Redis + Mongo；大镜像压缩需要一两分钟）"
mkdir -p "$ROOT/dist"
if [ -e "$BUNDLE" ]; then
  # 只覆盖本脚本生成的包：没有 BUILD_INFO 说明是别人放的东西，不擅自删
  [ -f "$BUNDLE/BUILD_INFO" ] || die "$BUNDLE 已存在且不是本脚本生成的（缺 BUILD_INFO），请手动处理后重试"
  info "覆盖上一次的同名交付包：$BUNDLE"
  rm -rf "$BUNDLE"
fi
mkdir -p "$BUNDLE"

docker save "$IMAGE" | compress_stream > "$BUNDLE/$ARCHIVE_NAME"
ARCHIVE_SIZE="$(du -h "$BUNDLE/$ARCHIVE_NAME" | cut -f1)"
info "后端归档大小：$ARCHIVE_SIZE"

# Redis 镜像：本机没有就先按目标架构拉取。服务器无外网，必须随包提供，
# 否则编排文件（pull_policy: never）会直接报 image not found。
if ! docker image inspect "$REDIS_IMAGE" >/dev/null 2>&1; then
  info "本机无 $REDIS_IMAGE，先拉取（$PLATFORM）"
  docker pull --platform "$PLATFORM" "$REDIS_IMAGE"
fi
docker save "$REDIS_IMAGE" | compress_stream > "$BUNDLE/$REDIS_ARCHIVE_NAME"
REDIS_ARCHIVE_SIZE="$(du -h "$BUNDLE/$REDIS_ARCHIVE_NAME" | cut -f1)"
info "Redis 归档大小：$REDIS_ARCHIVE_SIZE"

docker save "$MONGO_IMAGE" | compress_stream > "$BUNDLE/$MONGO_ARCHIVE_NAME"
MONGO_ARCHIVE_SIZE="$(du -h "$BUNDLE/$MONGO_ARCHIVE_NAME" | cut -f1)"
info "Mongo 归档大小：$MONGO_ARCHIVE_SIZE"

# ---------------------------------------------------------------- 4. 组装交付包
say "[4/7] 组装交付包"
# compose 中的镜像占位符替换为本次实际 tag，实例标识占位符替换为本次版本 + 出包时间，
# 避免 tag / 项目名与编排文件不一致
sed -e "s|__ICD_BACKEND_IMAGE__|$IMAGE|g" \
    -e "s|__ICD_INSTANCE_SUFFIX__|$INSTANCE_SUFFIX|g" \
  "$ROOT/docker-compose.server.yml" > "$BUNDLE/docker-compose.server.yml"
if grep -q '__ICD_BACKEND_IMAGE__' "$BUNDLE/docker-compose.server.yml"; then
  die "docker-compose.server.yml 中的 __ICD_BACKEND_IMAGE__ 未被替换"
fi
if grep -q '__ICD_INSTANCE_SUFFIX__' "$BUNDLE/docker-compose.server.yml"; then
  die "docker-compose.server.yml 中的 __ICD_INSTANCE_SUFFIX__ 未被替换"
fi
# 包内文档强转 LF：Windows 工作区（core.autocrlf=true）检出为 CRLF，直接拷进包
# 会导致同一文档与上一版仅因行尾不同而被误判为「已变化」，且服务器上编辑 / 比对不便
sed 's/\r$//' "$ROOT/部署说明.md" > "$BUNDLE/部署说明.md"
# 更新说明.md：面向运维的「本版 vs 上一版」部署变化说明；发布前必须人工更新到本版
sed 's/\r$//' "$ROOT/更新说明.md" > "$BUNDLE/更新说明.md"
mkdir -p "$BUNDLE/frontend" "$BUNDLE/backend/output"
cp -r "$ROOT/frontend/dist" "$BUNDLE/frontend/dist"
# .env.example 随包给出；正式 backend/.env 含密钥，由出包人显式放入并按受控渠道传递
cp "$ROOT/backend/.env.example" "$BUNDLE/backend/.env.example"
# 模型注册表模板仅含明显占位值，随包给出供运维在服务器上手工复制为
# backend/models.yaml 后本地填写（chmod 600）。真实 backend/models.yaml 含凭证，
# 构建脚本不生成、不复制，也不随镜像/交付包分发。
cp "$ROOT/backend/models.example.yaml" "$BUNDLE/backend/models.example.yaml"
info "三个镜像归档、frontend/dist、backend/.env.example、backend/models.example.yaml、docker-compose.server.yml、部署说明.md、更新说明.md 已就位"

# 更新说明.md 日期核对：顶部日期（YYYY-MM-DD）应为出包当天，不符则提醒（不阻断构建）
NOTE_DATE="$(sed -n '1s/.*\([0-9]\{4\}-[0-9]\{2\}-[0-9]\{2\}\).*/\1/p' "$ROOT/更新说明.md" | tr -d '\r')"
TODAY="$(date +%Y-%m-%d)"
if [ "$NOTE_DATE" != "$TODAY" ]; then
  printf '\n[提醒] 更新说明.md 顶部日期为「%s」，不是今天（%s）。\n' "${NOTE_DATE:-未标注日期}" "$TODAY"
  printf '       如本版有部署层变化，请先更新该文件再分发（当前内容将原样打进交付包）。\n'
fi

# ---------------------------------------------------------------- 5. 校验值
say "[5/7] 写入 BUILD_INFO 与校验值"
(
  cd "$BUNDLE"
  sha256sum "$ARCHIVE_NAME" > "$ARCHIVE_NAME.sha256"
  sha256sum "$REDIS_ARCHIVE_NAME" > "$REDIS_ARCHIVE_NAME.sha256"
  sha256sum "$MONGO_ARCHIVE_NAME" > "$MONGO_ARCHIVE_NAME.sha256"
)
ARCHIVE_SHA="$(cut -d' ' -f1 < "$BUNDLE/$ARCHIVE_NAME.sha256")"
REDIS_ARCHIVE_SHA="$(cut -d' ' -f1 < "$BUNDLE/$REDIS_ARCHIVE_NAME.sha256")"
MONGO_SHA="$(cut -d' ' -f1 < "$BUNDLE/$MONGO_ARCHIVE_NAME.sha256")"
GIT_SHA="$GIT_REV"
if [ "$GIT_DIRTY" = "-dirty" ]; then
  GIT_SHA="$GIT_REV+（构建时工作区有未提交改动）"
fi
cat > "$BUNDLE/BUILD_INFO" <<EOF
ICD 工具原型 · 服务器交付包
构建时间：$(date '+%Y-%m-%d %H:%M:%S %z')
源码版本：$GIT_SHA
前端产物：frontend/dist（由 npm run build 生成）
镜像标签：$IMAGE
镜像版本：$VERSION
镜像 tag：$IMAGE_TAG
实例项目名：$INSTANCE_PROJECT
镜像 ID：$IMAGE_ID
镜像架构：$IMAGE_ARCH
归档文件：$ARCHIVE_NAME（$ARCHIVE_SIZE）
归档 sha256：$ARCHIVE_SHA
Redis 镜像：$REDIS_IMAGE
Redis 归档：$REDIS_ARCHIVE_NAME（$REDIS_ARCHIVE_SIZE）
Redis 归档 sha256：$REDIS_ARCHIVE_SHA
Mongo 镜像标签：$MONGO_IMAGE
Mongo 镜像架构：$MONGO_ARCH
Mongo 归档文件：$MONGO_ARCHIVE_NAME（$MONGO_ARCHIVE_SIZE）
Mongo 归档 sha256：$MONGO_SHA

--- 机器可读区（部署核对用：arch= / mongo_arch= 供 uname -m 对照，sha256= 供手工校验），请勿改动以下行 ---
image=$IMAGE
image_version=$VERSION
image_tag=$IMAGE_TAG
instance_project=$INSTANCE_PROJECT
arch=$IMAGE_ARCH
archive=$ARCHIVE_NAME
sha256=$ARCHIVE_SHA
redis_image=$REDIS_IMAGE
redis_archive=$REDIS_ARCHIVE_NAME
redis_sha256=$REDIS_ARCHIVE_SHA
mongo_image=$MONGO_IMAGE
mongo_arch=$MONGO_ARCH
mongo_archive=$MONGO_ARCHIVE_NAME
mongo_sha256=$MONGO_SHA
EOF
info "后端镜像 sha256：$ARCHIVE_SHA"
info "Mongo 镜像 sha256：$MONGO_SHA"

# ---------------------------------------------------------------- 6. 更新说明附录
say "[6/7] 生成与上一版交付包的机械对比（追加到本包 更新说明.md）"
emit_prev_diff
info "已写入 更新说明.md 附录（对比基准与逐项结果见文件）"

# ---------------------------------------------------------------- 7. 收尾
say "[7/7] 完成"
info "交付目录：$BUNDLE（$(du -sh "$BUNDLE" | cut -f1)）"
if [ "${NO_TAR:-0}" != "1" ]; then
  TARBALL="$ROOT/dist/icd-deploy-${STAMP}.tar"
  info "打单文件包：$TARBALL（未压缩，内含镜像本身已是 .tar.gz）"
  rm -f "$TARBALL"
  (cd "$ROOT/dist" && tar -cf "icd-deploy-${STAMP}.tar" "icd-deploy-${STAMP}")
  info "单文件大小：$(du -h "$TARBALL" | cut -f1)"
fi

cat <<EOF

下一步：
  1) 把交付目录（或单文件包）拷到服务器；
  2) 服务器上先读包内 更新说明.md（本版部署变化与需 root 的步骤），
     再按 部署说明.md §5 逐条手工执行（不执行任何随包脚本）：
     sha256 校验 → docker load（后端 + Redis + Mongo 三个镜像）→ 目录与 .env →
     内存上限与 Worker 并发 → 启动自检；
  3) 三个镜像归档都要导入：
     docker load -i icd-tool-backend.tar.gz
     docker load -i redis-7-alpine.tar.gz
     docker load -i mongo-image.tar.gz
  4) 首次部署前确认 backend/.env 里的模型地址、密钥与认证配置
     （AUTH_JWT_SECRET、ICD_ADMIN_USERNAME、ICD_ADMIN_PASSWORD）已填好；
  5) 全新部署无需设置 COMPOSE_PROJECT_NAME，编排文件默认使用本包实例项目名
     （BUILD_INFO 的 instance_project=）；升级已有实例必须先按 部署说明.md
     §8.1 第 3 步固定原项目名，再覆盖包内容。

详细说明见交付包内的 部署说明.md。
EOF
