"""Tests for aglimits. Run: /usr/bin/python3 -I tests/test_aglimits.py"""
import importlib.machinery
import importlib.util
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
        name, row = {n[0]: n[1:] for n in self.m.NAMES}[key]
        windows = [{"used": 100 - five, "resets_at": five_reset, "minutes": 300},
                   {"used": 100 - week, "resets_at": week_reset, "minutes": 10080}]
        return {"key": key, "name": name, "row": row, "updated_at": NOW, "plan": "",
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

    def test_table_and_hud_show_every_window_with_its_reset(self):
        shown = [self.provider("claude", 75, 70), self.provider("codex", 8, 100, NOW + 600, NOW - 5)]
        table = self.m.table(shown, NOW, color=False)
        self.assertIn("75% left", table)
        self.assertIn("  8%% left  resets %s (in 10m)" % self.m.clock(NOW + 600, NOW), table)
        self.assertIn("window reset since the last reading", table)
        self.assertNotIn("\033", table)
        hud = self.m.hud_markdown(shown, NOW)
        self.assertIn("| Claude | 5h **75%** |", hud)
        self.assertIn("| 7d **100%** | reset |", hud)
        self.assertIn("No limits recorded yet", self.m.table([], NOW, color=False))


class Toolbar(Base):
    def test_title_with_the_chord_then_one_aligned_row_per_agent(self):
        self.m.INSTALLED = "/x/aglimits"
        lines = self.m.toolbar_commands([self.provider("claude", 75, 70), self.provider("codex", 94, 38)], NOW)
        self.assertEqual(lines, [
            'command "Limits left" cmd+shift+u /x/aglimits hud',
            'command "Claude    5h 75%    week 70%" /x/aglimits hud',
            'command "Codex     5h 94%    week 38%" /x/aglimits hud',
        ])

    def test_reset_is_shown_only_for_a_limit_running_out(self):
        self.m.INSTALLED = "/x/aglimits"
        line = self.m.toolbar_commands([self.provider("codex", 8, 100, NOW + 3600, NOW - 5)], NOW)[1]
        self.assertEqual(line, 'command "Codex     5h 8%% ↻ %s    week 100%%" /x/aglimits hud'
                         % self.m.clock(NOW + 3600, NOW, short=True))

    def test_rows_are_short_enough_for_the_popover_and_stay_inside_their_quotes(self):
        shown = [self.provider("claude", 100, 100), self.provider("codex", 1, 2)]
        for line in self.m.toolbar_commands(shown, NOW):
            name = line.split('"')[1]
            self.assertEqual(line.count('"'), 2)
            self.assertLessEqual(len(name), 40, name)  # 40 fit without a chord; 30 beside one
        self.assertLessEqual(len(self.m.toolbar_commands(shown, NOW)[0].split('"')[1]), 30)

    def test_plain_command_when_there_is_nothing_to_show(self):
        self.m.INSTALLED = "/x/aglimits"
        self.assertEqual(self.m.toolbar_commands([], NOW), ['command "Agent limits" cmd+shift+u /x/aglimits hud'])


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
        self.assertTrue(self.m.edit_conf(path, ['command "one" x', 'command "two" x'], only_wired=True))
        self.assertEqual(self.read(path), 'command "A" ./a\ncommand "one" x  # aglimits\n'
                                          'command "two" x  # aglimits\ncommand "Z" ./z\n')
        self.assertTrue(self.m.edit_conf(path, ['command "one" x'], dry=True))
        self.assertIn('"two"', self.read(path))

    def test_backup_is_the_file_before_our_first_line_or_none_for_a_file_we_created(self):
        mine, theirs = os.path.join(self.tmp.name, "new.conf"), os.path.join(self.tmp.name, "old.conf")
        with open(theirs, "w") as f:
            f.write("map cmd+k x\n")
        for path in (mine, theirs):
            self.m.edit_conf(path, ['command "one" x'])
            self.m.edit_conf(path, ['command "two" x'], only_wired=True)
        self.assertFalse(os.path.exists(mine + ".aglimits.bak"))
        self.assertEqual(self.read(theirs + ".aglimits.bak"), "map cmd+k x\n")

    def test_unwired_file_is_left_alone(self):
        path = os.path.join(self.tmp.name, "keymap.conf")
        with open(path, "w") as f:
            f.write('command "A" ./a\n')
        self.assertFalse(self.m.edit_conf(path, ['command "one" x'], only_wired=True))
        self.assertFalse(self.m.edit_conf(os.path.join(self.tmp.name, "absent.conf"), ["x"], only_wired=True))
        self.assertEqual(self.read(path), 'command "A" ./a\n')
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, "absent.conf")))


if __name__ == "__main__":
    unittest.main()
