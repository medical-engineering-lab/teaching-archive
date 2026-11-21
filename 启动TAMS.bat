@echo off
setlocal
set DISTRO=Ubuntu-20.04
set STORE=/mnt/h/档案

echo.
echo ============================================
echo   TAMS 教学档案管理系统 - 一键启动
echo ============================================
echo.

echo [1/4] 检查 WSL 状态...
wsl -d %DISTRO% -e bash -lc "echo ok" >NUL 2>&1
if errorlevel 1 (
  echo       WSL 未就绪，正在唤醒（首次冷启动约 10-30 秒）...
  wsl -d %DISTRO% -e bash -lc "echo ok" >NUL 2>&1
)

echo [2/4] 启动服务（PostgreSQL / Redis / 后端 / Celery / Nginx）...
wsl -u root -d %DISTRO% -- bash %STORE%/scripts/start_services.sh
if errorlevel 1 (
  echo.
  echo [失败] 启动脚本返回错误，请把上面的输出发给维护人员。
  pause
  exit /b 1
)

echo.
echo [3/4] 启动保活进程（防止 WSL 整机回收把服务一起带走）...
wsl -d %DISTRO% -e bash -lc "test -f /tmp/tams_keepalive.pid && kill -0 $(cat /tmp/tams_keepalive.pid) 2>/dev/null" >NUL 2>&1
if errorlevel 1 (
  powershell -NoProfile -WindowStyle Hidden -Command "Start-Process -FilePath 'wsl.exe' -ArgumentList '-d','%DISTRO%','-e','bash','%STORE%/scripts/keepalive.sh' -WindowStyle Hidden"
  echo       已启动后台保活（隐藏窗口，不占桌面）。
) else (
  echo       保活进程已在运行，跳过。
)

echo.
echo [4/4] 自检...
wsl -d %DISTRO% -e bash -lc "curl -s -o /dev/null -w 'HTTP %%{http_code}' http://127.0.0.1:8088/; echo"
echo.
echo ============================================
echo   访问地址: http://localhost:8088
echo   演示账号: GM / 1234567890  (超级管理员)
echo             院系管理员 / 1234567890
echo             wangxm / 1234567890  (教师)
echo ============================================
echo.
echo 服务在后台运行，本窗口可直接关闭。
echo 彻底停止全部服务（含保活）：wsl --shutdown
echo.

start "" http://localhost:8088
ping -n 5 127.0.0.1 >NUL
endlocal
exit /b 0
