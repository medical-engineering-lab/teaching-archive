# TAMS 前端生产镜像（Phase 15 修正）。
# 直接服务本地已构建的 dist/，不在容器内执行 npm ci / build，
# 避免部署机依赖 npm 网络（本机此前即因 npm registry 网络受限受阻）。
#
# 构建前置（在本机，已具备代理/VPN 环境时执行）：
#   cd frontend && npm install && npm run build
# 产物 dist/ 已含 public/pdf（cmaps / standard_fonts）中文渲染资源。
# 若后续改动前端源码，需在本机重新 build 后重新打包部署。

FROM nginx:1.27-alpine

COPY nginx-frontend.conf /etc/nginx/conf.d/default.conf
COPY dist /usr/share/nginx/html

EXPOSE 80

HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
    CMD wget -qO- http://127.0.0.1/ >/dev/null 2>&1 || exit 1

CMD ["nginx", "-g", "daemon off;"]
