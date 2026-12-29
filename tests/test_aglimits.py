"""Tests for aglimits. Run: /usr/bin/python3 -I tests/test_aglimits.py"""
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest

SCRIPT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "aglimits")
NOW = 1_800_000_000


def load(cache_dir, codex_home):
    """A fresh copy of the script as a module, pointed at throwaway directories."""
    loader = importlib.machinery.SourceFileLoader("aglimits", SCRIPT)
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader("aglimits", loader))
    sys.dont_write_bytecode = True
    loader.exec_module(module)
    module.CACHE_DIR = cache_dir
    module.CLAUDE_FILE = os.path.join(cache_dir, "claude.json")
    module.CODEX_FILE = os.path.join(cache_dir, "codex.json")
    module.SYNC_FILE = os.path.join(cache_dir, "sync.json")
    module.CODEX_HOME = codex_home
    return module


def claude_payload(session, api_ms, five, five_reset, week=None, week_reset=None):
    limits = {"five_hour": {"used_percentage": five, "resets_at": five_reset}}
    if week is not None:
        limits["seven_day"] = {"used_percentage": week, "resets_at": week_reset}
    return {"session_id": session, "cost": {"total_api_duration_ms": api_ms}, "rate_limits": limits}


def codex_line(ts, primary, secondary=None, limit_id="codex", plan="plus"):
    limits = {"limit_id": limit_id, "primary": primary, "secondary": secondary, "plan_type": plan}
    return json.dumps({"timestamp": ts, "type": "event_msg",
                       "payload": {"type": "token_count", "info": None, "rate_limits": limits}})


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.m = load(os.path.join(self.tmp.name, "cache"), os.path.join(self.tmp.name, "codex"))

    def rollout(self, name, lines, mtime):
        directory = os.path.join(self.m.CODEX_HOME, "sessions", "2027", "01", "15")
        os.makedirs(directory, exist_ok=True)
        path = os.path.join(directory, "rollout-%s.jsonl" % name)
        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        os.utime(path, (mtime, mtime))
        return path

    def provider(self, key, five, week, five_reset=NOW + 3600, week_reset=NOW + 300000):
        windows = [{"used": 100 - five, "resets_at": five_reset, "minutes": 300},
                   {"used": 100 - week, "resets_at": week_reset, "minutes": 10080}]
        return {"key": key, "name": dict(self.m.NAMES)[key], "updated_at": NOW, "plan": "",
                "views": [self.m.view(w, NOW) for w in windows]}


class ClaudeCapture(Base):
    def windows(self):
        return self.m.load_claude()["windows"]

    def used(self, slot="five_hour"):
        return self.windows()[slot]["used"]

    def transcript(self, name, mtime):
        path = os.path.join(self.tmp.name, name + ".jsonl")
        open(path, "w").close()
        os.utime(path, (mtime, mtime))
        return path

    def report(self, session, api_ms, five, now=NOW, transcript=None, week=None):
        payload = claude_payload(session, api_ms, five, NOW + 3600, week, NOW + 86400)
        if transcript:
            payload["transcript_path"] = transcript
        return self.m.capture_claude(payload, now)

    def test_records_both_windows(self):
        self.assertTrue(self.report("a", 10, 23.5, week=41.2))
        self.assertEqual(self.windows()["five_hour"],
                         {"used": 23.5, "resets_at": NOW + 3600, "minutes": 300, "as_of": 0})
        self.assertEqual(self.used("seven_day"), 41.2)

    def test_first_reports_are_ordered_by_transcript_time_not_by_size(self):
        # seen on a real account: idle sessions repeat 85% and 99% of a weekly limit that now reads 28%
        self.report("idle", 500, 99, transcript=self.transcript("idle", NOW - 90000))
        self.report("busy", 700, 28, transcript=self.transcript("busy", NOW - 30))
        self.assertEqual(self.used(), 28)
        self.assertFalse(self.report("idle2", 900, 85, transcript=self.transcript("idle2", NOW - 4000)))
        self.assertEqual(self.used(), 28)

    def test_idle_session_repeating_itself_never_overrides_a_later_answer(self):
        self.report("idle", 500, 99, transcript=self.transcript("idle", NOW - 90000))
        self.report("busy", 700, 28, transcript=self.transcript("busy", NOW - 30))
        # the idle transcript gets touched without an answer (a local command): still the old reading
        self.assertFalse(self.report("idle", 500, 99, now=NOW + 60, transcript=self.transcript("idle", NOW + 50)))
        self.assertEqual(self.used(), 28)

    def test_new_answer_wins_whether_usage_rose_or_fell(self):
        self.report("a", 10, 80)
        self.assertTrue(self.report("a", 25, 5, now=NOW + 10))
        self.assertEqual(self.used(), 5)
        self.assertTrue(self.report("b", 5, 40, now=NOW + 20, transcript=self.transcript("b", NOW + 20)))
        self.assertTrue(self.report("a", 30, 41, now=NOW + 30))
        self.assertEqual(self.used(), 41)
        self.assertFalse(self.report("b", 5, 40, now=NOW + 40))
        self.assertEqual(self.used(), 41)

    def test_same_numbers_from_a_new_answer_are_not_a_change(self):
        self.report("a", 10, 30)
        self.assertFalse(self.report("a", 20, 30, now=NOW + 5))
        self.assertEqual(self.m.load_claude()["updated_at"], NOW + 5)

    def test_missing_window_keeps_the_recorded_one(self):
        self.report("a", 10, 30, week=50)
        self.report("a", 20, 35, now=NOW + 5)
        self.assertEqual(self.used("seven_day"), 50)

    def test_unusable_payloads_change_nothing(self):
        for payload in (None, [], {}, {"rate_limits": None}, {"rate_limits": {"five_hour": None}},
                        {"rate_limits": {"five_hour": {"used_percentage": "99", "resets_at": NOW}}},
                        {"rate_limits": {"five_hour": {"used_percentage": True, "resets_at": NOW}}},
                        {"rate_limits": {"five_hour": {"used_percentage": 5, "resets_at": 12}}},
                        {"rate_limits": {"five_hour": {"used_percentage": float("nan"), "resets_at": NOW}}}):
            self.assertFalse(self.m.capture_claude(payload, NOW))
        self.assertIsNone(self.m.load_claude())

    def test_usage_is_clamped(self):
        self.report("a", 10, 250, week=-4)
        self.assertEqual(self.used(), 100.0)
        self.assertEqual(self.used("seven_day"), 0.0)

    def test_cache_is_private(self):
        self.report("a", 10, 1)
        self.assertEqual(os.stat(self.m.CLAUDE_FILE).st_mode & 0o777, 0o600)
        self.assertEqual(os.stat(self.m.CACHE_DIR).st_mode & 0o777, 0o700)


class CodexRollouts(Base):
    FIVE = {"used_percent": 25.0, "window_minutes": 300, "resets_at": NOW + 3600}
    WEEK = {"used_percent": 62.0, "window_minutes": 10080, "resets_at": NOW + 400000}

    def test_reads_the_last_event(self):
        early = dict(self.FIVE, used_percent=5.0)
        self.rollout("a", [codex_line("2027-01-15T08:00:00.000Z", early, self.WEEK),
                           '{"type":"response_item","payload":{"text":"\\"rate_limits\\" in a message"}}',
                           codex_line("2027-01-15T08:05:00.000Z", self.FIVE, self.WEEK)], NOW)
        snap = self.m.load_codex()
        self.assertEqual(snap["windows"]["five_hour"]["used"], 25.0)
        self.assertEqual(snap["windows"]["seven_day"]["minutes"], 10080)
        self.assertEqual(snap["plan"], "plus")

    def test_newest_event_across_files_wins(self):
        self.rollout("old", [codex_line("2027-01-15T08:00:00.000Z", dict(self.FIVE, used_percent=90.0))], NOW - 50)
        self.rollout("new", [codex_line("2027-01-15T09:00:00.000Z", dict(self.FIVE, used_percent=11.0))], NOW)
        self.assertEqual(self.m.load_codex()["windows"]["five_hour"]["used"], 11.0)

    def test_account_limit_preferred_over_model_scoped(self):
        self.rollout("a", [codex_line("2027-01-15T08:00:00.000Z", self.FIVE, self.WEEK),
                           codex_line("2027-01-15T08:01:00.000Z", dict(self.FIVE, used_percent=1.0),
                                      limit_id="codex_other")], NOW)
        self.assertEqual(self.m.load_codex()["windows"]["five_hour"]["used"], 25.0)

    def test_window_length_decides_the_slot(self):
        self.rollout("a", [codex_line("2027-01-15T08:00:00.000Z", self.WEEK, None)], NOW)
        self.assertEqual(list(self.m.load_codex()["windows"]), ["seven_day"])

    def test_resets_in_seconds_and_event_split_by_chunk_edge(self):
        primary = {"used_percent": 40.0, "window_minutes": 300, "resets_in_seconds": 600}
        path = self.rollout("a", [codex_line("2027-01-15T08:00:00.000Z", primary), "x" * 500], NOW)
        snap = self.m.scan_rollout(path, NOW, chunk=64)
        self.assertEqual(snap["windows"]["five_hour"]["resets_at"], snap["updated_at"] + 600)

    def test_hostile_lines_are_skipped(self):
        self.rollout("a", ['{"type":"event_msg","payload":{"type":"token_count","rate_limits":"x"}}',
                           '"rate_limits" {not json',
                           codex_line("2027-01-15T08:00:00.000Z", {"used_percent": "1", "resets_at": []}),
                           codex_line("2027-01-15T08:00:00.000Z", self.FIVE, plan="plus\x1b[31m|x")], NOW)
        snap = self.m.load_codex()
        self.assertEqual(snap["windows"]["five_hour"]["used"], 25.0)
        self.assertEqual(snap["plan"], "")

    def test_keeps_last_known_when_newest_session_has_no_limits(self):
        self.rollout("a", [codex_line("2027-01-15T08:00:00.000Z", self.FIVE)], NOW - 10)
        self.m.load_codex()
        self.rollout("b", ['{"type":"session_meta","payload":{}}'], NOW)
        self.assertEqual(self.m.load_codex()["windows"]["five_hour"]["used"], 25.0)

    def test_looks_past_many_sessions_without_limits(self):
        self.rollout("a", [codex_line("2027-01-15T08:00:00.000Z", self.FIVE)], NOW)
        for i in range(12):
            self.rollout("b%d" % i, ['{"type":"session_meta","payload":{}}'], NOW + 10 + i)
        self.assertEqual(self.m.load_codex()["windows"]["five_hour"]["used"], 25.0)

    def test_no_codex_at_all(self):
        self.assertIsNone(self.m.load_codex())


class Rendering(Base):
    def test_view_rounds_without_hiding_the_edges(self):
        def left(used, resets_at=NOW + 60):
            return self.m.view({"used": used, "resets_at": resets_at, "minutes": 300}, NOW)["left"]
        self.assertEqual(left(23.5), 76)
        self.assertEqual(left(99.7), 1)     # not 0 while something is left
        self.assertEqual(left(0.2), 99)     # not 100 once something is used
        self.assertEqual(left(100), 0)
        self.assertEqual(left(80, resets_at=NOW - 1), 100)  # the window ended after the reading
        self.assertIsNone(self.m.view({"used": 80, "resets_at": NOW - 1, "minutes": 300}, NOW)["resets_at"])
        self.assertIsNone(self.m.view({"used": "80"}, NOW))

    def test_table_shows_every_window_with_its_reset(self):
        shown = [self.provider("claude", 75, 70), self.provider("codex", 8, 100, NOW + 600, NOW - 5)]
        table = self.m.table(shown, NOW, color=False)
        self.assertIn("75% left", table)
        self.assertIn("  8%% left  resets %s (in 10m)" % self.m.clock(NOW + 600, NOW), table)
        self.assertIn("window reset since the last reading", table)
        self.assertNotIn("\033", table)
        self.assertIn("No limits recorded yet", self.m.table([], NOW, color=False))


class Panel(Base):
    def setUp(self):
        super().setUp()
        self.m.PAGE = os.path.join(self.tmp.name, "panel.html")
        self.m.HOOKS_CONF = os.path.join(self.tmp.name, "hooks.conf")
        with open(self.m.HOOKS_CONF, "w") as f:
            f.write("on status x hook  # aglimits\n")
        self.panels, self.calls = {"W1": None}, []
        self.m.agtermctl = self.agtermctl

    def agtermctl(self, *args, **_kw):
        """A stand-in for agterm: windows and the file each one's panel shows."""
        if args[:2] == ("window", "list"):
            return json.dumps({"result": {"windows": [{"id": w, "open": True} for w in self.panels]}})
        window = args[args.index("--window") + 1]
        if args[0] == "tree":
            path = self.panels[window]
            return json.dumps({"result": {"tree": {"sidebarPanel": {"file": path}} if path else {}}})
        self.calls.append((args[2], window))
        if args[2] == "open":
            self.panels[window] = args[args.index("--html") + 1]
        return "ok"

    def set_limits(self, five):
        self.m.providers = lambda now: [self.provider("claude", five, 70)]

    def sync(self):
        self.calls = []
        self.m.sync()
        return self.calls

    def test_page_shows_every_limit_and_marks_those_running_out(self):
        page = self.m.panel_html([self.provider("claude", 75, 70), self.provider("codex", 8, 100, NOW + 600, NOW - 5)], NOW)
        self.assertEqual(page.count('<div class="r'), 4)
        self.assertEqual(page.count('class="r low"'), 1)
        self.assertIn('style="--cells:1;--tone:color-mix(in oklab,var(--yellow) 16%,var(--red))"', page)
        self.assertIn(self.m.clock(NOW + 600, NOW), page)
        self.assertIn("Send one message", self.m.panel_html([], NOW))

    def test_shade_runs_from_red_through_yellow_to_green(self):
        self.assertIn("var(--yellow) 0%,var(--red)", self.m.shade(0))
        self.assertIn("var(--yellow) 98%,var(--red)", self.m.shade(49))
        self.assertIn("var(--green) 0%,var(--yellow)", self.m.shade(50))
        self.assertIn("var(--green) 100%,var(--yellow)", self.m.shade(100))

    def test_page_runs_nothing_and_loads_nothing(self):
        page = self.m.panel_html([self.provider("claude", 5, 70)], NOW)
        for risky in ("<script", "http", "url(", "@import", "src="):
            self.assertNotIn(risky, page)

    def test_opens_once_then_reloads_only_on_a_change(self):
        self.set_limits(75)
        self.assertEqual(self.sync(), [("open", "W1")])
        self.assertEqual(self.sync(), [])
        self.set_limits(60)
        self.assertEqual(self.sync(), [("reload", "W1")])

    def test_new_window_gets_the_panel_and_a_closed_one_stays_closed(self):
        self.set_limits(75)
        self.sync()
        self.panels = {"W1": None, "W2": None}  # the user closed the first
        self.set_limits(60)
        self.assertEqual(self.sync(), [("open", "W2")])

    def test_panel_of_another_page_is_left_alone(self):
        self.set_limits(75)
        self.panels = {"W1": "/x/other.html"}
        self.assertEqual(self.sync(), [])

    def test_does_nothing_once_uninstalled(self):
        os.unlink(self.m.HOOKS_CONF)
        self.set_limits(75)
        self.assertEqual(self.sync(), [])
        self.assertFalse(os.path.exists(self.m.PAGE))


class Install(Base):
    def read(self, path):
        with open(path, encoding="utf-8") as f:
            return f.read()

    def test_lines_are_added_once_and_removed_exactly(self):
        path = os.path.join(self.tmp.name, "hooks.conf")
        with open(path, "w") as f:
            f.write("# header\non status ./mine.sh\n")
        os.chmod(path, 0o644)
        self.assertTrue(self.m.edit_conf(path, ["on status /x/aglimits hook"]))
        self.assertFalse(self.m.edit_conf(path, ["on status /x/aglimits hook"]))
        self.assertEqual(self.read(path), "# header\non status ./mine.sh\non status /x/aglimits hook  # aglimits\n")
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o644)
        self.assertEqual(self.read(path + ".aglimits.bak"), "# header\non status ./mine.sh\n")
        self.assertTrue(self.m.edit_conf(path, []))
        self.assertEqual(self.read(path), "# header\non status ./mine.sh\n")
        self.assertFalse(self.m.edit_conf(path, []))

    def test_rewrite_keeps_our_lines_in_place_among_the_users(self):
        path = os.path.join(self.tmp.name, "keymap.conf")
        with open(path, "w") as f:
            f.write('command "A" ./a\ncommand "old" x  # aglimits\ncommand "Z" ./z\n')
        self.assertTrue(self.m.edit_conf(path, ['command "one" x', 'command "two" x']))
        self.assertEqual(self.read(path), 'command "A" ./a\ncommand "one" x  # aglimits\n'
                                          'command "two" x  # aglimits\ncommand "Z" ./z\n')

    def test_backup_is_the_file_before_our_first_line_or_none_for_a_file_we_created(self):
        mine, theirs = os.path.join(self.tmp.name, "new.conf"), os.path.join(self.tmp.name, "old.conf")
        with open(theirs, "w") as f:
            f.write("map cmd+k x\n")
        for path in (mine, theirs):
            self.m.edit_conf(path, ['command "one" x'])
            self.m.edit_conf(path, ['command "two" x'])
        self.assertFalse(os.path.exists(mine + ".aglimits.bak"))
        self.assertEqual(self.read(theirs + ".aglimits.bak"), "map cmd+k x\n")

    def test_backup_is_dropped_only_when_the_file_is_back_to_it(self):
        path = os.path.join(self.tmp.name, "hooks.conf")
        for extra, kept in (("", False), ("on status ./new.sh\n", True)):
            with open(path, "w") as f:
                f.write("# header\n")
            self.m.edit_conf(path, ["on status x"])
            with open(path, "a") as f:
                f.write(extra)
            self.m.edit_conf(path, [])
            with contextlib.redirect_stdout(io.StringIO()):
                self.m.drop_backup(path)
            self.assertEqual(os.path.exists(path + ".aglimits.bak"), kept)


if __name__ == "__main__":
    unittest.main()
