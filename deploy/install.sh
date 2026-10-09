#!/usr/bin/env bash
# Install or update sigbot on a fresh Ubuntu 24.04 server. Run as root from the unpacked folder:
#   tar xzf sigbot.tgz -C /root/sigbot-src && cd /root/sigbot-src && bash deploy/install.sh
set -euo pipefail

apt-get update -q
apt-get install -y -q python3-venv rsync
timedatectl set-timezone UTC

id sigbot >/dev/null 2>&1 || useradd --system --home-dir /opt/sigbot --shell /usr/sbin/nologin sigbot
mkdir -p /opt/sigbot/data
# Copy the code; never overwrite the server's .env or data/ (database, mapping, KILL file).
rsync -a --delete --exclude .env --exclude data --exclude .venv --exclude .git ./ /opt/sigbot/
python3 -m venv /opt/sigbot/.venv
/opt/sigbot/.venv/bin/pip install -q --upgrade pip
/opt/sigbot/.venv/bin/pip install -q /opt/sigbot
chown -R sigbot:sigbot /opt/sigbot
if [ -f /opt/sigbot/.env ]; then chmod 600 /opt/sigbot/.env; fi

cp deploy/sigbot.service /etc/systemd/system/sigbot.service
systemctl daemon-reload
systemctl enable sigbot
if [ -f /opt/sigbot/.env ] && [ -f /opt/sigbot/data/mapping.csv ]; then
  systemctl restart sigbot
  echo "sigbot (re)started. Logs: journalctl -u sigbot -f"
else
  echo "Installed. Next: create /opt/sigbot/.env, run 'sudo -u sigbot /opt/sigbot/.venv/bin/sigbot map'"
  echo "from /opt/sigbot, then: systemctl start sigbot"
fi
