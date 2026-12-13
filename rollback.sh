#!/bin/bash
# Back to v1: watcher off, v1 timer on. v1 files were never touched.
[ "$(id -u)" = 0 ] || { echo "run as root"; exit 1; }
systemctl disable --now watcher.timer
systemctl enable --now mfinder-watch.timer
echo "v1 is ON, watcher is OFF."; systemctl list-timers mfinder-watch.timer --no-pager
