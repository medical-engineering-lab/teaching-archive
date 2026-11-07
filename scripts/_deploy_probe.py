"""部署辅助：paramiko 直连阿里云 ECS（凭据仅本次会话使用，不落盘明文）。"""

from __future__ import annotations

import os
import sys

import paramiko

HOST = "112.124.62.53"
USER = "root"
# 密码经环境变量传入，避免出现在命令行历史/进程列表
PASSWORD = os.environ["DEPLOY_PWD"]


def connect() -> paramiko.SSHClient:
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(HOST, port=22, username=USER, password=PASSWORD, timeout=15, banner_timeout=15)
    return client


def run(client: paramiko.SSHClient, cmd: str, timeout: int = 120) -> tuple[int, str]:
    _, stdout, stderr = client.exec_command(cmd, timeout=timeout)
    out = stdout.read().decode("utf-8", "replace")
    err = stderr.read().decode("utf-8", "replace")
    code = stdout.channel.recv_exit_status()
    text = (out + ("\n[stderr] " + err if err.strip() else "")).strip()
    return code, text


if __name__ == "__main__":
    c = connect()
    checks = [
        ("系统", "cat /etc/os-release | head -2"),
        ("内核/架构", "uname -m"),
        ("Docker", "docker --version 2>&1 || echo NO_DOCKER"),
        ("Compose", "docker compose version 2>&1 | head -1 || echo NO_COMPOSE"),
        ("磁盘", "df -h / | tail -1"),
        ("内存", "free -h | head -2 | tail -1"),
        ("CPU", "nproc"),
        ("占用 80/5432/6379", "ss -tlnp | grep -E ':(80|5432|6379)\\b' || echo FREE"),
        ("已跑容器", "docker ps --format '{{.Names}}' 2>/dev/null | head -10 || echo -"),
    ]
    for title, cmd in checks:
        code, text = run(c, cmd)
        print(f"== {title} (exit={code}) ==\n{text}\n")
    c.close()
