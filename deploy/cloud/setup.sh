#!/usr/bin/env bash
# JARVIS cloud server setup (v1.5). Run ON the server (Ubuntu 22.04/24.04), normally via scripts/push_cloud.ps1:
#   sudo bash setup.sh <upload-dir> <timezone> <with-data: 0|1>
# Safe to run again: it updates the code and keeps the server's data. JARVIS listens on 127.0.0.1 only; Tailscale
# publishes it as HTTPS inside your tailnet (no public port, no funnel).
set -euo pipefail

SRC="${1:-/tmp/jarvis-upload}"
TZ_NAME="${2:-UTC}"
WITH_DATA="${3:-0}"
APP=/opt/jarvis

echo "==> Packages"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq python3 python3-venv python3-pip curl ca-certificates >/dev/null
PY=python3
if ! $PY -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)'; then
  echo "Python 3.11+ is needed (Ubuntu 24.04 ships 3.12)." >&2
  exit 1
fi

# Small free-tier VMs have ~1 GB RAM: add swap once so pip installs do not run out of memory.
if [ ! -f /swapfile ] && [ "$(awk '/MemTotal/ {print $2}' /proc/meminfo)" -lt 2000000 ]; then
  echo "==> Adding 1 GB swap"
  fallocate -l 1G /swapfile && chmod 600 /swapfile && mkswap /swapfile >/dev/null && swapon /swapfile
  echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

echo "==> User and folders"
id jarvis >/dev/null 2>&1 || useradd --system --home-dir "$APP" --shell /usr/sbin/nologin jarvis
mkdir -p "$APP/data/logs" "$APP/workspace"

systemctl stop jarvis 2>/dev/null || true

echo "==> Code"
rm -rf "$APP/backend" "$APP/frontend" "$APP/deploy"
tar -xzf "$SRC/jarvis-bundle.tgz" -C "$APP"
install -m 600 "$SRC/cloud.env" "$APP/.env"
if [ "$WITH_DATA" = "1" ] && [ -f "$SRC/jarvis.db" ]; then
  if [ -f "$APP/data/jarvis.db" ]; then
    cp "$APP/data/jarvis.db" "$APP/data/jarvis.db.before-upload.$(date +%s)"
  fi
  install -m 600 "$SRC/jarvis.db" "$APP/data/jarvis.db"
  rm -f "$APP/data/jarvis.db-wal" "$APP/data/jarvis.db-shm"
  echo "    copied the laptop's database (memories, chat, approvals)"
fi
chown -R jarvis:jarvis "$APP"

echo "==> Python environment"
[ -d "$APP/.venv" ] || sudo -u jarvis $PY -m venv "$APP/.venv"
sudo -u jarvis "$APP/.venv/bin/pip" install -q --upgrade pip
sudo -u jarvis "$APP/.venv/bin/pip" install -q -r "$APP/requirements.txt"

echo "==> Service"
cat > /etc/systemd/system/jarvis.service <<UNIT
[Unit]
Description=JARVIS (cloud)
After=network-online.target
Wants=network-online.target

[Service]
User=jarvis
Group=jarvis
WorkingDirectory=$APP
Environment=TZ=$TZ_NAME
ExecStart=$APP/.venv/bin/python -m backend.run
Restart=always
RestartSec=5
NoNewPrivileges=true
PrivateTmp=true
ProtectHome=true
ProtectSystem=strict
ReadWritePaths=$APP/data $APP/workspace $APP/.env

[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable --now jarvis >/dev/null
for _ in $(seq 1 30); do
  curl -fs http://127.0.0.1:5000/api/health >/dev/null && break
  sleep 1
done
curl -fs http://127.0.0.1:5000/api/health || { echo "JARVIS did not start: journalctl -u jarvis -n 50" >&2; exit 1; }
echo

echo "==> Tailscale"
command -v tailscale >/dev/null || curl -fsSL https://tailscale.com/install.sh | sh
if ! tailscale status >/dev/null 2>&1; then
  echo "    Open the link below and sign in with the SAME Tailscale account as your laptop and iPhone:"
  tailscale up --hostname=jarvis-cloud
fi
tailscale serve --bg 5000 >/dev/null
echo "==> Done. JARVIS cloud is at:"
tailscale serve status | grep -o 'https://[^ ]*' | head -1
