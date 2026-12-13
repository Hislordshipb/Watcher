#!/bin/bash
# Switches v1 off and watcher on. If watcher.service fails its first run, v1 stays on.
[ "$(id -u)" = 0 ] || { echo "run as root"; exit 1; }
systemctl start watcher.service || {
  echo "watcher.service FAILED on its first run:"; journalctl -u watcher -n 20 --no-pager
  echo "v1 is still on, nothing was switched. Send me the lines above."; exit 1; }
systemctl disable --now mfinder-watch.timer
systemctl enable --now watcher.timer
echo "watcher is ON, v1 timer is OFF."; systemctl list-timers watcher.timer --no-pager
