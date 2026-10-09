#!/usr/bin/env bash
# Install or update sigbot on a fresh Ubuntu 24.04 server. Run as root from the unpacked folder:
#   tar xzf sigbot.tgz -C /root/sigbot-src && cd /root/sigbot-src && bash deploy/install.sh
set -euo pipefail
umask 022

# This copies the current folder to /opt/sigbot as root: make sure it is the unpacked project.
cd "$(dirname "$0")/.."
if [ ! -f pyproject.toml ] || [ ! -f deploy/sigbot.service ]; then
  echo "Run this from the unpacked sigbot folder: bash deploy/install.sh" >&2
  exit 1
fi

export DEBIAN_FRONTEND=noninteractive  # a fresh VM may still be running its first updates: wait for the lock
apt-get -o DPkg::Lock::Timeout=300 update -q
apt-get -o DPkg::Lock::Timeout=300 install -y -q python3-venv rsync
timedatectl set-timezone UTC

# An update must not start a bot its owner disabled: remember the state before touching anything.
first_install=1
[ -f /etc/systemd/system/sigbot.service ] && first_install=0
was_enabled=0
systemctl is-enabled --quiet sigbot 2>/dev/null && was_enabled=1
systemctl stop sigbot 2>/dev/null || true  # never replace the code under a running bot

id sigbot >/dev/null 2>&1 || useradd --system --home-dir /opt/sigbot --shell /usr/sbin/nologin sigbot
mkdir -p /opt/sigbot/data
# Copy the code; never overwrite the server's .env or data/ (database, mapping, KILL file).
rsync -a --delete --exclude .env --exclude data --exclude .venv --exclude .git ./ /opt/sigbot/
python3 -m venv /opt/sigbot/.venv
/opt/sigbot/.venv/bin/pip install -q --upgrade pip
/opt/sigbot/.venv/bin/pip install -q /opt/sigbot
# The code and the venv stay root's and read-only to others; the bot account owns only its data and settings.
chown -R root:root /opt/sigbot
find /opt/sigbot \( -path /opt/sigbot/data -o -path /opt/sigbot/.env \) -prune -o -exec chmod go-w,a+rX {} +
chown -R sigbot:sigbot /opt/sigbot/data
chmod 700 /opt/sigbot/data
if [ -f /opt/sigbot/.env ]; then chown sigbot:sigbot /opt/sigbot/.env && chmod 600 /opt/sigbot/.env; fi

cp deploy/sigbot.service /etc/systemd/system/sigbot.service
systemctl daemon-reload
if [ "$first_install" = 0 ] && [ "$was_enabled" = 0 ]; then
  echo "sigbot is disabled: code updated, bot left stopped. Start it with: systemctl enable --now sigbot"
  exit 0
fi
systemctl enable sigbot
if [ -f /opt/sigbot/.env ] && [ -f /opt/sigbot/data/mapping.csv ]; then
  systemctl restart sigbot
  echo "sigbot (re)started. Logs: journalctl -u sigbot -f"
else
  echo "Installed. Next: create /opt/sigbot/.env, run 'sudo -u sigbot /opt/sigbot/.venv/bin/sigbot map'"
  echo "from /opt/sigbot, then: systemctl start sigbot"
fi
