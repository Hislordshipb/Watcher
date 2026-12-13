#!/bin/bash
# Installs or updates watcher. Safe to re-run: keeps your config and token, takes the timer interval from the config.
# Does NOT switch anything on and does NOT touch v1.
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
python3 - "$D/watcher.json.example" <<'PYEOF'
import json, sys   # add any NEW setting the owner's config does not have yet; never change existing ones
ex = json.load(open(sys.argv[1])); p = "/etc/watcher/watcher.json"; c = json.load(open(p))
add = [k for k in ex if k != "bots" and k not in c and k != "refresh_minutes"]
for k in add: c[k] = ex[k]
if add: json.dump(c, open(p, "w"), indent=1); print("config: added", ", ".join(add))
PYEOF
I=$(python3 -c "import json; print(int(json.load(open('/etc/watcher/watcher.json')).get('interval_minutes', 5)))") || { echo "bad interval_minutes in /etc/watcher/watcher.json"; exit 1; }
sed "s#/opt/watcher#$D#g" "$D/systemd/watcher.service" > /etc/systemd/system/watcher.service
sed "s/^OnUnitActiveSec=.*/OnUnitActiveSec=${I}min/" "$D/systemd/watcher.timer" > /etc/systemd/system/watcher.timer
systemctl daemon-reload
systemctl is-enabled --quiet watcher.timer 2>/dev/null && { systemctl restart watcher.timer; echo "timer restarted: every ${I} min"; }
echo "== dry run (sends nothing, saves nothing)"
python3 "$D/watcher.py" --dry-run
echo
echo "Installed / updated. If watcher.timer is already on it keeps running; a first install is NOT switched on yet (next: python3 $D/watcher.py --init)."
