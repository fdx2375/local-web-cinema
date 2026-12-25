#!/usr/bin/env bash
# 本地影院 —— Linux 一键安装 systemd 服务
# 用法： sudo bash install_service.sh
set -euo pipefail

SERVICE_NAME="local-cinema"
UNIT_FILE="/etc/systemd/system/${SERVICE_NAME}.service"

if [ "$(id -u)" -ne 0 ]; then
  echo "需要管理员权限，正在用 sudo 重新运行..."
  exec sudo bash "$0" "$@"
fi

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SERVER="$DIR/server.py"
NSSM_UNUSED="$DIR/tools/nssm.exe"

if [ ! -f "$SERVER" ]; then
  echo "找不到 $SERVER"
  exit 1
fi

PYTHON="$(command -v python3 || true)"
if [ -z "$PYTHON" ]; then
  echo "未找到 python3，请先安装 Python 3。"
  exit 1
fi

# 从 config.json 读取端口（读不到就用 8765）
PORT="$("$PYTHON" - "$DIR/config.json" <<'PY'
import json, sys
p = 8765
try:
    c = json.load(open(sys.argv[1], encoding="utf-8-sig"))
    p = int(c.get("port") or c.get("端口") or 8765)
except Exception:
    pass
print(p)
PY
)"

# 如果之前装过同名服务，先停掉
if systemctl list-unit-files 2>/dev/null | grep -q "^${SERVICE_NAME}.service"; then
  systemctl stop "$SERVICE_NAME" 2>/dev/null || true
fi

# 结束手动启动的旧进程，避免端口被占
pkill -f "$SERVER" 2>/dev/null || true
sleep 0.5

cat > "$UNIT_FILE" <<EOF
[Unit]
Description=本地影院 - 本地网页视频播放器
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory=$DIR
ExecStart=$PYTHON $SERVER --no-browser
Restart=always
RestartSec=2

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable --now "$SERVICE_NAME"

# 如果启用了 ufw / firewalld，顺手放行端口（局域网访问用）
if command -v ufw >/dev/null 2>&1 && ufw status 2>/dev/null | grep -q "Status: active"; then
  ufw allow "${PORT}/tcp" >/dev/null 2>&1 || true
  echo "已用 ufw 放行 TCP ${PORT}"
fi
if command -v firewall-cmd >/dev/null 2>&1 && firewall-cmd --state >/dev/null 2>&1; then
  firewall-cmd --permanent --add-port="${PORT}/tcp" >/dev/null 2>&1 || true
  firewall-cmd --reload >/dev/null 2>&1 || true
  echo "已用 firewalld 放行 TCP ${PORT}"
fi

OK=0
for _ in $(seq 1 20); do
  sleep 0.5
  if command -v curl >/dev/null 2>&1; then
    if curl -fsS "http://127.0.0.1:${PORT}/api/list" >/dev/null 2>&1; then OK=1; break; fi
  else
    if "$PYTHON" - "$PORT" <<'PY'
import sys, urllib.request
urllib.request.urlopen(f"http://127.0.0.1:{sys.argv[1]}/api/list", timeout=1).read(200)
PY
    then OK=1; break; fi
  fi
done

echo
if [ "$OK" = "1" ]; then
  echo "✔ 已安装并启动 systemd 服务：${SERVICE_NAME}（开机自动启动）"
  echo "  本机访问：http://127.0.0.1:${PORT}/"
  echo "  局域网访问：请把 config.json 的 \\"host\\" 设为 \\"0.0.0.0\\" 后执行 sudo systemctl restart ${SERVICE_NAME}"
  echo "  查看状态：systemctl status ${SERVICE_NAME}"
else
  echo "服务已注册但暂未响应，请查看日志：journalctl -u ${SERVICE_NAME} -n 50"
fi