#!/usr/bin/env python3
"""watcher: read-only checks of bots.
One pinned board post (edited in place) lists every bot: a tick if up, a cross and a reason if down.
One short push message only when a bot stays down; it is edited to "back" when the bot recovers."""
import hashlib, html, json, os, re, subprocess, sys, time, urllib.error, urllib.parse, urllib.request
from datetime import datetime

VERSION = "1.1"
H = 3600
CONF = os.environ.get("WATCH_CONF", "/etc/watcher/watcher.json")
STATE = os.environ.get("WATCH_STATE", "/var/lib/watcher/state.json")
ENVFILE = os.environ.get("WATCH_ENV", "/etc/watcher/watch.env")
TOKEN, CHAT = os.environ.get("ALERT_TOKEN", ""), os.environ.get("ALERT_CHAT", "")
FRESH_SQL = ("select coalesce(extract(epoch from (now() at time zone 'utc') - max(indexed_at))::bigint, 0) from files")
DEFAULTS = {"title": "Bots", "main_section": "BOTS", "style": "table", "interval_minutes": 5, "fails_needed": 2,
            "db_slow_s": 5.0, "conn_pct": 80, "max_pushes_per_hour": 6, "freshness_sql": FRESH_SQL,
            "conns_from": "", "bots": []}


# ---------- config ----------
def load_conf(path=None):
    with open(path or CONF) as f:
        cfg = dict(DEFAULTS, **json.load(f))
    seen = set()
    for b in cfg["bots"]:
        for k in ("name", "unit"):
            if not b.get(k):
                raise ValueError(f"bot entry without '{k}': {b}")
        if b["name"] in seen or ":" in b["name"]:
            raise ValueError(f"bad or duplicate bot name: {b['name']}")
        seen.add(b["name"])
        b.setdefault("label", b["name"]); b.setdefault("env", None)
        b.setdefault("stale_hours", None); b.setdefault("section", ""); b.setdefault("freshness_sql", "")
    if not cfg["bots"]:
        raise ValueError("no bots in the config")
    return cfg


def load_envfile():
    global TOKEN, CHAT
    if TOKEN and CHAT:
        return
    try:
        with open(ENVFILE) as f:
            for line in f:
                k, _, v = line.strip().partition("=")
                if k == "ALERT_TOKEN" and not TOKEN: TOKEN = v.strip().strip("\"'")
                if k == "ALERT_CHAT" and not CHAT: CHAT = v.strip().strip("\"'")
    except OSError:
        pass


# ---------- low level ----------
def run(cmd, env=None):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=40, env=env)
        return r.returncode, r.stdout.strip()
    except Exception as e:
        return 99, str(e)


def unit_state(unit):
    rc, out = run(["systemctl", "show", unit, "-p", "ActiveState", "-p", "SubState", "-p", "NRestarts"])
    d = dict(l.split("=", 1) for l in out.splitlines() if "=" in l)
    try:
        nr = int(d.get("NRestarts", "0") or 0)
    except ValueError:
        nr = 0
    return d.get("ActiveState", "?"), d.get("SubState", "?"), nr


def db_url(envfile):
    try:
        with open(envfile) as f:
            for line in f:
                if line.startswith("DB_URL="):
                    return line.split("=", 1)[1].strip().strip("\"'").replace("+asyncpg", "")
    except OSError:
        pass
    return None


def psql_cmd(url, sql):
    """argv and extra env for psql. The password goes in PGPASSWORD, never in the argument list (ps shows arguments)."""
    base = ["-X", "-A", "-t", "-c", sql]
    extra = {"PGCONNECT_TIMEOUT": "5", "PGOPTIONS": "-c statement_timeout=20000"}
    try:
        u = urllib.parse.urlsplit(url)
        q = dict(urllib.parse.parse_qsl(u.query))
        host = q.get("host") or u.hostname
        if u.scheme not in ("postgresql", "postgres") or not (u.username and u.path[1:]):
            raise ValueError
        argv = ["psql"]
        if host: argv += ["-h", host]
        port = u.port or q.get("port")
        if port: argv += ["-p", str(port)]
        argv += ["-U", urllib.parse.unquote(u.username), "-d", urllib.parse.unquote(u.path[1:])] + base
        if u.password: extra["PGPASSWORD"] = urllib.parse.unquote(u.password)
        if q.get("sslmode"): extra["PGSSLMODE"] = q["sslmode"]
        return argv, extra
    except Exception:
        return ["psql", url] + base, extra


def psql(url, sql):
    argv, extra = psql_cmd(url, sql)
    t = time.time()
    rc, out = run(argv, dict(os.environ, **extra))
    return rc == 0, out, time.time() - t


def tg(method, **p):
    """Telegram call. Returns (ok, result or error text). Never prints the token."""
    if not TOKEN or not CHAT:
        return False, "ALERT_TOKEN or ALERT_CHAT missing"
    try:
        r = urllib.request.urlopen(f"https://api.telegram.org/bot{TOKEN}/{method}",
                                   urllib.parse.urlencode(p).encode(), timeout=20)
        j = json.loads(r.read().decode())
        return bool(j.get("ok")), j.get("result")
    except urllib.error.HTTPError as e:
        try:
            return False, json.loads(e.read().decode()).get("description", f"HTTP {e.code}")
        except Exception:
            return False, f"HTTP {e.code}"
    except Exception as e:
        return False, type(e).__name__


# ---------- checks ----------
def run_checks(cfg):
    res, info = [], {"ages": {}}
    for b in cfg["bots"]:
        n = b["name"]
        act, sub, nr = unit_state(b["unit"])
        up = act == "active" and sub == "running"
        res.append((f"{n}:unit", up, f"not running ({act}/{sub})", nr))
        if not b["env"]:
            continue
        url = db_url(b["env"])
        if not url:
            res.append((f"{n}:db", False, f"cannot read DB_URL from {b['env']}", None))
            continue
        ok, out, secs = psql(url, "select 1")
        res.append((f"{n}:db", ok and secs <= cfg["db_slow_s"],
                    "database " + (f"slow ({secs:.1f}s)" if ok else "not answering"), None))
        if ok and up and b["stale_hours"]:
            ok2, out2, _ = psql(url, b["freshness_sql"] or cfg["freshness_sql"])
            if ok2 and out2.isdigit():
                age, lim = int(out2) / H, b["stale_hours"]
                info["ages"][n] = int(out2)
                res.append((f"{n}:fresh", age <= lim, f"no new files for {age:.0f} h (limit {lim} h)", None))
            else:
                res.append((f"{n}:fresh", False, "cannot read the files table", None))
    src = next((b for b in cfg["bots"] if b["name"] == cfg["conns_from"] and b["env"]), None) \
        or next((b for b in cfg["bots"] if b["env"]), None)
    url = db_url(src["env"]) if src else None
    if url:
        ok, out, _ = psql(url, "select count(*) || ' ' || current_setting('max_connections') from pg_stat_activity")
        try:
            used, mx = map(int, out.split())
            info["pg"] = [used, mx]
            res.append(("pg:conns", used * 100 < cfg["conn_pct"] * mx, f"Postgres: {used} of {mx} connections in use", None))
        except ValueError:
            pass
    return res, info


def evaluate(cfg, results, st, ts):
    new, rec = [], []
    for key, ok, reason, nr in results:
        c = st["checks"].setdefault(key, {"fails": 0, "alerted": False, "reason": "", "since": None, "nr0": None, "nr": None})
        if ok:
            if c["alerted"]:
                rec.append(key)
            c.update(fails=0, alerted=False, since=None, nr0=None, nr=nr)
        else:
            c["fails"] += 1
            c["reason"] = reason
            if c["fails"] == 1:
                c["since"], c["nr0"] = ts, nr
            c["nr"] = nr
            if c["fails"] >= cfg["fails_needed"] and not c["alerted"]:
                c["alerted"] = True
                new.append(key)
    return new, rec


# ---------- text ----------
def esc(t):
    return html.escape(str(t), quote=False)


def plain(t):
    return html.unescape(re.sub(r"<[^>]+>", "", t))


def fmt_since(ts, now):
    d = datetime.fromtimestamp(ts)
    return f"{d:%H:%M}" if (now - d).total_seconds() < 20 * H else f"{d:%d %b %H:%M}"


def fmt_age(sec):
    if sec is None:
        return ""
    if sec < 90 * 60:
        return "now" if sec < 90 else f"{round(sec / 60)} m"
    if sec < 48 * H:
        return f"{round(sec / H)} h"
    return f"{round(sec / 86400)} d"


def reason_text(key, c, now):
    kind = key.split(":")[-1]
    t = c.get("reason", "")
    if kind in ("unit", "db") and c.get("since"):
        t += f" since {fmt_since(c['since'], now)}"
    if kind == "unit" and c.get("nr") is not None and c.get("nr0") is not None and c["nr"] > c["nr0"]:
        t += f" · restarted {c['nr'] - c['nr0']}x"
    return t


def label_of(cfg, key):
    n = key.split(":")[0]
    return next((b["label"] for b in cfg["bots"] if b["name"] == n), "Postgres")


def state_view(cfg, st, now):
    down = {}
    for b in cfg["bots"]:
        r = [reason_text(f"{b['name']}:{k}", st["checks"][f"{b['name']}:{k}"], now)
             for k in ("unit", "db", "fresh") if st["checks"].get(f"{b['name']}:{k}", {}).get("alerted")]
        if r:
            down[b["name"]] = r
    pg = None
    if st.get("pg"):
        pg = (not st["checks"].get("pg:conns", {}).get("alerted"), st["pg"][0], st["pg"][1])
    return down, pg, st.get("ages", {})


def render_board(cfg, down, pg, ages, now, style=None):
    """The pinned board as Telegram HTML. Down bots first, then the sections with an aligned list."""
    style = style or cfg["style"]
    bots = cfg["bots"]; n = len(bots); bad = sum(1 for b in bots if down.get(b["name"]))
    head = "🟢 All systems up" if not bad else "🔴 " + (f"{bad} bot needs attention" if bad == 1 else f"{bad} bots need attention")
    stamp = f'{n - bad} of {n} up · checked <tg-time unix="{int(now.timestamp())}" format="r">{now:%H:%M}</tg-time>'
    bar = "".join("▱" if down.get(b["name"]) else "▰" for b in bots)
    out = [f"<b>{esc(head)}</b>", stamp, f"<code>{bar}</code>"]
    if bad:
        out += ["", "<b>NEEDS ATTENTION</b>"]
        for b in bots:
            if down.get(b["name"]):
                out += [f"🔴 <b>{esc(b['label'])}</b>", f"<blockquote>{esc(' · '.join(down[b['name']]))}</blockquote>"]
    secs = []
    for b in bots:
        title = (b["section"] or cfg["main_section"]).upper()
        if not secs or secs[-1][0] != title:
            secs.append((title, []))
        secs[-1][1].append(b)
    w = max(len(b["label"]) for b in bots)
    for title, members in secs:
        ok = [b for b in members if not down.get(b["name"])]
        if not ok:
            continue
        out += ["", f"<b>{esc(title)} · {len(ok)} OK</b>"]
        if style == "list":
            out += [f"🟢 <b>{esc(b['label'])}</b>  <i>{esc(fmt_age(ages.get(b['name'])))}</i>".rstrip() for b in ok]
        else:
            rows = [f"🟢 {esc(b['label'].ljust(w))} {fmt_age(ages.get(b['name'])).rjust(4)}".rstrip() for b in ok]
            out.append("<pre>" + "\n".join(rows) + "</pre>")
    if pg:
        filled = max(0, min(10, round(10 * pg[1] / pg[2]))) if pg[2] else 0
        out += ["", f"{'🟢' if pg[0] else '🔴'} <b>POSTGRES</b> <code>{pg[1]} of {pg[2]}</code> <code>{'▰' * filled}{'▱' * (10 - filled)}</code>"]
    return "\n".join(out)


def push_text(cfg, st, p, now):
    ck = st["checks"]
    still = [k for k in p["keys"] if ck.get(k, {}).get("alerted")]
    back = [k for k in p["keys"] if k not in still]
    names = lambda ks: ", ".join(dict.fromkeys(label_of(cfg, k) for k in ks))
    hm = f"{now:%H:%M}"
    if not still:
        return f"✅ <b>{esc(names(back))}</b>: back at {hm}"
    if len(still) == 1 and not back:
        return f"🔴 <b>{esc(label_of(cfg, still[0]))}</b>: {esc(reason_text(still[0], ck[still[0]], now))}"
    out = [f"🔴 <b>{len(still)} problems</b>"] + [f"• <b>{esc(label_of(cfg, k))}</b>: {esc(reason_text(k, ck[k], now))}" for k in still]
    if back:
        out.append(f"✅ back at {hm}: {esc(names(back))}")
    return "\n".join(out)


# ---------- telegram actions ----------
def say(method, text, **p):
    """sendMessage / editMessageText as HTML; if Telegram rejects the markup, retry once as plain text."""
    ok, res = tg(method, text=text, parse_mode="HTML", **p)
    if not ok and "parse entities" in str(res):
        print("Telegram rejected the HTML, sending plain text:", res)
        ok, res = tg(method, text=plain(text), **p)
    return ok, res


def gone(res):
    s = str(res)
    return "not found" in s or "can't be edited" in s


def send_board(st, text, h, ts, pin=True):
    ok, res = say("sendMessage", text, chat_id=CHAT, disable_notification="true")
    if not ok:
        print("board send failed:", res)
        return False
    st["board"] = {"id": res["message_id"], "hash": h, "ts": ts}
    if pin:
        ok2, r2 = tg("pinChatMessage", chat_id=CHAT, message_id=res["message_id"], disable_notification="true")
        print("board pinned" if ok2 else f"board sent; pin it by hand (pin failed: {r2})")
    return True


def update_board(cfg, st, now, ts, force_new=False):
    down, pg, ages = state_view(cfg, st, now)
    text = render_board(cfg, down, pg, ages, now)
    h = hashlib.sha1(text.encode()).hexdigest()
    b = st.setdefault("board", {})
    if force_new or not b.get("id"):
        return send_board(st, text, h, ts)
    if h != b.get("hash"):          # the "checked ... ago" stamp changes on every run, so the board is edited each run (silent)
        ok, res = say("editMessageText", text, chat_id=CHAT, message_id=b["id"])
        if ok or "not modified" in str(res):
            b.update(hash=h, ts=ts)
        elif gone(res):
            return send_board(st, text, h, ts)
        else:
            print("board edit failed:", res)
    return True


def handle_pushes(cfg, st, new, ts, now):
    pushes = st.setdefault("pushes", [])
    if new and len([p for p in pushes if ts - p["t"] < H]) < cfg["max_pushes_per_hour"]:
        for p in pushes:
            if not p["closed"]:
                p["keys"] = [k for k in p["keys"] if k not in new]
        p = {"keys": list(new), "t": ts, "closed": False, "id": None, "text": ""}
        text = push_text(cfg, st, p, now)
        ok, res = say("sendMessage", text, chat_id=CHAT)
        if ok:
            p["id"], p["text"] = res["message_id"], text
            pushes.append(p)
        else:
            print("push send failed:", res)
            for k in new:
                st["checks"][k]["alerted"] = False      # undo, so the next run tries again
    for p in pushes:
        if p["closed"] or not p["id"]:
            continue
        if not p["keys"]:
            p["closed"] = True
            continue
        text = push_text(cfg, st, p, now)
        done = True
        if text != p["text"]:
            ok, res = say("editMessageText", text, chat_id=CHAT, message_id=p["id"])
            if ok or "not modified" in str(res):
                p["text"] = text
            elif gone(res):
                p["closed"] = True
                continue
            else:
                done = False
        if done and not any(st["checks"].get(k, {}).get("alerted") for k in p["keys"]):
            p["closed"] = True
    st["pushes"] = [p for p in pushes if not p["closed"] or ts - p["t"] < 24 * H][-30:]


def run_once(cfg, st, now):
    ts = now.timestamp()
    results, info = run_checks(cfg)
    if "pg" in info:
        st["pg"] = info["pg"]
    st.setdefault("ages", {}).update(info["ages"])
    new, rec = evaluate(cfg, results, st, ts)
    handle_pushes(cfg, st, new, ts, now)
    update_board(cfg, st, now, ts)
    return new, rec


# ---------- state and modes ----------
def load():
    try:
        with open(STATE) as f:
            st = json.load(f)
    except Exception:
        st = {}
    for k, v in (("checks", {}), ("board", {}), ("pushes", [])):
        st.setdefault(k, v)
    return st


def save(st):
    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    tmp = STATE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(st, f)
    os.replace(tmp, STATE)


def raw_view(cfg, now):
    results, info = run_checks(cfg)
    down = {}
    for key, ok, reason, nr in results:
        if not ok and key != "pg:conns":
            down.setdefault(key.split(":")[0], []).append(reason)
    pgbad = any(k == "pg:conns" and not ok for k, ok, _, _ in results)
    pg = (not pgbad, info["pg"][0], info["pg"][1]) if "pg" in info else None
    return down, pg, info["ages"]


def dry_run(cfg, now):
    down, pg, ages = raw_view(cfg, now)
    print(plain(render_board(cfg, down, pg, ages, now)))
    print(f"\n(dry run, watcher {VERSION}: nothing sent, nothing saved; a cross here is the raw state, the real run waits {cfg['fails_needed']} runs)")


def preview(cfg, now):
    """Sends two preview messages (table style and list style) from the real state, so the owner can pick a look."""
    down, pg, ages = raw_view(cfg, now)
    for style in ("table", "list"):
        ok, res = say("sendMessage", f"<b>PREVIEW, style: {style}</b> (delete me)\n\n" + render_board(cfg, down, pg, ages, now, style), chat_id=CHAT, disable_notification="true")
        print(f"preview {style}: " + ("sent" if ok else f"FAILED: {res}"))
    return 0


def drill(cfg, st, now):
    def step(name, r):
        print(("ok    " if r[0] else "FAIL  ") + name + ("" if r[0] else f": {r[1]}"))
        return r[0]
    b = st.get("board", {})
    if not b.get("id"):
        print("no board yet: run --init first"); return 1
    down, pg, ages = state_view(cfg, st, now)
    text = render_board(cfg, down, pg, ages, now)
    good = step("edit the board (adds a DRILL line)", say("editMessageText", text + "\n\nDRILL: fake problem line, ignore", chat_id=CHAT, message_id=b["id"]))
    ok, res = say("sendMessage", "🔴 <b>DRILL drill-bot</b>: not running (fake), ignore", chat_id=CHAT)
    good &= step("send a push", (ok, res))
    time.sleep(3)
    if ok:
        good &= step("edit the push to 'back'", say("editMessageText", "✅ <b>DRILL drill-bot</b>: back", chat_id=CHAT, message_id=res["message_id"]))
        good &= step("delete the push", tg("deleteMessage", chat_id=CHAT, message_id=res["message_id"]))
    fmt = tg("sendMessage", chat_id=CHAT, parse_mode="HTML", text='DRILL format test: <b>bold</b> <pre>aligned</pre> <blockquote>quote</blockquote> <tg-time unix="%d" format="r">now</tg-time>' % int(now.timestamp()))
    step("Telegram accepts the new formatting (pre, quote, live relative time)", fmt)
    if fmt[0]:
        tg("deleteMessage", chat_id=CHAT, message_id=fmt[1]["message_id"])
    else:
        print("      (the watcher will fall back to plain text on its own)")
    good &= step("restore the board", say("editMessageText", text, chat_id=CHAT, message_id=b["id"]))
    print("DRILL PASSED" if good else "DRILL FAILED: do not switch on, send me the lines above")
    return 0 if good else 1


def main(argv=None):
    argv = sys.argv if argv is None else argv
    load_envfile()
    if "--version" in argv:
        print(VERSION); return 0
    if "--hello" in argv:
        ok, res = tg("sendMessage", chat_id=CHAT, text="✅ watcher: test message")
        print("sent" if ok else f"send FAILED: {res}")
        return 0 if ok else 1
    cfg = load_conf()
    now = datetime.now()
    if "--dry-run" in argv:
        dry_run(cfg, now); return 0
    if "--preview" in argv:
        return preview(cfg, now)
    st = load()
    if "--drill" in argv:
        return drill(cfg, st, now)
    if "--init" in argv:
        down, pg, ages = state_view(cfg, st, now)
        text = render_board(cfg, down, pg, ages, now)
        ok = send_board(st, text, hashlib.sha1(text.encode()).hexdigest(), now.timestamp())
        save(st); return 0 if ok else 1
    run_once(cfg, st, now)
    save(st)
    return 0


if __name__ == "__main__":
    sys.exit(main())
