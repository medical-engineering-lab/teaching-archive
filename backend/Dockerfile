# TAMS 后端镜像（Phase 15 / 层序优化）。
# api 目标：仅 API 服务；worker 目标：额外安装 LibreOffice 与中文字体（Q19 收口）。
#   docker build --target api    -t tams-backend .
#   docker build --target worker -t tams-worker .
#
# Phase 174：worker 阶段额外安装**学校授权的宋体**（backend/fonts/ → /usr/share/fonts/
# truetype/simsun/），并在构建期用 fc-match 断言 SimSun / 宋体 都落在 simsun.ttc 上。
# 缺字体文件时构建**必须失败**（不允许 Noto 顶替，详见 backend/fonts/README.md）。
#
# ★ 层序约定（部署效率，务必遵守）：
#   昂贵的、与业务代码无关的层（系统包 / pip / LibreOffice / 中文字体）必须放在
#   `COPY . .` **之前**。否则任何一行后端代码改动都会击穿这些层：
#   worker 镜像会重装 ~150MB 的 LibreOffice + CJK 字体，在 1.6Mbps 的 ECS 上耗时 15+ 分钟。

FROM python:3.13-slim AS base

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

# python-magic 需要 libmagic（apt 走阿里云镜像，国内构建提速）
RUN sed -i 's@deb.debian.org@mirrors.aliyun.com@g' /etc/apt/sources.list.d/debian.sources 2>/dev/null || true \
    && sed -i 's@deb.debian.org@mirrors.aliyun.com@g' /etc/apt/sources.list 2>/dev/null || true \
    && apt-get update \
    && apt-get install -y --no-install-recommends libmagic1 curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt ./
# 阿里云部署使用国内镜像源，显著提升 pip 安装可靠性与速度
RUN pip install --no-cache-dir -i https://mirrors.aliyun.com/pypi/simple/ -r requirements.txt

# 系统用户与受控目录：与业务代码无关，前置以便被缓存复用
RUN useradd -m -u 10001 tams \
    && mkdir -p /data/storage

# --------------------------------------------------------------------------- #
# worker 变体：LibreOffice + 中文字体（转换引擎 + 打印统一走 PDF）
# ★ 必须放在 COPY . . 之前
# --------------------------------------------------------------------------- #
FROM base AS worker

USER root
# LibreOffice + 中文字体：apt 走阿里云镜像（Debian 官方源国内极慢）
RUN sed -i 's@deb.debian.org@mirrors.aliyun.com@g' /etc/apt/sources.list.d/debian.sources 2>/dev/null || true \
    && sed -i 's@deb.debian.org@mirrors.aliyun.com@g' /etc/apt/sources.list 2>/dev/null || true \
    && apt-get update \
    && apt-get install -y --no-install-recommends \
        libreoffice \
        libreoffice-l10n-zh-cn \
        fonts-noto-cjk \
        fontconfig \
    && rm -rf /var/lib/apt/lists/*

# --------------------------------------------------------------------------- #
# Phase 174：宋体（学校授权字体，必需）
# Phase 185：再加楷体（源表标题）与 Times New Roman（源表拉丁默认字体）
#
# 为什么必须装进镜像：档案 PDF 由 LibreOffice 转 DOCX 得到，DOCX 里写死
# SimSun / 宋体 / 楷体_GB2312 / Times New Roman；容器里没有这些字族时
# fontconfig 会**静默**替换成 Noto Sans CJK / DejaVu，PDF 看着还行、
# `pdffonts` 却不是原字体 —— 学校验收不认。
#
# ★ 字体文件不进 Git（授权 + 单文件 2–22MB）。构建前放到 `backend/fonts/`：
#     backend/fonts/simsun.ttc    常规宋体（含 NSimSun）
#     backend/fonts/simsunb.ttf   宋体扩展（SimSun-ExtB）
#     backend/fonts/simkai.ttf    楷体（族名 KaiTi / 楷体，靠别名对上「楷体_GB2312」）
#     backend/fonts/times*.ttf    Times New Roman（可选；缺了由 Liberation Serif 顶替）
#   见 `backend/fonts/README.md`。缺宋体或楷体时下面的断言会直接让构建失败 ——
#   这是刻意的，不允许「没有字体也把镜像构建成功」。
# ★ 与下面 `COPY . .` 分开：字体属于昂贵且不变的系统层，不能被代码改动击穿缓存。
# --------------------------------------------------------------------------- #
COPY fonts/ /usr/share/fonts/truetype/tams/
COPY deploy/fonts/69-simsun-alias.conf /etc/fonts/conf.d/69-simsun-alias.conf
COPY deploy/fonts/69-kaiti-alias.conf /etc/fonts/conf.d/69-kaiti-alias.conf
RUN fc-cache -fv \
    && for probe in SimSun 宋体 NSimSun; do \
         resolved="$(fc-match -f '%{file}\n' "$probe" | head -n 1)"; \
         echo "fc-match $probe -> $resolved"; \
         case "$resolved" in \
           */simsun.ttc|*/simsunb.ttf) ;; \
           *) echo "ERROR: $probe 未解析到宋体（得到 $resolved），拒绝构建" >&2; exit 1 ;; \
         esac; \
       done \
    && for probe in 楷体_GB2312 KaiTi_GB2312 KaiTi 楷体; do \
         resolved="$(fc-match -f '%{file}\n' "$probe" | head -n 1)"; \
         echo "fc-match $probe -> $resolved"; \
         case "$resolved" in \
           */simkai.ttf) ;; \
           *) echo "ERROR: $probe 未解析到楷体（得到 $resolved），拒绝构建（缺 backend/fonts/simkai.ttf？）" >&2; exit 1 ;; \
         esac; \
       done \
    && resolved="$(fc-match -f '%{file}\n' 'Times New Roman' | head -n 1)"; \
       echo "fc-match Times New Roman -> $resolved"; \
       case "$resolved" in \
         */times*.ttf) ;; \
         *) echo "WARN: Times New Roman 未安装（落在 $resolved）—— 表头/表号里的拉丁字形与原件略有差异，可放 backend/fonts/times.ttf 消除" >&2 ;; \
       esac

# 代码层放最后：改动代码只重建这几层
COPY . .
RUN chown -R tams:tams /data/storage /app
USER tams

# Celery worker 不监听 HTTP 端口；继承 api 的 :8000 健康检查会导致**永久 unhealthy**
# （此前 tams-prod-worker-1 / beat-1 一直是 unhealthy 的假警报，掩盖真实问题）。
# 队列连通性由 Celery 自身心跳与 broker 重连保证，这里显式关闭 HTTP 探针。
HEALTHCHECK NONE

# 与 Phase 10 转换引擎的 beat 排程一致：由 celery worker 执行任务
# ★ P0 修复：-Q 必须与 app/core/celery_app.py 的 QUEUE_* 常量**完全一致**。
#   原为 "office,image,cleanup"（缺 document. 前缀），而代码投递到
#   document.office / document.image / document.cleanup → 只有 document.default 对得上，
#   导致转换任务全部积压在无人监听的队列里（实测 document.office 积压 5 条、
#   document.cleanup 积压 2178 条），文件永远停在 pending。
CMD ["celery", "-A", "app.core.celery_app.celery_app", "worker", \
     "--loglevel=INFO", "--concurrency=2", \
     "-Q", "document.default,document.office,document.image,document.cleanup"]

# --------------------------------------------------------------------------- #
# api 目标
# --------------------------------------------------------------------------- #
FROM base AS api

COPY . .
RUN chown -R tams:tams /data/storage /app
USER tams

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health')"

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]