#!/usr/bin/env bash
# Idempotent Ubuntu hardening + Docker + heartbeat cron bootstrap for an HLT Hostinger box (KAT-783).
# Run as root on Ubuntu 24.04 KVM 2 after SSH key access is verified.
set -euo pipefail

echo "[hlt-box] Hardening SSH (key-only, no password auth)..."
install -d -m 0755 /etc/ssh/sshd_config.d
cat >/etc/ssh/sshd_config.d/00-hlt-hardening.conf <<'EOF'
PasswordAuthentication no
KbdInteractiveAuthentication no
ChallengeResponseAuthentication no
PermitRootLogin prohibit-password
PubkeyAuthentication yes
MaxAuthTries 4
EOF
sshd -t
systemctl reload ssh || systemctl reload sshd

echo "[hlt-box] Configuring UFW firewall (22/tcp, 80/tcp, 443/tcp only)..."
apt-get update -qq
DEBIAN_FRONTEND=noninteractive apt-get install -y -qq ufw unattended-upgrades curl ca-certificates python3
ufw default deny incoming
ufw default allow outgoing
ufw allow 22/tcp comment "SSH"
ufw allow 80/tcp comment "Caddy HTTP ACME"
ufw allow 443/tcp comment "Caddy HTTPS"
if ip link show tailscale0 >/dev/null 2>&1; then
  ufw allow in on tailscale0 comment "Tailscale private mesh"
fi
ufw --force enable

echo "[hlt-box] Enabling unattended security upgrades..."
dpkg-reconfigure -f noninteractive unattended-upgrades || true

if ! command -v docker >/dev/null 2>&1; then
  echo "[hlt-box] Installing Docker Engine..."
  curl -fsSL https://get.docker.com | sh
fi
systemctl enable --now docker
docker compose version

echo "[hlt-box] Installing 30-minute Katailyst heartbeat cron..."
install -d -m 0700 /etc/hlt
install -d -m 0755 /opt/hlt-box /var/log/hlt-watchdogs
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [ "$SCRIPT_DIR/heartbeat.py" != "/opt/hlt-box/heartbeat.py" ]; then
  install -m 0755 "$SCRIPT_DIR/heartbeat.py" /opt/hlt-box/heartbeat.py
else
  chmod 0755 /opt/hlt-box/heartbeat.py
fi
cat >/etc/cron.d/hlt-agent-heartbeat <<'EOF'
SHELL=/bin/sh
PATH=/usr/local/sbin:/usr/local/bin:/sbin:/bin:/usr/sbin:/usr/bin
*/30 * * * * root /usr/bin/python3 /opt/hlt-box/heartbeat.py >> /var/log/hlt-watchdogs/heartbeat.log 2>&1
EOF
chmod 0644 /etc/cron.d/hlt-agent-heartbeat

echo "[hlt-box] Hardening complete. Next: populate /etc/hlt/heartbeat.env and .env, then run: docker compose up -d"
