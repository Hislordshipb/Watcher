# watcher

Read-only status watcher for any bots on one server. Not related to Msearch.

**What it does**
- One pinned Telegram post lists every bot: a tick if it is up, a cross and a short reason if it is down.
- The post is edited in place (silently). It changes only when something changes, plus once an hour so the "Updated" time proves the watcher is alive. If that time stops moving, the watcher is dead.
- One short push message, only when a bot stays down for 2 runs in a row (about 10 min). When the bot is back, that same message is edited to "back". At most 6 pushes per hour.
- It only reads: `systemctl show`, and read-only SQL (`select 1`, newest file age, connection count).

**Checks per bot** (all settings are in `/etc/watcher/watcher.json`, one entry per bot)
- `unit`: the systemd unit is active and running.
- `env`: file holding `DB_URL=`. If `null`, only the unit is checked.
- `stale_hours`: hours without a new file before it counts as down. `null` skips the check. The query is `freshness_sql` (seconds since the newest row; default is for the Msearch `files` table).
- `section`: optional heading on the board (the adult bots use `adult`).

**Files**
- `watcher.py` the program (standard library only, Python 3.8 or newer; the server has 3.10).
- `watcher.json.example` the current 14 bots. `install.sh` copies it to `/etc/watcher/watcher.json` once; edit that copy, not the example.
- `/etc/watcher/watch.env` holds `ALERT_TOKEN=` and `ALERT_CHAT=` (mode 600). Never in git. `install.sh` copies it from v1.
- `systemd/` the service and the 5-minute timer. `install.sh`, `go_live.sh`, `rollback.sh`. `tests/`.

**Deploy (v1 keeps running until step 6)**
1. `git clone <your private watcher repo> /opt/watcher`
2. `bash /opt/watcher/install.sh` (installs, prints a dry-run board, sends nothing, switches nothing on)
3. `python3 /opt/watcher/watcher.py --init` (sends the board post once; pin it by hand if it says the pin failed)
4. `python3 /opt/watcher/watcher.py --drill` (a fake problem through the real path; it must end with DRILL PASSED)
5. `python3 /opt/watcher/watcher.py --dry-run` (shows the real state of all bots)
6. `bash /opt/watcher/go_live.sh` (runs watcher once; only if that works it turns v1 off and the watcher timer on)
7. Watch it for a day. Back to v1 at any time: `bash /opt/watcher/rollback.sh`

**Update later:** `git -C /opt/watcher pull` (the timer runs the new code at the next run). Adding a bot: add one entry in `/etc/watcher/watcher.json`.

**Tests (no server needed):** `python3 -m unittest discover -s /opt/watcher/tests`
