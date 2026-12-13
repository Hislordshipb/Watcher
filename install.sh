#!/bin/bash
# Installs watcher next to v1. Does NOT switch it on and does NOT touch v1.
set -e
[ "$(id -u)" = 0 ] || { echo "run as root"; exit 1; }
D=$(cd "$(dirname "$0")" && pwd)
command -v psql >/dev/null || { echo "psql is missing"; exit 1; }
python3 -c 'import sys; sys.exit(sys.version_info < (3, 8))' || { echo "python3 3.8 or newer is needed"; exit 1; }
mkdir -p /etc/watcher /var/lib/watcher
if [ ! -f /etc/watcher/watch.env ]; then
  if [ -f /etc/mfinder-watch/watch.env ]; then
    install -m 600 /etc/mfinder-watch/watch.env /etc/watcher/watch.env
    echo "token settings copied from v1 (never printed)"
  else
    echo "create /etc/watcher/watch.env with ALERT_TOKEN= and ALERT_CHAT= (mode 600), then run this again"; exit 1
  fi
fi
[ -f /etc/watcher/watcher.json ] || { install -m 644 "$D/watcher.json.example" /etc/watcher/watcher.json; echo "config created: /etc/watcher/watcher.json"; }
sed "s#/opt/watcher#$D#g" "$D/systemd/watcher.service" > /etc/systemd/system/watcher.service
install -m 644 "$D/systemd/watcher.timer" /etc/systemd/system/watcher.timer
systemctl daemon-reload
echo "== dry run (sends nothing, saves nothing)"
python3 "$D/watcher.py" --dry-run
echo
echo "Installed, NOT switched on. Next: python3 $D/watcher.py --init"
