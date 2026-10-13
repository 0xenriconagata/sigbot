#!/usr/bin/env bash
# Install or update sigbot on a fresh Ubuntu 24.04 server. Run as root from the unpacked folder:
#   tar xzf sigbot.tgz -C /root/sigbot-src && cd /root/sigbot-src && bash deploy/install.sh
# Three services: sigbot (the trader), sigbot-feed (the realtime feed recorder) and sigbot-dash (the dashboard,
# a private page on 127.0.0.1); the last two never trade.
set -euo pipefail
umask 022

# This copies the current folder to /opt/sigbot as root: make sure it is the unpacked project.
cd "$(dirname "$0")/.."
if [ ! -f pyproject.toml ] || [ ! -f deploy/sigbot.service ] || [ ! -f deploy/sigbot-feed.service ] || [ ! -f deploy/sigbot-dash.service ]; then
  echo "Run this from the unpacked sigbot folder: bash deploy/install.sh" >&2
  exit 1
fi

export DEBIAN_FRONTEND=noninteractive  # a fresh VM may still be running its first updates: wait for the lock
apt-get -o DPkg::Lock::Timeout=300 update -q
apt-get -o DPkg::Lock::Timeout=300 install -y -q python3-venv rsync
timedatectl set-timezone UTC

# An update must not start a service its owner disabled: remember each one's state before touching anything.
UNITS="sigbot sigbot-feed sigbot-dash"
declare -A installed enabled
for unit in $UNITS; do
  installed[$unit]=0
  [ -f "/etc/systemd/system/$unit.service" ] && installed[$unit]=1
  enabled[$unit]=0
  systemctl is-enabled --quiet "$unit" 2>/dev/null && enabled[$unit]=1
  systemctl stop "$unit" 2>/dev/null || true  # never replace the code under a running process
done

id sigbot >/dev/null 2>&1 || useradd --system --home-dir /opt/sigbot --shell /usr/sbin/nologin sigbot
mkdir -p /opt/sigbot/data
# Copy the code; never overwrite the server's .env or data/ (databases, mapping, KILL file).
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

cp deploy/sigbot.service deploy/sigbot-feed.service deploy/sigbot-dash.service /etc/systemd/system/
systemctl daemon-reload
for unit in $UNITS; do
  if [ "${installed[$unit]}" = 1 ] && [ "${enabled[$unit]}" = 0 ]; then
    echo "$unit is disabled: code updated, left stopped. Start it with: systemctl enable --now $unit"
    continue
  fi
  systemctl enable "$unit"
  needs="/opt/sigbot/.env"
  [ "$unit" = sigbot ] && needs="$needs /opt/sigbot/data/mapping.csv"
  ready=1
  for f in $needs; do [ -f "$f" ] || ready=0; done
  if [ "$ready" = 1 ]; then
    systemctl restart "$unit"
    echo "$unit (re)started. Logs: journalctl -u $unit -f"
  else
    echo "$unit installed, not started yet: it needs $needs"
  fi
done
if [ ! -f /opt/sigbot/.env ] || [ ! -f /opt/sigbot/data/mapping.csv ]; then
  echo "Next: create /opt/sigbot/.env, run 'sudo -u sigbot /opt/sigbot/.venv/bin/sigbot map'"
  echo "from /opt/sigbot, then: systemctl start sigbot sigbot-feed sigbot-dash"
fi
