#!/usr/bin/env bash
# TAMS 保活进程：以"客户端"身份常驻连着 WSL，防止发行版被整机回收。
# 由 启动TAMS.bat 第 3 步以隐藏窗口方式拉起：wsl -d <distro> -e bash <本文件>
# 说明：
#   1) setsid 只能让服务脱离终端，不能阻止 WSL 关闭整个虚拟机；
#      必须有一个活着的 wsl 客户端，发行版才会常驻。
#   2) 用 pidfile 判活，避免 pgrep -f 把检查命令自身也匹配上。
set -u
PIDFILE=/tmp/tams_keepalive.pid

# 已有存活实例则直接退出
if [ -f "$PIDFILE" ]; then
  old=$(cat "$PIDFILE" 2>/dev/null || true)
  if [ -n "$old" ] && kill -0 "$old" 2>/dev/null; then
    exit 0
  fi
fi

echo $$ > "$PIDFILE"
# exec 后进程号不变，pidfile 依然有效
exec sleep 2147483647
