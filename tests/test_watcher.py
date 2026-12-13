import io, json, os, sys, tempfile, unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import watcher as W

T0 = datetime(2026, 12, 12, 14, 0)


class FakeTG:
    def __init__(self):
        self.calls, self.msgs, self.next_id, self.fail, self.reject_html = [], {}, 100, {}, False
    def __call__(self, method, **p):
        self.calls.append((method, p))
        if self.reject_html and p.get("parse_mode") == "HTML":
            return False, "Bad Request: can't parse entities: Unsupported start tag"
        if method in self.fail:
            return False, self.fail[method]
        if method == "sendMessage":
            self.next_id += 1
            self.msgs[self.next_id] = p["text"]
            return True, {"message_id": self.next_id}
        if method == "editMessageText":
            if self.msgs.get(p["message_id"]) == p["text"]:
                return False, "Bad Request: message is not modified"
            self.msgs[p["message_id"]] = p["text"]
            return True, {}
        if method == "deleteMessage":
            self.msgs.pop(p["message_id"], None)
        return True, True
    def n(self, method):
        return sum(1 for m, _ in self.calls if m == method)


class Base(unittest.TestCase):
    def setUp(self):
        self.cfg = W.load_conf(os.path.join(os.path.dirname(__file__), "..", "watcher.json.example"))
        self.down_units, self.db_down, self.age_h, self.nr, self.conns = set(), set(), {}, {}, (82, 500)
        W.TOKEN, W.CHAT = "tok", "chat"
        W.unit_state = lambda u: (("failed", "failed", self.nr.get(u, 0)) if u in self.down_units else ("active", "running", self.nr.get(u, 0)))
        W.db_url = lambda e: "postgresql://u:p@h/" + e
        def psql(url, sql):
            bot = url.split("/")[-1].replace(".env", "")
            if "select 1" == sql:
                return (bot not in self.db_down, "1", 0.01)
            if "pg_stat_activity" in sql:
                return True, f"{self.conns[0]} {self.conns[1]}", 0.01
            return True, str(int(self.age_h.get(bot, 1) * 3600)), 0.01
        W.psql = psql
        W.time.sleep = lambda s: None
        self.tg = FakeTG(); W.tg = self.tg
        self.st = {"checks": {}, "board": {}, "pushes": []}
        self.now = T0
    def step(self, minutes=10):
        self.now += timedelta(minutes=minutes)
        return W.run_once(self.cfg, self.st, self.now)
    def raw(self):
        return self.tg.msgs[self.st["board"]["id"]]
    def board(self):
        return W.plain(self.raw())
    def kill(self, *names):
        for n in names: self.down_units.add("mfinder@" + n)
    def revive(self, *names):
        for n in names: self.down_units.discard("mfinder@" + n)


class Config(Base):
    def test_example_has_14_bots_and_new_keys(self):
        self.assertEqual(len(self.cfg["bots"]), 14)
        self.assertEqual(self.cfg["main_section"], "MOVIE BOTS"); self.assertEqual(self.cfg["style"], "table")
    def test_old_config_without_new_keys_still_loads(self):
        d = tempfile.mkdtemp(); p = os.path.join(d, "c.json")
        with open(p, "w") as f: json.dump({"refresh_minutes": 60, "bots": [{"name": "x", "unit": "u"}]}, f)
        c = W.load_conf(p); self.assertEqual(c["main_section"], "BOTS"); self.assertEqual(c["style"], "table")
    def test_bad_config(self):
        d = tempfile.mkdtemp()
        for name, data in [("a", {"bots": []}), ("b", {"bots": [{"name": "x"}]}),
                           ("c", {"bots": [{"name": "x", "unit": "u"}, {"name": "x", "unit": "v"}]})]:
            p = os.path.join(d, name)
            with open(p, "w") as f: json.dump(data, f)
            with self.assertRaises(ValueError): W.load_conf(p)


class Look(Base):
    def test_all_up_board(self):
        self.age_h.update(tess=4 / 60, btess=2, zendaya=30, joey=0.2); self.step()
        self.assertEqual(self.tg.n("sendMessage"), 1); self.assertEqual(self.tg.n("pinChatMessage"), 1)
        self.assertEqual(self.tg.calls[0][1]["disable_notification"], "true"); self.assertEqual(self.tg.calls[0][1]["parse_mode"], "HTML")
        raw, b = self.raw(), self.board()
        self.assertTrue(raw.startswith("<b>🟢 All systems up</b>")); self.assertIn("14 of 14 up · checked", b)
        self.assertIn('<tg-time unix="%d" format="r">14:10</tg-time>' % int(self.now.timestamp()), raw)
        self.assertIn("▰" * 14, b); self.assertEqual(b.count("🟢"), 16)     # headline + 14 bots + Postgres
        self.assertIn("MOVIE BOTS · 12 OK", b); self.assertIn("ADULT · 2 OK", b)
        self.assertIn("🟢 tess", b); self.assertRegex(b, r"tess\s+4 m"); self.assertRegex(b, r"btess\s+2 h"); self.assertRegex(b, r"zendaya\s+30 h")
        self.assertRegex(b, r"joey\s+12 m")
        self.assertIn("<pre>", raw); self.assertIn("POSTGRES 82 of 500", b)
    def test_down_bots_move_to_top_with_quote_block(self):
        self.step(); self.kill("kevin"); self.age_h["joey"] = 22; self.step(); self.step()
        raw, b = self.raw(), self.board()
        self.assertTrue(raw.startswith("<b>🔴 2 bots need attention</b>")); self.assertIn("12 of 14 up", b)
        self.assertLess(b.index("NEEDS ATTENTION"), b.index("MOVIE BOTS · 10 OK"))
        self.assertIn("<blockquote>not running (failed/failed) since 14:", raw); self.assertIn("no new files for 22 h (limit 18 h)", raw)
        bar = b.split("\n")[2]; self.assertEqual(bar.count("▱"), 2); self.assertEqual(bar[6], "▱"); self.assertEqual(bar[7], "▱")
        self.assertNotIn("🟢 kevin", b)
    def test_one_down_headline(self):
        self.step(); self.db_down.add("vin"); self.step(); self.step()
        self.assertTrue(self.raw().startswith("<b>🔴 1 bot needs attention</b>"))
    def test_list_style(self):
        self.cfg["style"] = "list"; self.age_h["tess"] = 4 / 60; self.step()
        self.assertNotIn("<pre>", self.raw()); self.assertIn("🟢 <b>tess</b>  <i>4 m</i>", self.raw())
    def test_html_escaped(self):
        self.cfg["bots"][1]["label"] = "t<e>&ss"; self.step()
        self.assertIn("t&lt;e&gt;&amp;ss", self.raw()); self.assertIn("t<e>&ss", self.board())
    def test_age_formats(self):
        f = W.fmt_age
        self.assertEqual([f(30), f(120), f(3000), f(5400 + 1), f(20 * 3600), f(60 * 3600), None and f(None)], ["now", "2 m", "50 m", "2 h", "20 h", "2 d", None])
        self.assertEqual(f(None), "")
    def test_postgres_bar_and_alert(self):
        self.step(); self.assertIn("▰▰▱▱▱▱▱▱▱▱", self.board())
        self.conns = (450, 500); self.step(); self.step()
        self.assertIn("🔴 POSTGRES 450 of 500", self.board()); self.assertIn("▰" * 9 + "▱", self.board())
    def test_html_rejected_falls_back_to_plain(self):
        self.tg.reject_html = True; self.step()
        self.assertEqual(self.tg.n("sendMessage"), 2)           # HTML try, then plain
        sent = self.tg.calls[1][1]; self.assertNotIn("parse_mode", sent); self.assertNotIn("<", sent["text"])
        self.assertIn("All systems up", self.raw())


class Board(Base):
    def test_board_is_edited_on_every_run_silently(self):
        self.step(); self.tg.calls.clear()
        self.step(); self.step()
        self.assertEqual(self.tg.n("editMessageText"), 2); self.assertEqual(self.tg.n("sendMessage"), 0)
        self.assertNotIn("disable_notification", self.tg.calls[0][1])   # edits never notify, nothing to silence
    def test_same_second_is_not_edited_twice(self):
        self.step(); self.tg.calls.clear(); W.run_once(self.cfg, self.st, self.now)
        self.assertEqual(self.tg.n("editMessageText"), 0)
    def test_board_gone_sends_new_one(self):
        self.step(); self.tg.fail["editMessageText"] = "Bad Request: message to edit not found"
        self.step(); self.assertEqual(self.tg.n("sendMessage"), 2); self.assertEqual(self.tg.n("pinChatMessage"), 2)
    def test_not_modified_is_ok(self):
        self.step(); self.tg.msgs[self.st["board"]["id"]] = W.render_board(self.cfg, *W.state_view(self.cfg, self.st, self.now + timedelta(minutes=10)), self.now + timedelta(minutes=10))
        self.step(); self.assertTrue(self.st["board"]["hash"])


class Downs(Base):
    def test_one_failing_run_is_not_shown_two_are(self):
        self.step(); self.kill("kevin"); self.step()
        self.assertEqual(self.tg.n("sendMessage"), 1); self.assertIn("🟢 kevin", self.board())
        self.step()
        self.assertIn("🔴 kevin", self.board()); self.assertIn("13 of 14 up", self.board())
        pushes = [p for m, p in self.tg.calls if m == "sendMessage" and p["text"].startswith("🔴")]
        self.assertEqual(len(pushes), 1); self.assertTrue(pushes[0]["text"].startswith("🔴 <b>kevin</b>: not running"))
        self.assertNotIn("disable_notification", pushes[0])
    def test_recovery_edits_the_same_push_to_back(self):
        self.step(); self.kill("kevin"); self.step(); self.step()
        pid = self.st["pushes"][0]["id"]; self.revive("kevin"); self.step()
        self.assertTrue(self.tg.msgs[pid].startswith("✅ <b>kevin</b>: back at"))
        self.assertIn("🟢 kevin", self.board()); self.assertTrue(self.st["pushes"][0]["closed"])
        self.assertEqual(self.tg.n("deleteMessage"), 0)
    def test_restart_count_in_reason(self):
        self.step(); self.kill("kevin"); self.step(); self.nr["mfinder@kevin"] = 3; self.step()
        self.assertIn("restarted 3x", self.board())
    def test_storm_is_one_push_then_partial_recovery(self):
        self.step(); names = ["kevin", "vin", "zendaya", "zendayax", "main"]; self.kill(*names)
        self.step(); self.step()
        sent = [p["text"] for m, p in self.tg.calls if m == "sendMessage"][1:]
        self.assertEqual(len(sent), 1); self.assertTrue(sent[0].startswith("🔴 <b>5 problems</b>"))
        self.revive("kevin", "vin"); self.step()
        t = self.tg.msgs[self.st["pushes"][0]["id"]]
        self.assertTrue(t.startswith("🔴 <b>3 problems</b>")); self.assertIn("✅ back at", t)
        self.revive("zendaya", "zendayax", "main"); self.step()
        self.assertTrue(self.tg.msgs[self.st["pushes"][0]["id"]].startswith("✅"))
    def test_flapping_is_rate_limited(self):
        self.cfg["max_pushes_per_hour"] = 3; self.step()
        for _ in range(5):
            self.kill("kevin"); self.step(1); self.step(1); self.revive("kevin"); self.step(1)
        self.assertEqual(len([p for m, p in self.tg.calls if m == "sendMessage"][1:]), 3)
    def test_push_send_failure_retries_next_run(self):
        self.step(); self.kill("kevin"); self.step(); self.tg.fail["sendMessage"] = "HTTPError"
        self.step(); self.assertNotIn("🔴 kevin", self.board())
        del self.tg.fail["sendMessage"]; self.step()
        self.assertIn("🔴 kevin", self.board()); self.assertEqual(len(self.st["pushes"]), 1)
    def test_stale_limits_and_no_fresh_check_when_unit_down(self):
        self.step(); self.age_h["joey"] = 22; self.step(); self.step()
        self.assertIn("no new files for 22 h (limit 18 h)", self.board())
        self.age_h["btess"] = 90; self.step(); self.step()
        self.assertIn("🟢 btess", self.board())
        self.kill("tess"); self.age_h["tess"] = 99; self.step(); self.step()
        self.assertNotIn("no new files for 99", self.board())
    def test_db_down(self):
        self.step(); self.db_down.add("vin"); self.step(); self.step()
        self.assertIn("database not answering since", self.board())
    def test_bot_without_env_only_unit_check(self):
        self.cfg["bots"].append({"name": "x", "unit": "x", "label": "x", "env": None, "stale_hours": None, "section": "", "freshness_sql": ""})
        res, _ = W.run_checks(self.cfg)
        self.assertEqual([k for k, *_ in res if k.startswith("x:")], ["x:unit"])


class Parts(unittest.TestCase):
    def test_psql_password_not_in_argv(self):
        argv, env = W.psql_cmd("postgresql://bot:p%40ss%2Fw@db.local:5433/main?sslmode=require", "select 1")
        self.assertNotIn("p@ss/w", " ".join(argv)); self.assertNotIn("p%40ss", " ".join(argv))
        self.assertEqual(env["PGPASSWORD"], "p@ss/w"); self.assertEqual(env["PGSSLMODE"], "require")
        self.assertEqual(argv[:9], ["psql", "-h", "db.local", "-p", "5433", "-U", "bot", "-d", "main"])
    def test_psql_socket_style_and_fallback(self):
        argv, env = W.psql_cmd("postgresql://bot:pw@/main?host=/var/run/postgresql", "select 1")
        self.assertIn("/var/run/postgresql", argv); self.assertNotIn("pw", " ".join(argv))
        argv, env = W.psql_cmd("weird-string", "select 1")
        self.assertEqual(argv[:2], ["psql", "weird-string"])
    def test_plain_strips_tags(self):
        self.assertEqual(W.plain("<b>a &amp; b</b><pre>x</pre>"), "a & bx")


class Modes(Base):
    def run_main(self, *args):
        if not hasattr(self, "sdir"): self.sdir = tempfile.mkdtemp()
        W.STATE = os.path.join(self.sdir, "s.json")
        W.load_conf = lambda p=None, _c=self.cfg: _c
        buf = io.StringIO()
        with redirect_stdout(buf): rc = W.main(["w"] + list(args))
        return rc, buf.getvalue()
    def test_dry_run_sends_nothing_and_shows_raw_state(self):
        self.kill("kevin")
        rc, out = self.run_main("--dry-run")
        self.assertEqual(rc, 0); self.assertEqual(len(self.tg.calls), 0)
        self.assertIn("1 bot needs attention", out); self.assertIn("🔴 kevin", out); self.assertNotIn("<b>", out)
    def test_version(self):
        rc, out = self.run_main("--version"); self.assertEqual(out.strip(), W.VERSION)
    def test_preview_sends_both_styles_silently(self):
        rc, out = self.run_main("--preview"); self.assertEqual(rc, 0)
        sent = [p for m, p in self.tg.calls if m == "sendMessage"]
        self.assertEqual(len(sent), 2); self.assertIn("style: table", sent[0]["text"]); self.assertIn("<pre>", sent[0]["text"])
        self.assertIn("style: list", sent[1]["text"]); self.assertNotIn("<pre>", sent[1]["text"])
    def test_init_then_drill(self):
        rc, out = self.run_main("--init"); self.assertEqual(rc, 0); self.assertIn("pinned", out)
        rc, out = self.run_main("--drill")
        self.assertEqual(rc, 0); self.assertIn("DRILL PASSED", out); self.assertIn("ok    Telegram accepts the new formatting", out)
        self.assertEqual(self.tg.n("deleteMessage"), 2)
        final = list(self.tg.msgs.values())[0]
        self.assertNotIn("DRILL", final); self.assertTrue(final.startswith("<b>🟢 All systems up</b>"))
    def test_drill_reports_rejected_formatting_but_still_passes(self):
        self.run_main("--init"); self.tg.reject_html = True
        rc, out = self.run_main("--drill"); self.assertIn("FAIL  Telegram accepts the new formatting", out); self.assertIn("fall back to plain text", out)
    def test_drill_without_board_refuses(self):
        rc, out = self.run_main("--drill"); self.assertEqual(rc, 1); self.assertIn("--init first", out)
    def test_hello(self):
        rc, out = self.run_main("--hello"); self.assertEqual(rc, 0); self.assertIn("sent", out)
    def test_init_pin_failure_is_told(self):
        self.tg.fail["pinChatMessage"] = "Bad Request: not enough rights"
        rc, out = self.run_main("--init"); self.assertEqual(rc, 0); self.assertIn("pin it by hand", out)
    def test_state_survives_between_runs(self):
        d = tempfile.mkdtemp(); W.STATE = os.path.join(d, "s.json")
        st = W.load(); W.run_once(self.cfg, st, T0); W.save(st)
        st2 = W.load(); self.assertEqual(st2["board"]["id"], st["board"]["id"]); self.assertEqual(st2["ages"], st["ages"])
        self.tg.calls.clear(); W.run_once(self.cfg, st2, T0 + timedelta(minutes=10))
        self.assertEqual([m for m, _ in self.tg.calls], ["editMessageText"])


if __name__ == "__main__":
    unittest.main(verbosity=1)
