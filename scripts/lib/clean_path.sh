#!/usr/bin/env bash
# Phase 251：把 PATH 里的 **Windows 挂载点（/mnt/*）剔掉**，供启动脚本 source。
#
# 为什么需要（2026-12-02 用户追问「为什么每次启动都有这个问题」）：
#   1. WSL 默认 `[interop] appendWindowsPath=true`（本机 /etc/wsl.conf 没关）→
#      **每开一个 WSL 会话**，PATH 末尾就被追加 80 多个 Windows 目录（/mnt/c/Windows、
#      /mnt/c/Program Files/Java/jdk-*、/mnt/e/GIT/... 之类）；
#   2. 启动脚本 `nohup uvicorn ...` / `celery ...` 把这份 PATH 原样传给服务进程；
#   3. LibreOffice 的启动脚本会先跑 `javaldx`（找 JRE），它顺着 PATH 逐个目录 stat，
#      而 /mnt/* 是 9p 文件系统，stat 极慢 —— 实测**一次 59.6 秒**（干净 PATH 23 毫秒）；
#   4. 于是每次重启服务，第一次 docx→pdf 转换又变回 60 秒：
#      前端 axios 20 秒先超时 → 用户看到「无法在线预览 / timeout of 20000ms exceeded」。
#
# 为什么"每次"都会复现：PATH 是**进程环境**，不进代码、不进数据库，重启即重置；
# 只要服务是用脏 PATH 起的，任何一次转换都要重付这 60 秒。
#
# 两层防护（本文件是第一层，第二层在 `backend/app/services/conversion_engine.py::_clean_path`）：
#   · 第一层（进程级）：服务进程自己就干净 → 所有子进程（soffice、convert、pdftotext…）默认受益；
#   · 第二层（调用级）：`convert_office` 再清洗一次 → 就算有人绕过启动脚本（手工 uvicorn、
#     pytest、celery 单独起）也不会退化成 60 秒。
#
# 用法：`source "$STORE/scripts/lib/clean_path.sh"; tams_clean_path`
tams_clean_path() {
  local IFS=':' out='' p
  for p in $PATH; do
    case "$p" in
      '' | /mnt/*) continue ;;
    esac
    out="${out:+$out:}$p"
  done
  # 全被剔光时给一个安全兜底，否则连 nginx / pg_ctlcluster 都找不到
  [ -n "$out" ] || out='/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin'
  PATH="$out"
  export PATH
}
