# watcher

Read-only status watcher for any bots on one server. Not related to Msearch.

**What it does**
- One pinned Telegram post lists every bot. Down bots come first under NEEDS ATTENTION, each with its reason in a quote block. Then the sections (aligned list, age of the newest file per bot), a bar with one block per bot, and a Postgres line.
- The post says "checked N minutes ago" with a live Telegram clock. It is edited silently on every run (every 10 min), so if that clock passes about 25 minutes the watcher itself is dead.
- One short push message, only when a bot stays down for 2 runs in a row. When the bot is back, that same message is edited to "back". At most 6 pushes per hour.
- It only reads: `systemctl show`, and read-only SQL (`select 1`, newest file age, connection count).
- If Telegram ever rejects the formatting, it resends as plain text by itself.

**Settings** (`/etc/watcher/watcher.json`, one entry per bot; `install.sh` never overwrites your values, it only adds new settings)
- top level: `title`, `main_section` (heading of the bots without a `section`), `style` (`table` or `list`), `interval_minutes` (the timer reads it), `fails_needed`, `db_slow_s`, `conn_pct`, `max_pushes_per_hour`, `conns_from`, `freshness_sql`.
- per bot: `name`, `unit`, `env` (file holding `DB_URL=`; `null` = unit check only), `stale_hours` (`null` = no freshness check), `label`, `section`, optional `freshness_sql` (seconds since the newest row).
- secrets: `/etc/watcher/watch.env` holds `ALERT_TOKEN=` and `ALERT_CHAT=` (mode 600). Never in git.

**Modes** (`python3 /opt/watcher/watcher.py ...`)
- `--dry-run` real checks, prints the board as plain text, sends nothing.
- `--preview` sends two preview messages (table and list style) with the real state, so you can see them in Telegram. Delete them afterwards.
- `--init` sends the board post once and pins it. `--drill` fake problem through the real path, ends `DRILL PASSED` or `DRILL FAILED`. `--hello` test message. `--version`.

**First install** (v1 keeps running until `go_live.sh`)
1. `git clone <repo> /opt/watcher`
2. `bash /opt/watcher/install.sh`
3. `python3 /opt/watcher/watcher.py --init` (pin it if it says the pin failed)
4. `python3 /opt/watcher/watcher.py --drill`
5. `bash /opt/watcher/go_live.sh`
Back to v1 at any time: `bash /opt/watcher/rollback.sh`.

**Update** (no restart needed; the timer runs the new code at its next run)
1. `git -C /opt/watcher pull`
2. `bash /opt/watcher/install.sh` (adds new settings, takes the timer interval from the config, keeps your token and bots)
3. `python3 /opt/watcher/watcher.py --preview` and look at both styles; `style` is in the config.

Changing the interval: edit `interval_minutes` in `/etc/watcher/watcher.json`, then `bash /opt/watcher/install.sh`.

**Tests (no server needed):** `python3 -m unittest discover -s /opt/watcher/tests`
