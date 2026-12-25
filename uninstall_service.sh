#!/usr/bin/env bash
# 本地影院 —— Linux 一键卸载 systemd 服务
# 用法： sudo bash uninstall_service.sh
set -euo pipefail

SERVICE_NAME="local-cinema"
UNIT_FILE="/etc/systemd/system/${SERVICE_NAME}.service"

if [ "$(id -u)" -ne 0 ]; then
  echo "需要管理员权限，正在用 sudo 重新运行..."
  exec sudo bash "$0" "$@"
fi

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if systemctl list-unit-files 2>/dev/null | grep -q "^${SERVICE_NAME}.service" || [ -f "$UNIT_FILE" ]; then
  systemctl disable --now "$SERVICE_NAME" 2>/dev/null || true
  rm -f "$UNIT_FILE"
  systemctl daemon-reload
  systemctl reset-failed "$SERVICE_NAME" 2>/dev/null || true
  echo "✔ 已停止并卸载 systemd 服务：${SERVICE_NAME}"
else
  echo "systemd 服务 ${SERVICE_NAME} 未安装，无需卸载。"
fi

# 清理残留的手动进程
pkill -f "$DIR/server.py" 2>/dev/null || true