"""End-to-end tests of the relay scripts, run the way the skill runs them.

  python3 -m unittest discover -s tests
"""
import datetime
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"


class Case(unittest.TestCase):
    pace = "solo"

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="relay-test-"))
        self.addCleanup(shutil.rmtree, str(self.root), True)
        self.env = {k: v for k, v in os.environ.items() if k != "RELAY_PLAN"}
        self.env.update(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.com",
                        GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.com",
                        GIT_CONFIG_GLOBAL=os.devnull)
        self.run_ok("state", "init", "demo", "--pace", self.pace)
        self.plan = self.root / "plan" / "demo"

    def run_script(self, name, *args, cwd=None):
        return subprocess.run([sys.executable, str(SCRIPTS / (name + ".py")), *args],
                              cwd=str(cwd or self.root), capture_output=True, text=True, env=self.env)

    def run_ok(self, name, *args, **kwargs):
        result = self.run_script(name, *args, **kwargs)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout

    def run_fail(self, name, *args, code=1, **kwargs):
        result = self.run_script(name, *args, **kwargs)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return result.stdout + result.stderr

    def state(self):
        return json.loads((self.plan / "state.json").read_text())

    def add(self, title, *args):
        self.run_ok("slices", "add", title, *args)

    def handoff(self, item_id, text):
        folder = self.plan / "handoffs" / item_id
        folder.mkdir(parents=True, exist_ok=True)
        (folder / (item_id + "-handoff.md")).write_text(text, encoding="utf-8")

    def order(self):
        return [item["id"] for item in self.state()["queue"]]

    def item(self, item_id):
        return next(item for item in self.state()["queue"] if item["id"] == item_id)

    def patch(self, **changes):
        """Rewrite fields of slices directly, to set times that commands cannot set."""
        state = self.state()
        for item in state["queue"]:
            item.update(changes.get(item["id"].replace(".", "_"), {}))
        (self.plan / "state.json").write_text(json.dumps(state), encoding="utf-8")

    def done(self, item_id, *extra):
        self.run_ok("slices", "start", item_id, "--force")
        minutes = () if "--minutes" in extra else ("--minutes", "5")
        self.run_ok("slices", "finish", item_id, "--evidence", "seen working", *minutes, *extra)

    def git(self, folder, *args):
        return subprocess.run(["git", "-C", str(folder), *args], check=True, capture_output=True,
                              env=self.env).stdout.decode().strip()

    def repository(self):
        self.git(self.root, "init", "-q")
        (self.root / "app.txt").write_text("one\n")
        self.git(self.root, "add", "app.txt")
        self.git(self.root, "commit", "-qm", "base")


def ago(hours):
    moment = datetime.datetime.now().astimezone() - datetime.timedelta(hours=hours)
    return moment.isoformat(timespec="seconds")


class StateTests(Case):
    def test_init_creates_files_and_refuses_twice(self):
        for name in ("state.json", "PLAN.md", "LOG.md", ".gitignore", "handoffs"):
            self.assertTrue((self.plan / name).exists(), name)
        self.run_fail("state", "init", "demo")
        self.run_fail("state", "init", "../escape")

    def test_plan_is_found_from_a_subfolder(self):
        sub = self.root / "src" / "deep"
        sub.mkdir(parents=True)
        self.assertIn("demo", self.run_ok("state", "status", cwd=sub))

    def test_several_plans_need_an_explicit_one(self):
        self.run_ok("state", "init", "other")
        self.assertIn("--plan", self.run_fail("state", "status"))
        self.run_ok("state", "status", "--plan", "plan/other")

    def test_lock_blocks_another_session_until_released(self):
        self.run_ok("state", "lock", "--owner", "a")
        self.run_ok("state", "lock", "--owner", "a")
        self.assertIn("Locked by 'a'", self.run_fail("state", "lock", "--owner", "b"))
        self.run_fail("state", "unlock", "--owner", "b")
        self.run_ok("state", "unlock", "--owner", "a")
        self.run_ok("state", "lock", "--owner", "b")

    def test_abandoned_lock_can_be_taken(self):
        self.run_ok("state", "lock", "--owner", "a")
        old = time.time() - 3 * 3600
        os.utime(str(self.plan / ".active"), (old, old))
        self.run_ok("state", "lock", "--owner", "b")

    def test_close_picks_the_resume_mode(self):
        self.run_ok("state", "lock", "--owner", "s1")
        out = self.run_ok("state", "close", "--session", "s1", "--next", "wire the filter", "--context", "90000")
        self.assertIn("Continue in this chat", out)
        self.assertFalse((self.plan / ".active").exists())
        self.assertIn("s1", self.run_fail("state", "resume", code=10))
        for extra in (["--context", "200000"], ["--context", "9000", "--usage-limit"], []):
            out = self.run_ok("state", "close", "--session", "s1", "--next", "n", *extra)
            self.assertIn("new chat", out)
        self.assertIn("Next step: n", self.run_ok("state", "resume"))

    def test_config_validates(self):
        self.run_ok("state", "config", "max_workers", "2")
        self.assertEqual(self.state()["config"]["max_workers"], 2)
        self.run_fail("state", "config", "max_workers", "0")
        self.run_fail("state", "config", "pace", "turbo")
        self.run_fail("state", "config", "nope", "1")


class SliceTests(Case):
    pace = "parallel"

    def test_bugs_go_ahead_of_features_in_arrival_order(self):
        self.add("feature one")
        self.add("first bug", "--kind", "bug")
        self.add("second bug", "--kind", "bug")
        self.assertEqual([i["id"] for i in self.state()["queue"]], ["B1", "B2", "F1"])

    def test_next_never_shares_files(self):
        self.add("a", "--writes", "src/")
        self.add("b", "--writes", "src/cart.js")
        self.add("c", "--writes", "css/**")
        self.add("d", "--writes", "docs", "--needs", "F1")
        out = self.run_ok("slices", "next")
        self.assertIn("start F1", out)
        self.assertIn("start F3", out)
        self.assertNotIn("start F2", out)
        self.assertIn("F2 waits: shares files with F1", out)
        self.assertIn("F4 waits: needs F1", out)

    def test_unknown_files_run_alone(self):
        self.add("a")
        self.add("b", "--writes", "css")
        out = self.run_ok("slices", "next")
        self.assertIn("start F1", out)
        self.assertNotIn("start F2", out)

    def test_review_keeps_files_reserved_and_done_frees_them(self):
        self.add("a", "--writes", "src")
        self.add("b", "--writes", "src")
        self.run_ok("slices", "start", "F1")
        self.run_ok("slices", "deliver", "F1")
        self.assertIn("shares files", self.run_fail("slices", "start", "F2"))
        self.run_fail("slices", "finish", "F1", "--evidence", "  ")
        self.run_ok("slices", "finish", "F1", "--evidence", "tests 12/12", "--minutes", "30")
        self.run_ok("slices", "start", "F2")

    def test_worker_limit(self):
        for name in "abcde":
            self.add(name, "--writes", name)
        for number in range(1, 5):
            self.run_ok("slices", "start", "F%d" % number)
        self.assertIn("no free worker", self.run_fail("slices", "start", "F5"))

    def test_finish_requires_a_started_slice(self):
        self.add("a")
        self.run_fail("slices", "finish", "F1", "--evidence", "x")

    def test_move_and_set(self):
        for name in "abc":
            self.add(name)
        self.run_ok("slices", "move", "F3", "--top")
        self.run_ok("slices", "move", "F1", "--bottom")
        self.run_ok("slices", "move", "F1", "--before", "F2")
        self.assertEqual([i["id"] for i in self.state()["queue"]], ["F3", "F1", "F2"])
        self.run_fail("slices", "move", "F1", "--before", "F9")
        self.run_fail("slices", "set", "F1", "blocked")
        self.run_ok("slices", "set", "F1", "blocked", "--reason", "needs a key")
        self.assertEqual(len(self.state()["queue"]), 3)

    def test_estimate_needs_three_samples(self):
        self.assertIn("not enough", self.run_ok("slices", "estimate"))
        for number, minutes in enumerate((20, 30, 60), 1):
            self.add(str(number))
            self.run_ok("slices", "start", "F%d" % number)
            self.run_ok("slices", "finish", "F%d" % number, "--evidence", "ok", "--minutes", str(minutes))
        self.assertIn("30-60 min", self.run_ok("slices", "estimate"))

    def test_parallel_adds_do_not_lose_slices(self):
        processes = [subprocess.Popen([sys.executable, str(SCRIPTS / "slices.py"), "add", "t%d" % n],
                                      cwd=str(self.root), stdout=subprocess.DEVNULL, env=self.env)
                     for n in range(8)]
        self.assertEqual([p.wait() for p in processes], [0] * 8)
        self.assertEqual(len({i["id"] for i in self.state()["queue"]}), 8)

    def test_archive_keeps_ids_needs_and_open_questions(self):
        self.add("a")
        self.add("b")
        for item in ("F1", "F2"):
            self.run_ok("slices", "start", item)
            self.run_ok("slices", "finish", item, "--evidence", "ok", "--minutes", "5")
        self.run_ok("slices", "ask", "F2", "keep it?")
        self.assertIn("would move: slices 1", self.run_ok("archive", "--dry-run"))
        self.assertEqual(len(self.state()["queue"]), 2)
        self.run_ok("archive")
        self.assertEqual([i["id"] for i in self.state()["queue"]], ["F2"])
        self.add("c", "--needs", "F1")
        self.assertEqual(self.state()["queue"][-1]["id"], "F3")
        self.assertIn("start F3", self.run_ok("slices", "next"))


class QuestionTests(Case):
    def test_collect_answer_mark(self):
        self.handoff("F1", "## Questions for the user\n- Dark mode?\n\n## Provisional decisions\n- Used grid\n")
        self.handoff("F2", "## Questions for the user\nnone\n")
        self.add("a")
        self.run_ok("slices", "ask", "F1", "Which font?")
        self.run_ok("questions", "--ask", "Which domain?")
        out = self.run_ok("questions")
        for text in ("Dark mode?", "Used grid", "Which font?", "Which domain?", "Questions from handoffs: 1"):
            self.assertIn(text, out)
        time.sleep(0.05)
        self.handoff("F3", "## Questions for the user\n- Arrived while answering?\n")
        self.run_ok("questions", "--decide", "dark mode: no", "--clear", "F1", "--clear-general")
        self.run_ok("questions", "--mark")
        out = self.run_ok("questions")
        self.assertIn("Arrived while answering?", out)
        self.assertNotIn("Dark mode?", out)
        self.assertNotIn("Which font?", out)
        self.assertNotIn("Which domain?", out)
        self.assertIn("dark mode: no", (self.plan / "PLAN.md").read_text())

    def test_a_copied_question_is_listed_once(self):
        self.add("a")
        self.handoff("F1", "## Questions for the user\n- Loop the gallery?\n- Autoplay?\n")
        self.run_ok("slices", "ask", "F1", "Loop the gallery?")
        out = self.run_ok("questions")
        self.assertEqual(out.count("Loop the gallery?"), 1)
        self.assertEqual(out.count("Autoplay?"), 1)

    def test_mark_needs_a_collection_and_bad_id_saves_nothing(self):
        self.run_fail("questions", "--mark")
        self.run_fail("questions", "--decide", "x", "--clear", "F9")
        self.assertEqual(self.state()["decisions"], [])


class BoardTests(Case):
    def test_alarms_and_hand_written_file_is_protected(self):
        self.add("a | b")
        self.run_ok("slices", "start", "F1")
        self.run_ok("slices", "deliver", "F1")
        out = self.run_ok("board")
        self.assertIn("no handoff: F1", out)
        self.assertIn("a / b", (self.plan / "STATE.md").read_text())
        self.handoff("F1", "done")
        self.assertIn("0 alarms", self.run_ok("board"))
        (self.plan / "STATE.md").write_text("my notes")
        self.run_fail("board")
        self.assertEqual((self.plan / "STATE.md").read_text(), "my notes")


class VerifyTests(Case):
    def setUp(self):
        super().setUp()
        self.git(self.root, "init", "-q")
        (self.root / "app.txt").write_text("one\n")
        (self.root / ".gitignore").write_text("plan/\n")
        self.git(self.root, "add", "app.txt", ".gitignore")
        self.git(self.root, "commit", "-qm", "base")
        self.base = self.git(self.root, "rev-parse", "HEAD")
        holder = Path(tempfile.mkdtemp(prefix="relay-worker-"))
        self.addCleanup(shutil.rmtree, str(holder), True)
        self.worker = holder / "clone"
        self.git(self.root, "clone", "-q", str(self.root), str(self.worker))
        (self.worker / "app.txt").write_text("two\n")
        (self.worker / "new.bin").write_bytes(b"\x00\x01\x02")
        self.git(self.worker, "add", "-A")
        self.patch_file = holder / "F1.patch"
        self.patch_file.write_bytes(subprocess.run(
            ["git", "-C", str(self.worker), "diff", "--cached", "--binary", self.base],
            check=True, capture_output=True, env=self.env).stdout)

    def verify(self, *extra):
        return self.run_script("verify_patch", "--patch", str(self.patch_file), "--base", self.base,
                               "--worker", str(self.worker), *extra)

    def test_passes_and_leaves_the_tree_alone(self):
        result = self.verify("--check", "grep -q two app.txt && test -f new.bin")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual((self.root / "app.txt").read_text(), "one\n")

    def test_forgotten_file_is_caught(self):
        (self.worker / "forgotten.txt").write_text("x")
        result = self.verify("--no-check")
        self.assertEqual(result.returncode, 1)
        self.assertIn("forgotten.txt", result.stderr)

    def test_failing_check_and_missing_check(self):
        self.assertIn("FAIL check", self.verify("--check", "false").stderr)
        self.assertEqual(self.verify().returncode, 2)

    def test_check_comes_from_the_plan(self):
        self.run_ok("state", "config", "check", "grep -q two app.txt")
        self.assertEqual(self.verify().returncode, 0)

    def test_patch_that_no_longer_applies(self):
        (self.root / "app.txt").write_text("three\n")
        self.git(self.root, "commit", "-qam", "moved on")
        result = self.verify("--check", "true")
        self.assertIn("FAIL apply", result.stderr)


class MutateAndSlotTests(Case):
    def setUp(self):
        super().setUp()
        (self.root / "calc.py").write_text("def free(total):\n    return total >= 100\n")
        (self.root / "check.py").write_text("from calc import free\nassert free(150)\nassert not free(50)\n")
        self.test = "%s check.py" % sys.executable

    def mutate(self, find, replace):
        return self.run_script("mutate", "--test", self.test, "--file", "calc.py",
                               "--find", find, "--replace", replace)

    def test_caught_survived_invalid_and_restore(self):
        original = (self.root / "calc.py").read_bytes()
        self.assertEqual(self.mutate(">= 100", "< 100").returncode, 0)
        survivor = self.mutate(">= 100", "> 100")
        self.assertEqual(survivor.returncode, 1)
        self.assertIn("SURVIVED", survivor.stdout)
        self.assertIn("INVALID", self.mutate("not there", "x").stdout)
        self.assertEqual((self.root / "calc.py").read_bytes(), original)

    def test_broken_baseline_stops(self):
        (self.root / "check.py").write_text("assert False\n")
        self.assertIn("before any mutation", self.mutate(">= 100", "< 100").stderr)

    def test_slot_passes_the_exit_code_and_limits(self):
        slots = ["--dir", str(self.root / "slots"), "--slots", "1", "--poll", "0.05"]
        self.run_fail("slot", *slots, "--", sys.executable, "-c", "raise SystemExit(7)", code=7)
        log = self.root / "order.txt"
        job = ("import time;f=open(r'%s','a');f.write('in ');f.flush();time.sleep(0.4);f.write('out ')" % log)
        command = [sys.executable, str(SCRIPTS / "slot.py"), *slots, "--", sys.executable, "-c", job]
        processes = [subprocess.Popen(command, stderr=subprocess.DEVNULL, env=self.env) for _ in range(2)]
        self.assertEqual([p.wait() for p in processes], [0, 0])
        self.assertEqual(log.read_text().split(), ["in", "out", "in", "out"])


class TriageTests(Case):
    pace = "parallel"

    def test_a_new_slice_lands_in_its_band(self):
        self.add("a feature")
        self.add("a chore", "--kind", "chore")
        self.add("a bug", "--kind", "bug")
        self.add("a page of docs", "--kind", "docs")
        self.add("for after the launch", "--tags", "later")
        self.add("the user buys the domain", "--kind", "user")
        self.add("the editor loses text", "--kind", "bug", "--tags", "loss")
        self.add("reported: the button is grey", "--kind", "bug", "--id", "R1.1")
        self.assertEqual(self.order(), ["U1", "B2", "R1.1", "B1", "F1", "C1", "D1", "F2"])
        self.assertEqual([self.item(i)["band"] for i in ("U1", "B2", "F1", "D1", "F2")],
                         ["now", "bugs", "planned", "internal", "later"])
        out = self.run_ok("slices", "next")
        self.assertIn("start B2", out)
        self.assertNotIn("start F2", out)
        self.assertNotIn("start U1", out)
        self.assertIn("steps for the user: U1", out)
        self.assertIn("below the line: 1", out)
        explained = self.run_ok("triage", "--explain")
        self.assertIn("bug that loses the user's work", explained)
        self.assertIn("---- the line", explained)
        self.assertIn("---- the line ----", self.run_ok("slices", "list"))

    def test_what_blocks_the_user_or_the_helpers_goes_first(self):
        self.add("a feature", "--writes", "a")
        self.add("helpers lose test runs", "--kind", "chore", "--tags", "flow")
        self.add("the installed app shows old files", "--kind", "bug", "--tags", "env")
        self.add("a plain bug", "--kind", "bug")
        self.run_ok("slices", "start", "F1")
        self.add("second part of the feature", "--needs", "F1", "--writes", "b")
        self.assertEqual(self.order(), ["B1", "C1", "F2", "B2", "F1"])
        self.assertEqual([self.item(i)["why"] for i in ("B1", "C1", "F2")],
                         ["breaks the user's own path", "helpers lose runs", "continues a chain in progress"])

    def test_milestones_order_features_and_mark_the_unsure(self):
        self.run_ok("state", "config", "milestones", '["Sign up", "Checkout"]')
        self.add("pay by card", "--milestone", "Checkout")
        self.add("create an account", "--milestone", "Sign up")
        self.assertEqual(self.order(), ["F2", "F1"])
        self.assertIn("Not a milestone", self.run_fail("slices", "add", "x", "--milestone", "Chekout"))
        self.assertIn("AMBIGUOUS", self.run_ok("slices", "add", "dark mode"))
        self.assertEqual(self.item("F3")["band"], "later")
        self.assertIn("ambiguous: F3", self.run_ok("state", "status"))
        self.assertIn("ambiguous: F3", self.run_ok("board"))
        self.run_fail("triage", "--decide", "F3", "--band", "planned")
        self.run_ok("triage", "--decide", "F3", "--band", "planned", "--reason", "the checkout page needs it")
        self.assertEqual(self.order(), ["F2", "F1", "F3"])
        self.assertNotIn("ambiguous", self.item("F3"))
        self.assertNotIn("ambiguous", self.run_ok("state", "status"))
        self.add("asked in a questions round", "--from", "questions")
        self.assertEqual(self.item("F4")["why"], "decided by the user")

    def test_the_users_move_is_never_undone(self):
        for name in "abc":
            self.add(name)
        self.run_ok("slices", "move", "F3", "--top")
        self.add("a bug", "--kind", "bug")
        self.assertEqual(self.order(), ["F3", "B1", "F1", "F2"])
        self.run_ok("triage", "--full")
        self.assertEqual(self.order(), ["F3", "B1", "F1", "F2"])
        self.assertIn("moved by the user", self.run_fail("triage", "--decide", "F3", "--band", "later",
                                                         "--reason", "x"))
        self.assertIn("c · moved by the user\n", self.run_ok("triage", "--explain"))

    def test_leftovers_follow_their_slice_and_needed_slices_rise(self):
        self.add("gallery")
        self.add("gallery: what is left", "--kind", "chore", "--from", "F1")
        self.add("upgrade the build tool", "--kind", "chore")
        self.add("crash on save", "--kind", "bug", "--needs", "C2")
        self.assertEqual(self.order(), ["C2", "B1", "F1", "C1"])
        self.assertEqual(self.item("C1")["why"], "follows F1")
        self.assertEqual(self.item("C2")["why"], "needed by B1")

    def test_parking_and_the_line(self):
        self.add("one")
        self.add("two")
        self.run_fail("slices", "set", "F1", "parked")
        self.assertIn("later", self.run_ok("slices", "set", "F1", "parked", "--reason", "after the launch"))
        self.assertEqual(self.order(), ["F2", "F1"])
        self.assertIn("planned", self.run_ok("slices", "set", "F1", "todo"))
        self.add("some day", "--tags", "later")
        self.assertIn("below the line", self.run_fail("slices", "start", "F3"))
        self.run_ok("slices", "start", "F3", "--force")
        self.assertIn("Unknown tag", self.run_fail("slices", "add", "x", "--tags", "urgent"))

    def test_a_plan_from_relay_2_gets_bands(self):
        self.add("a feature")
        self.add("a bug", "--kind", "bug")
        state = self.state()
        state["queue"].reverse()
        for item in state["queue"]:
            for key in ("band", "rank", "why", "created"):
                item.pop(key, None)
        (self.plan / "state.json").write_text(json.dumps(state))
        self.assertIn("not placed in a band: F1, B1", self.run_ok("board"))
        self.assertIn("would place 2", self.run_ok("triage", "--dry-run"))
        self.assertNotIn("band", self.item("F1"))
        self.assertIn("B1 -> bugs", self.run_ok("triage"))
        self.assertEqual(self.order(), ["B1", "F1"])

    def test_plain_words_have_limits_and_are_inherited(self):
        self.assertIn("limit is 60", self.run_fail("slices", "add", "x", "--name", "n" * 61))
        self.assertIn("limit is 400", self.run_fail("slices", "add", "x", "--description", "d" * 401))
        self.run_ok("state", "config", "milestones", '["Checkout"]')
        self.add("pay button stays grey", "--kind", "bug", "--id", "R2.1", "--name", "The pay button",
                 "--description", "After you fill in the card, the Pay button turns blue.", "--milestone", "Checkout")
        self.add("fix the disabled state", "--kind", "bug", "--from", "R2.1")
        self.assertEqual(self.item("B1")["name"], "The pay button")
        self.assertEqual(self.item("B1")["milestone"], "Checkout")
        self.assertEqual(self.order(), ["R2.1", "B1"])
        self.run_ok("slices", "update", "B1", "--name", "The pay button, greyed out")
        self.run_ok("board")
        self.assertIn("The pay button, greyed out: After you fill", (self.plan / "STATE.md").read_text())


class CycleTests(Case):
    pace = "parallel"

    def test_eta_is_one_line_with_the_time(self):
        self.assertRegex(self.run_ok("slices", "eta"), r"^\d\d:\d\d - nothing in progress")
        self.add("a", "--writes", "a")
        self.add("b", "--writes", "b")
        self.run_ok("slices", "start", "F1")
        self.run_ok("slices", "start", "F2")
        self.run_ok("slices", "deliver", "F2")
        out = self.run_ok("slices", "eta")
        self.assertRegex(out, r"^\d\d:\d\d - ~\d+ min left: F1 \(helper\), F2 \(check\) \(a guess")
        state = self.state()
        state["durations"] = [{"id": "X%d" % n, "model": None, "minutes": 30, "check": 10} for n in range(3)]
        (self.plan / "state.json").write_text(json.dumps(state))
        out = self.run_ok("slices", "eta")
        self.assertIn("~40 min left", out)       # 30 for the worker, plus one check of 10
        self.assertNotIn("guess", out)

    def test_finish_records_when_where_and_the_proof(self):
        self.repository()
        self.run_ok("state", "config", "proof_shots", "true")
        self.add("a", "--name", "A", "--description", "You see A.")
        self.run_ok("slices", "start", "F1")
        self.run_ok("slices", "deliver", "F1")
        self.handoff("F1", "done")
        self.assertIn("No proof picture", self.run_ok("slices", "finish", "F1", "--evidence", "seen",
                                                      "--minutes", "12"))
        item = self.item("F1")
        self.assertEqual(item["base"], self.git(self.root, "rev-parse", "--short", "HEAD"))
        self.assertTrue(item["finished"] and item["delivered"] and item["created"])
        self.assertIsNotNone(self.state()["durations"][0]["check"])
        self.assertIn("no proof picture: F1", self.run_ok("board"))
        self.run_ok("slices", "update", "F1", "--shot", "handoffs/F1/after.png")
        self.assertNotIn("no proof picture", self.run_ok("board"))

    def test_dropped_slices_leave_the_queue(self):
        self.add("a")
        self.add("b")
        self.run_fail("slices", "set", "F1", "dropped")
        self.run_ok("slices", "set", "F1", "dropped", "--reason", "the user changed their mind")
        self.assertIn("already dropped", self.run_fail("slices", "start", "F1"))
        self.assertNotIn("F1", self.run_ok("slices", "list"))
        self.assertIn("slices 1", self.run_ok("archive"))
        self.assertEqual(self.order(), ["F2"])

    def test_acceptance_is_recorded_with_the_commit_and_a_tag(self):
        self.repository()
        self.run_ok("state", "config", "milestones", '["Sign up", "Checkout"]')
        self.run_ok("state", "config", "env_check", "echo installed build 42")
        self.run_ok("state", "config", "finish_line", "both flows work on the live site")
        head = self.git(self.root, "rev-parse", "--short", "HEAD")
        self.assertEqual(self.run_ok("state", "env").strip(), "commit %s; installed build 42" % head)
        self.assertIn("Not a milestone", self.run_fail("state", "accept", "Chekout"))
        out = self.run_ok("state", "accept", "Checkout", "--what", "bought a book", "--tag")
        self.assertIn("tagged accepted/checkout", out)
        self.assertIn("milestones accepted 1 of 2", out)
        self.assertEqual(self.git(self.root, "rev-parse", "--short", "accepted/checkout"), head)
        self.assertIn("already exists", self.run_ok("state", "accept", "Checkout", "--tag"))
        entry = self.state()["acceptances"][0]
        self.assertEqual((entry["milestone"], entry["head"], entry["what"]), ("Checkout", head, "bought a book"))
        self.add("crash", "--kind", "bug")
        self.add("typo on a page nobody opens", "--kind", "bug", "--tags", "later")
        status = self.run_ok("state", "status")
        self.assertIn("finish line: both flows work on the live site; milestones accepted 1 of 2; open bugs 1", status)
        self.run_ok("board")
        board = (self.plan / "STATE.md").read_text()
        self.assertIn("- [x] Checkout (accepted", board)
        self.assertIn("- [ ] Sign up", board)
        self.assertIn("open bugs above the line: B1", board)

    def test_power_and_new_files(self):
        self.env["RELAY_POWER"] = "battery"
        self.assertIn("battery: start only preparation", self.run_ok("state", "power"))
        self.env["RELAY_POWER"] = "ac"
        self.assertEqual(self.run_ok("state", "power").strip(), "ac")
        self.assertIn("Work only in your clone", (self.plan / "RULES.md").read_text())
        self.assertTrue((self.plan / "handoffs" / "reports").is_dir())
        self.assertIn(".backup-last.json", (self.plan / ".gitignore").read_text())
        self.assertEqual(self.state()["config"]["context_close"], 250000)
        self.assertEqual(self.state()["version"], 3)
        self.run_ok("state", "init", "other", "--goal", "A page that lists recipes.")
        self.assertIn("**Goal:** A page that lists recipes.", (self.root / "plan" / "other" / "PLAN.md").read_text())


class BoardHealthTests(Case):
    pace = "parallel"

    def test_crowded_files_descriptions_and_duplicates(self):
        for name in ("one", "two", "three"):
            self.add(name, "--writes", "src/app.js,css/")
        self.add("three", "--writes", "docs/")
        out = self.run_ok("board")
        self.assertIn("crowded file: 3 ready slices wait for src/app.js (F1, F2, F3)", out)
        self.assertIn("describe: F1, F2, F3, F4", out)
        self.assertIn("same title: F3, F4", out)
        self.run_fail("board", "--strict")
        for item in ("F1", "F2", "F3", "F4"):
            self.run_ok("slices", "update", item, "--name", "N", "--description", "D")
        self.assertNotIn("describe:", self.run_ok("board"))

    def test_below_the_line_has_its_own_table(self):
        self.add("soon")
        self.add("some day", "--tags", "later", "--name", "Themes", "--description", "You can pick a colour theme.")
        self.run_ok("board")
        board = (self.plan / "STATE.md").read_text()
        above, below = board.split("## Below the line")
        self.assertIn("| F1 |", above)
        self.assertNotIn("| F2 |", above)
        self.assertIn("Themes: You can pick a colour theme.", below)
        self.assertIn("can wait until the finish line", below)
        self.assertRegex(board, r"\*\*in and out:\*\* .*\d\d/\d\d 2 in 0 out")

    def test_history_and_single_copy(self):
        self.repository()
        out = self.run_ok("board")
        self.assertIn("single copy", out)
        self.assertNotIn("no history", out)
        (self.root / ".gitignore").write_text("plan/\n")
        self.assertIn("no history: git ignores plan/demo", self.run_ok("board"))
        self.run_ok("state", "config", "backup_remote", "off")
        self.assertNotIn("single copy", self.run_ok("board"))


class UsageTests(Case):
    """Synthetic transcripts in the layout Claude Code uses under ~/.claude/projects/."""
    pace = "parallel"

    def setUp(self):
        super().setUp()
        self.root = self.root.resolve()
        self.plan = self.root / "plan" / "demo"
        home = Path(tempfile.mkdtemp(prefix="relay-claude-")).resolve()
        self.addCleanup(shutil.rmtree, str(home), True)
        self.projects = home / "projects"
        self.clones = self.root.parent / (self.root.name + "-agents")
        self.addCleanup(shutil.rmtree, str(self.clones), True)

    @staticmethod
    def encode(path):
        return re.sub(r"[^A-Za-z0-9]", "-", str(path))

    def transcript(self, path, cwd, turns, title=None, instructions=None, meta=None):
        """turns: [(minute, input, read, written, lifetime)]"""
        path.parent.mkdir(parents=True, exist_ok=True)
        rows = []
        if title:
            rows.append({"type": "custom-title", "customTitle": title})
        start = "2026-12-01T10:%02d:30.000Z" % turns[0][0]
        if instructions is not None:
            rows.append({"type": "attachment", "cwd": str(cwd), "timestamp": start,
                         "attachment": {"type": "instructions", "files": [{"path": p} for p in instructions]}})
        rows.append({"type": "user", "cwd": str(cwd), "timestamp": start})
        for number, (minute, fresh, read, written, lifetime) in enumerate(turns):
            rows.append({"type": "assistant", "cwd": str(cwd), "timestamp": "2026-12-01T10:%02d:30.000Z" % minute,
                         "message": {"id": "msg-%s-%d" % (path.stem, number), "model": "claude-test-1", "usage": {
                             "input_tokens": fresh, "cache_read_input_tokens": read,
                             "cache_creation_input_tokens": written, "output_tokens": 100,
                             "cache_creation": {"ephemeral_%s_input_tokens" % lifetime: written}}}})
        path.write_text("\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8")
        if meta:
            Path(str(path)[:-len(".jsonl")] + ".meta.json").write_text(json.dumps(meta), encoding="utf-8")

    def build(self):
        chat = self.projects / self.encode(self.root) / "aaaa1111.jsonl"
        self.transcript(chat, self.root, [(0, 10, 0, 40000, "1h"), (50, 10, 60000, 5000, "1h")],
                        title="relay 12/01 10:00 F1 F2")
        # A subagent: the third turn comes after a 12 minute pause and rewrites most of its context.
        self.transcript(chat.with_suffix("") / "subagents" / "agent-a1.jsonl", self.root,
                        [(1, 10, 0, 50000, "5m"), (2, 10, 50000, 10000, "5m"), (14, 10, 0, 90000, "5m")],
                        meta={"description": "F1 build the grid"},
                        instructions=[str(self.root / "CLAUDE.md"), str(self.projects.parent / "CLAUDE.md")])
        # A second subagent that loaded the memory of an unrelated project at startup.
        self.transcript(chat.with_suffix("") / "subagents" / "agent-a2.jsonl", self.root, [(3, 10, 0, 30000, "5m")],
                        meta={"description": "T7 write the tests"},
                        instructions=[str(self.projects / "-some-other-project" / "memory" / "MEMORY.md")])
        # A session in a clone, started while the chat worked; it also loaded a foreign instruction file.
        clone = self.clones / "F2-1201-1005"
        self.transcript(self.projects / self.encode(clone) / "bbbb2222.jsonl", clone,
                        [(5, 10, 0, 70000, "1h"), (30, 10, 200000, 70000, "1h")], title="relay 12/01 10:05 gallery",
                        instructions=[str(clone / "CLAUDE.md"), "/somewhere/else/CLAUDE.md"])
        # Another project whose folder name starts the same way must not be picked up.
        self.transcript(self.projects / (self.encode(self.root) + "-old") / "cccc3333.jsonl", "/elsewhere",
                        [(0, 10, 0, 999999, "1h")], title="relay 12/01 10:00 nope")

    def usage(self, *args):
        return self.run_ok("usage", "--projects-dir", str(self.projects), *args)

    def test_a_chat_with_its_helpers(self):
        self.build()
        out = self.usage()
        self.assertIn("relay 12/01 10:00 F1 F2 (aaaa1111)", out)
        self.assertIn("2 turns, context 40,010 at start, 65,010 max", out)
        grid = next(row for row in out.splitlines() if "F1 build the grid" in row)
        self.assertEqual(grid.split()[1:9], ["13", "3", "50,010", "90,010", "1", "90,000", "5m", "no"])
        self.assertIn("cold after 12 min", grid)
        clone = next(row for row in out.splitlines() if "session in a clone" in row)
        self.assertEqual(clone.split()[1:9], ["25", "2", "70,010", "270,010", "0", "0", "1h", "YES"])
        self.assertIn("over 250,000 tokens", clone)
        tests = next(row for row in out.splitlines() if "T7 write the tests" in row)
        self.assertEqual(tests.split()[8], "YES")
        self.assertIn("Total: 3 helpers, 6 turns, 1 cold turn (90,000 tokens rewritten)", out)
        self.assertIn("Over the threshold: 1 on context (250,000), 0 on turns (120). Extra instructions at startup: 2 of 3", out)
        self.assertNotIn("nope", self.usage("--last", "5"))
        self.assertIn("no build chat found", self.run_fail("usage", "--projects-dir", str(self.projects), "nope"))

    def test_one_line_for_the_helper_itself(self):
        self.build()
        self.assertEqual(self.usage("--slice", "F1", "--short").strip(),
                         "F1 build the grid: turn 3 of 120, context 90,010 of 250,000")
        self.run_ok("state", "config", "handoff_turns", "3")
        self.assertIn("threshold reached: hand off now", self.usage("--slice", "F1", "--short"))
        self.assertIn("270,010", self.usage("--slice", "F2"))
        self.assertIn("no helper found", self.run_fail("usage", "--projects-dir", str(self.projects), "--slice", "F9"))


class FlowTests(Case):
    pace = "parallel"

    def test_report_to_done_rounds_and_alarms(self):
        self.add("button grey", "--kind", "bug", "--id", "R1.1")
        self.add("add a gallery", "--id", "R1.2")
        for number in range(1, 7):
            self.add("feature %d" % number)
        self.add("gallery, built another way", "--from", "R1.2")
        self.add("crash on save", "--kind", "bug", "--id", "R2.1")
        self.add("typo on a page nobody opens", "--kind", "bug", "--id", "R2.2", "--tags", "later")
        self.add("wrong total", "--kind", "bug", "--id", "R2.3")
        for item in ["R1.1", "R2.3"] + ["F%d" % n for n in range(1, 8)]:
            self.done(item)
        self.run_ok("slices", "set", "R1.2", "dropped", "--reason", "split")
        times = {"R1_1": {"created": ago(100), "finished": ago(90)}, "R1_2": {"created": ago(100)},
                 "F7": {"created": ago(99), "finished": ago(80)}, "R2_1": {"created": ago(50)},
                 "R2_2": {"created": ago(50)}, "R2_3": {"created": ago(50), "finished": ago(49)}}
        times.update({"F%d" % n: {"created": ago(110), "finished": ago(60)} for n in range(1, 7)})
        self.patch(**times)
        out = self.run_ok("flow", "--points")
        self.assertIn("bug:       4 points, 2 done (median 5.5 h, longest 10.0 h), 1 open, the oldest for 2.1 days, "
                      "1 below the line", out)
        self.assertIn("feature:   1 points, 1 done (median 20.0 h", out)
        self.assertRegex(out, r"R2 .*\s3\s+0\s+8\s+3\.8")
        self.assertIn("reported bug open for 2.1 days: R2.1", out)
        self.assertNotIn("R2.2 (slices", out)
        self.assertRegex(out, r"R1\.2 +feature +reported .* done .* \(F7, after 20\.0 h\)")
        self.assertIn("2 of 2 (100%)", out)
        self.run_fail("flow", "--strict")
        data = json.loads(self.run_ok("flow", "--json"))
        self.assertEqual(data["rounds"][1]["deliveries"], 8)
        self.run_ok("archive")
        self.assertIn("reported bug open for 2.1 days: R2.1", self.run_ok("flow"))

    def test_an_empty_plan_reports_nothing(self):
        out = self.run_ok("flow", "--strict")
        self.assertIn("nothing finished yet", out)
        self.assertIn("no report points yet", out)


class BackupTests(Case):
    def setUp(self):
        super().setUp()
        self.repository()
        holder = Path(tempfile.mkdtemp(prefix="relay-backup-"))
        self.addCleanup(shutil.rmtree, str(holder), True)
        self.remote, self.mirror = holder / "remote.git", holder / "drive"
        self.git(self.root, "init", "-q", "--bare", str(self.remote))
        self.git(self.root, "remote", "add", "backup", str(self.remote))
        self.branch = self.git(self.root, "rev-parse", "--abbrev-ref", "HEAD")

    def remote_head(self):
        return self.git(self.remote, "rev-parse", self.branch)

    def test_nothing_runs_until_it_is_set_up(self):
        self.assertIn("Not set up", self.run_fail("backup"))
        self.assertIn("Not set up: git", self.run_fail("backup", "--git"))
        self.assertIn("No backup part is set up", self.run_ok("backup", "--status"))
        self.assertIn("crontab", self.run_ok("backup", "--schedule"))

    def test_push_is_fast_forward_only_and_stops_on_secrets(self):
        self.run_ok("state", "config", "backup_remote", "backup")
        self.assertIn("never ran", self.run_fail("backup", "--status"))
        self.assertIn("pushed %s (new branch)" % self.branch, self.run_ok("backup", "--git"))
        first = self.git(self.root, "rev-parse", "HEAD")
        self.assertEqual(self.remote_head(), first)
        self.assertIn("up to date", self.run_ok("backup"))
        self.run_ok("backup", "--status")
        self.assertNotIn("BACKUP", self.run_ok("state", "status"))
        # A line that looks like an access token: built here, so the test file itself holds no such line.
        (self.root / "config.txt").write_text("token = %s\n" % ("gh" + "p_" + "A" * 36))
        self.git(self.root, "add", "config.txt")
        self.git(self.root, "commit", "-qm", "oops")
        out = self.run_fail("backup", "--git")
        self.assertIn("secret pattern in %s (config.txt); nothing was pushed" % self.branch, out)
        self.assertEqual(self.remote_head(), first)
        self.assertIn("FAILED", self.run_fail("backup", "--status"))
        self.assertIn("BACKUP git: FAILED", self.run_ok("state", "status"))
        self.assertIn("backup git: FAILED", self.run_ok("board"))
        # History rewritten locally: the remote is left alone.
        self.git(self.root, "reset", "-q", "--hard", first)
        self.git(self.root, "commit", "-q", "--amend", "-m", "base, rewritten")
        self.assertIn("does not continue the remote's history (not forcing)", self.run_fail("backup", "--git"))
        self.assertEqual(self.remote_head(), first)

    def test_the_mirror_never_deletes(self):
        self.run_ok("state", "config", "mirror_dir", str(self.mirror))
        self.handoff("F1", "the handoff")
        (self.plan / ".active").write_text("someone")
        self.assertIn("mirrored demo", self.run_ok("backup", "--mirror"))
        copy = self.mirror / ("%s-demo" % self.root.name)
        self.assertEqual((copy / "handoffs" / "F1" / "F1-handoff.md").read_text(), "the handoff")
        self.assertTrue((copy / "state.json").exists() and (copy / "README.md").exists())
        self.assertFalse((copy / ".active").exists())
        (self.plan / "handoffs" / "F1" / "F1-handoff.md").unlink()
        self.assertIn("0 files copied", self.run_ok("backup"))
        self.assertTrue((copy / "handoffs" / "F1" / "F1-handoff.md").exists())
        self.run_ok("backup", "--status")


class SlotPoolTests(Case):
    def test_a_named_pool_is_separate(self):
        base = ["--dir", str(self.root / "slots"), "--slots", "1", "--poll", "0.05"]
        self.run_ok("slot", *base, "--name", "screen", "--", sys.executable, "-c", "pass")
        self.assertTrue((self.root / "slots" / "screen" / "slot-1.lock").exists())
        self.run_fail("slot", *base, "--name", "../up", "--", sys.executable, "-c", "pass", code=2)


class TrialFixTests(Case):
    """What the first cold-read trial of the skill found."""

    def test_the_lock_follows_a_title_that_changes(self):
        self.run_ok("state", "lock", "--owner", "relay 12/05 16:11 state")
        self.run_ok("state", "lock", "--owner", "relay 12/05 16:11 S1")
        self.assertIn("Locked by", self.run_fail("state", "lock", "--owner", "relay 12/05 17:40 state"))
        out = self.run_ok("state", "close", "--session", "relay 12/05 16:11 S2", "--next", "n")
        self.assertFalse((self.plan / ".active").exists())
        self.assertNotIn("lock stays", out)
        self.run_ok("state", "lock", "--owner", "relay 12/05 17:40 state")
        out = self.run_ok("state", "close", "--session", "relay 12/05 16:11 S2", "--next", "n")
        self.assertIn("The lock stays: it belongs to another chat ('relay 12/05 17:40 state')", out)
        self.assertTrue((self.plan / ".active").exists())

    def test_dirty_ignores_the_plan_and_claude_folders(self):
        self.repository()
        (self.root / ".claude" / "skills").mkdir(parents=True)
        (self.root / ".claude" / "skills" / "x.md").write_text("x")
        self.assertNotIn("DIRTY", self.run_ok("state", "status"))
        (self.root / "notes.txt").write_text("x")
        self.assertIn("DIRTY: 1 uncommitted", self.run_ok("state", "status"))

    def test_a_commit_of_the_plan_folder_alone_is_not_stale(self):
        self.repository()
        self.run_ok("state", "close", "--session", "relay 12/05 16:11 S1", "--next", "n")
        self.git(self.root, "add", "plan")
        self.git(self.root, "commit", "-qm", "relay: close")
        self.assertNotIn("STALE", self.run_ok("state", "status"))
        (self.root / "app.txt").write_text("two\n")
        self.git(self.root, "commit", "-qam", "work done outside relay")
        self.assertIn("STALE: HEAD is", self.run_ok("state", "status"))

    def test_a_slice_commit_with_the_plan_folder_is_not_stale(self):
        self.repository()
        self.run_ok("state", "close", "--session", "relay 12/05 16:11 S1", "--next", "n")
        self.git(self.root, "add", "plan")
        self.git(self.root, "commit", "-qm", "relay: close")
        self.add("a feature")
        self.done("F1")
        (self.root / "app.txt").write_text("two\n")
        self.git(self.root, "add", "app.txt", "plan")
        self.git(self.root, "commit", "-qm", "F1: the code and the plan folder together")
        self.assertNotIn("STALE", self.run_ok("state", "status"))     # this chat's own slice, or a shift that died
        (self.root / "app.txt").write_text("three\n")
        self.git(self.root, "commit", "-qam", "work done outside relay")
        self.assertIn("STALE: HEAD is", self.run_ok("state", "status"))

    def test_start_says_what_the_session_title_ends_with(self):
        self.add("one", "--writes", "a.py")
        self.add("two", "--writes", "b.py")
        self.assertIn('session title: its last part is now "F1"', self.run_ok("slices", "start", "F1"))
        self.assertIn('session title: its last part is now "F1 F2"', self.run_ok("slices", "start", "F2", "--force"))

    def test_scripts_print_the_time_line_and_the_title(self):
        line = r"^\d\d:\d\d - nothing in progress$"
        self.assertRegex(self.run_ok("state", "status").splitlines()[-1], line)
        self.assertRegex(self.run_ok("board").splitlines()[-1], line)
        self.assertRegex(self.run_ok("state", "resume"), r"title for this chat: relay \d\d/\d\d \d\d:\d\d state")
        out = self.run_ok("state", "close", "--session", "relay 12/05 16:11 S1", "--next", "n", "--context", "9000")
        self.assertRegex(out.splitlines()[0], line)
        self.assertEqual(out.splitlines()[-1], "Continue in this chat.")
        self.assertIn("If the user says that chat is gone", self.run_fail("state", "resume", code=10))

    def test_start_keeps_the_rollback_point_and_finish_wants_a_real_duration(self):
        self.repository()
        self.add("a")
        head = self.git(self.root, "rev-parse", "--short", "HEAD")
        self.assertIn("rollback point: commit %s" % head, self.run_ok("slices", "start", "F1"))
        self.assertEqual(self.item("F1")["base"], head)
        refused = self.run_fail("slices", "finish", "F1", "--evidence", "ok")
        self.assertIn("NOT FINISHED: nothing in the project changed since `slices.py start F1`", refused)
        self.assertIn("pass the real time with --minutes", refused)
        self.assertEqual(self.item("F1")["status"], "doing")
        (self.root / "app.txt").write_text("the work\n")
        self.assertIn("F1 done in 1 min", self.run_ok("slices", "finish", "F1", "--evidence", "ok"))
        self.add("b")
        self.run_ok("slices", "start", "F2")
        self.git(self.root, "commit", "-qam", "the work, committed before finish")
        self.patch(F2={"started": ago(1)})
        self.assertIn("F2 done in 60 min", self.run_ok("slices", "finish", "F2", "--evidence", "ok"))

    def test_files_left_from_before_do_not_count_as_work(self):
        self.repository()
        (self.root / "notes.txt").write_text("left by an earlier manual check\n")
        (self.root / "app.txt").write_text("edited before the slice started\n")
        self.add("a")
        self.run_ok("slices", "start", "F1")
        self.assertIn("NOT FINISHED", self.run_fail("slices", "finish", "F1", "--evidence", "ok"))
        (self.root / "notes.txt").write_text("now with the work of the slice in it\n")
        self.assertIn("F1 done", self.run_ok("slices", "finish", "F1", "--evidence", "ok"))

    def test_outside_git_only_the_clock_can_tell(self):
        self.add("a")
        self.run_ok("slices", "start", "F1")
        self.assertIn("NOT FINISHED", self.run_fail("slices", "finish", "F1", "--evidence", "ok"))
        self.patch(F1={"started": ago(0.5)})
        self.assertIn("F1 done in 30 min", self.run_ok("slices", "finish", "F1", "--evidence", "ok"))

    def test_a_slice_shows_its_contract(self):
        self.add("gallery", "--done-when", "arrows and Esc work", "--writes", "js/gallery.js", "--brief", "b.md",
                 "--name", "Gallery", "--description", "Photos open full screen.")
        self.add("bare")
        out = self.run_ok("slices", "start", "F1")
        for text in ("done when: arrows and Esc work", "writes: js/gallery.js", "brief: b.md"):
            self.assertIn(text, out)
        shown = self.run_ok("slices", "show", "F1")
        for text in ("F1 [doing] feature: gallery", "band: planned (feature)", "description: Photos open full screen.",
                     "done when: arrows and Esc work"):
            self.assertIn(text, shown)
        self.assertIn("done when: MISSING", self.run_ok("slices", "show", "F2"))
        self.run_fail("slices", "show", "F9")

    def test_the_log_entry_takes_its_time_from_the_clock(self):
        self.run_ok("state", "log", "--session", "relay 12/05 16:24 F1", "F1 done,   est 40 real 31", "one decision")
        self.run_ok("state", "log", "--session", "relay 12/05 17:40 F2", "F2 done")
        rows = (self.plan / "LOG.md").read_text().splitlines()
        self.assertEqual(rows[0], "# Log")
        self.assertRegex(rows[2], r"^## relay 12/05 17:40 F2 \(logged \d\d/\d\d \d\d:\d\d\)$")
        self.assertEqual(rows[3], "- F2 done")
        self.assertRegex(rows[5], r"^## relay 12/05 16:24 F1 \(logged ")
        self.assertEqual(rows[6:8], ["- F1 done, est 40 real 31", "- one decision"])

    def test_a_slice_can_go_before_another_when_the_work_needs_it(self):
        self.add("one")
        self.add("two")
        self.assertIn("planned (before F1)", self.run_ok("slices", "add", "split the big file", "--kind", "chore",
                                                         "--before", "F1"))
        self.assertEqual(self.order(), ["C1", "F1", "F2"])
        self.assertNotIn("pinned", self.item("C1"))
        self.run_ok("triage", "--full")
        self.assertEqual(self.order(), ["C1", "F1", "F2"])
        self.assertIn("no open slice F9", self.run_fail("slices", "add", "x", "--before", "F9"))

    def test_one_worker_gets_no_crowded_file_alarm(self):
        for name in ("one", "two", "three"):
            self.add(name, "--writes", "app.py")
        self.assertNotIn("crowded", self.run_ok("board"))
        self.run_ok("state", "config", "max_workers", "3")
        self.assertIn("crowded file: 3 ready slices wait for app.py", self.run_ok("board"))

    def test_agreed_commits_show_everywhere(self):
        self.repository()
        self.assertIn("commits = False", self.run_ok("state", "config", "commits"))
        self.assertIn("local commits: not agreed", self.run_ok("state", "status"))
        self.assertNotIn("not in git yet", self.run_ok("board"))
        self.run_ok("state", "config", "commits", "true")
        self.run_ok("state", "config", "milestones", '["Sign up", "Checkout"]')
        status = self.run_ok("state", "status")
        self.assertIn("local commits: agreed", status)
        self.assertIn("milestones: [ ] Sign up; [ ] Checkout", status)
        self.assertIn("not in git yet: plan/demo", self.run_ok("board"))
        self.assertIn("tagged accepted/sign-up", self.run_ok("state", "accept", "Sign up"))
        self.assertIn("milestones: [x] Sign up; [ ] Checkout", self.run_ok("state", "status"))
        self.git(self.root, "add", "plan")
        self.git(self.root, "commit", "-qm", "plan")
        self.assertNotIn("not in git yet", self.run_ok("board"))

    def test_a_decision_travels_with_its_slice(self):
        self.add("shopping list")
        self.run_ok("questions", "--ask", "Sort by aisle or by name?")
        self.run_ok("questions", "--ask", "Which colours?")
        out = self.run_ok("questions")
        self.assertIn("(general 1) Sort by aisle or by name?", out)
        self.assertIn("(general 2) Which colours?", out)
        self.assertIn("No general question number 7", self.run_fail("questions", "--decide", "x", "--clear-general", "7"))
        self.assertEqual(self.state()["decisions"], [])
        self.run_ok("questions", "--decide", "sort by aisle", "--clear-general", "1", "--note", "F1")
        self.assertEqual(self.state()["questions"], ["Which colours?"])
        self.assertRegex(self.run_ok("state", "status"), r"decision: \d\d/\d\d \d\d:\d\d sort by aisle")
        self.assertRegex(self.run_ok("slices", "start", "F1"), r"decided: \d\d/\d\d \d\d:\d\d sort by aisle")
        self.run_ok("questions", "--decide", "blue", "--clear-general")
        self.assertEqual(self.state()["questions"], [])


class BatonTests(Case):
    """The baton with a simulated clock: nothing is measured, every sign of life comes from the environment."""

    def setUp(self):
        super().setUp()
        home = Path(tempfile.mkdtemp(prefix="relay-claude-")).resolve()
        self.addCleanup(shutil.rmtree, str(home), True)
        self.projects, self.app = home / "projects", home / "app"
        self.projects.mkdir()
        self.started = time.time()
        self.env.update(RELAY_PROJECTS_DIR=str(self.projects), RELAY_APP_SESSIONS=str(self.app), RELAY_POWER="ac",
                        RELAY_BATON_BUSY="0", RELAY_BATON_FINISHED="1", RELAY_BATON_SESSION="")
        self.add("a feature")           # work above the line, so a shift has a reason to start
        self.at(0)

    def at(self, minutes):
        self.env["RELAY_BATON_NOW"] = str(self.started + minutes * 60)

    def baton(self, *args):
        return self.run_ok("baton", *args)

    def verdict(self, *args):
        return self.baton(*args).splitlines()[0]

    def refused(self, *args):
        """BUSY, LOST and NO-SHIFT end with exit code 1, so a chain joined by `&&` stops there."""
        return self.run_fail("baton", *args)

    def data(self):
        return json.loads((self.plan / "baton.json").read_text())

    def test_off_until_the_user_turns_it_on(self):
        self.assertIn("WAIT: this plan has no baton", self.verdict("tick"))
        self.assertIn("OFF: this plan has no baton", self.verdict("take", "--title", "relay 12/10 06:30 state"))
        self.assertIn("OFF", self.verdict("status"))
        self.assertFalse((self.plan / "baton.json").exists())
        ignore = self.plan / ".gitignore"       # a plan made before the baton existed does not ignore its file yet
        ignore.write_text(ignore.read_text().replace("baton.json\n", ""))
        out = self.baton("start")
        self.assertIn("ON:", out)
        self.assertIn("No tick seen yet", out)
        self.assertIn("baton.json", (self.plan / ".gitignore").read_text().split())
        self.assertIn("BATON: on; the watchdog ticked never", self.verdict("status"))
        self.assertIn("baton: on", self.run_ok("state", "status"))
        self.assertIn("STOPPED", self.verdict("stop", "--reason", "holiday"))
        self.assertIn("WAIT: the baton is stopped (user", self.verdict("tick"))
        self.assertNotIn("baton: on", self.run_ok("state", "status"))

    def test_a_scheduled_shift_takes_signs_and_passes(self):
        self.baton("start")
        out = self.baton("tick")
        self.assertIn("TAKE: shift 1. Before: no shift before.", out)
        self.assertIn("baton.py sign --title", out)
        self.at(1)
        self.assertIn('WAIT: shift 1 ("no title yet") is alive', self.verdict("tick"))
        self.assertIn('SIGNED: shift 1, "relay 12/10 02:00 state"', self.verdict("sign", "--title", "relay 12/10 02:00 state"))
        self.assertEqual((self.plan / ".active").read_text().strip(), "relay 12/10 02:00 state")
        self.at(20)
        self.assertIn("PULSE: shift 1", self.verdict("pulse", "--title", "relay 12/10 02:00 F1"))
        self.assertEqual(self.data()["holder"]["title"], "relay 12/10 02:00 F1")      # the title follows the slice
        self.assertEqual((self.plan / ".active").read_text().strip(), "relay 12/10 02:00 F1")
        self.at(40)                     # 20 minutes after the pulse: still alive
        self.assertIn("is alive", self.verdict("tick"))
        self.assertEqual(self.verdict("pass", "--reason", "context threshold"),
                         "PASSED: shift 1, 40 min, 1 slice finished. The next shift starts by itself at the next "
                         "tick of the watchdog.")
        self.assertFalse((self.plan / ".active").exists())
        self.assertIn("NO-SHIFT", self.refused("pass", "--reason", "twice"))
        self.at(45)
        self.assertRegex(self.verdict("tick"), r"TAKE: shift 2\. Before: shift 1 closed at .* \(passed: context threshold\)")
        row = self.data()["history"][0]
        self.assertEqual((row["shift"], row["origin"], row["minutes"], row["finished"], row["end"]),
                         (1, "scheduled", 40, 1, "passed"))

    def test_a_silent_shift_is_replaced_and_told_that_it_lost(self):
        self.baton("start")
        self.env["RELAY_BATON_SESSION"] = "first"
        self.baton("tick")
        self.baton("sign", "--title", "relay 12/10 02:00 state")
        self.env["RELAY_BATON_SESSION"] = "second"
        self.at(20)
        self.assertIn("BUSY: the baton is with shift 1", self.refused("sign", "--title", "relay 12/10 02:20 state"))
        self.at(40)                     # no pulse, no transcript, no helper, no command: dead
        out = self.baton("tick")
        self.assertIn('TAKE: shift 2. Before: shift 1 ("relay 12/10 02:00 state") died without closing: nothing '
                      "moves any more", out)
        self.assertIn("The shift before died", out)
        self.env["RELAY_BATON_SESSION"] = "first"
        self.assertIn("LOST: the baton is with shift 2", self.refused("pulse"))
        self.assertIn("LOST: the baton is with shift 2", self.refused("pass", "--reason", "late"))
        self.assertEqual(self.data()["history"][0]["end"], "dead")
        self.assertEqual(self.data()["holder"]["shift"], 2)

    def test_a_shift_that_never_signs_is_replaced_after_ten_minutes(self):
        self.baton("start")
        self.baton("tick")
        self.at(9)
        self.assertIn('WAIT: shift 1 ("no title yet") is alive', self.verdict("tick"))
        self.at(12)
        self.assertIn("TAKE: shift 2. Before: shift 1 (\"no title\") died without closing: the shift gave no sign "
                      "after it took the baton", self.verdict("tick"))

    def test_heavy_commands_keep_a_silent_shift_alive_for_a_while(self):
        self.baton("start")
        self.baton("tick")
        self.baton("sign", "--title", "relay 12/10 02:00 state")
        self.env["RELAY_BATON_BUSY"] = "1"
        self.at(65)
        self.assertIn("is alive: the chat wrote 65 min ago, heavy commands still run", self.verdict("tick"))
        self.at(120)
        self.assertIn("probably a hung command", self.verdict("tick"))

    def test_a_written_transcript_or_a_helper_is_a_sign_of_life(self):
        self.baton("start")
        self.env["RELAY_BATON_SESSION"] = "abc"
        chat = self.projects / "-some-project" / "abc.jsonl"
        chat.parent.mkdir(parents=True)
        chat.write_text("{}\n")
        self.baton("tick")
        self.baton("sign", "--title", "relay 12/10 02:00 state")
        self.assertEqual(self.data()["holder"]["transcript"], str(chat))
        self.at(60)
        os.utime(str(chat), (self.started + 50 * 60,) * 2)          # the chat wrote 10 minutes ago
        self.assertIn("is alive: the chat wrote 10 min ago", self.verdict("tick"))
        self.at(120)
        helper = chat.with_suffix("") / "subagents" / "agent-a1.jsonl"
        helper.parent.mkdir(parents=True)
        helper.write_text("{}\n")
        os.utime(str(helper), (self.started + 115 * 60,) * 2)       # a helper wrote 5 minutes ago
        self.assertIn("is alive: the chat wrote 70 min ago, a helper 5 min ago", self.verdict("tick"))
        self.at(150)
        self.assertIn("TAKE: shift 2", self.verdict("tick"))

    def test_the_users_chat_and_the_watchdog_do_not_collide(self):
        self.baton("start")
        self.assertIn('TAKE: shift 1 ("relay 12/10 06:30 state"), started by the user.',
                      self.verdict("take", "--title", "relay 12/10 06:30 state"))
        self.assertIn("is already yours", self.verdict("take", "--title", "relay 12/10 06:30 F1"))
        self.assertIn('BUSY: shift 1 ("relay 12/10 06:30 F1", user', self.refused("take", "--title", "relay 12/10 06:31 state"))
        self.assertIn("WAIT: shift 1", self.verdict("tick"))
        self.assertIn("TAKE: shift 2", self.verdict("take", "--title", "relay 12/10 06:31 state", "--force"))
        self.assertEqual(self.data()["history"][0]["end"], "taken by the user")
        self.baton("pass", "--reason", "done")
        self.baton("tick")              # a scheduled shift that has not signed yet
        self.assertIn("has not signed yet", self.refused("take", "--title", "relay 12/10 06:40 state"))

    def test_the_guards(self):
        self.baton("start")
        self.env["RELAY_POWER"] = "battery"
        self.assertEqual(self.verdict("tick"), "WAIT: the computer runs on battery; a shift starts on mains power")
        self.env["RELAY_POWER"] = "ac"
        self.run_ok("slices", "set", "F1", "parked", "--reason", "later")
        self.assertIn("WAIT-PUSH: relay: the queue above the line is empty", self.verdict("tick"))
        self.assertIn("WAIT: relay: the queue above the line is empty", self.verdict("tick"))    # the push goes once
        self.add("a bug", "--kind", "bug")
        self.env["RELAY_BATON_FINISHED"] = "0"
        for shift in (1, 2):            # two long shifts that finish nothing
            self.assertIn("TAKE: shift %d" % shift, self.verdict("tick"))
            self.at(45 * shift)
            self.baton("pass", "--reason", "nothing finished")
        self.assertIn("WAIT-PUSH: relay: 2 shifts in a row finished no slice. The baton is stopped", self.verdict("tick"))
        self.assertRegex(self.verdict("tick"), r"WAIT: the baton is stopped \(guard.*a /relay typed by the user turns it on")
        self.assertIn("The baton was stopped by a guard; it is on again.",
                      self.verdict("take", "--title", "relay 12/10 09:00 state"))
        self.env["RELAY_BATON_FINISHED"] = "1"
        self.baton("pass", "--reason", "one")
        for _ in range(2):              # with the user's short shift, three in a row closed at once
            self.assertIn("TAKE", self.verdict("tick"))
            self.baton("pass", "--reason", "died at startup")
        self.assertIn("WAIT-PUSH: relay: 3 shifts in a row died at startup", self.verdict("tick"))
        self.assertFalse(self.data()["on"])

    def test_the_push_goes_again_after_work_was_done(self):
        self.baton("start")
        self.run_ok("slices", "set", "F1", "parked", "--reason", "later")
        self.assertIn("WAIT-PUSH", self.verdict("tick"))
        self.add("a bug", "--kind", "bug")
        self.assertIn("TAKE: shift 1", self.verdict("tick"))
        self.baton("pass", "--reason", "done")
        self.run_ok("slices", "set", "B1", "parked", "--reason", "later")
        self.assertIn("WAIT-PUSH: relay: the queue above the line is empty", self.verdict("tick"))

    def test_too_many_shifts_in_one_day(self):
        self.baton("start")
        data = self.data()
        today = datetime.datetime.fromtimestamp(self.started).astimezone().isoformat(timespec="seconds")
        data["history"] = [{"shift": n, "since": today, "minutes": 60, "finished": 1, "end": "passed"} for n in range(1, 17)]
        (self.plan / "baton.json").write_text(json.dumps(data))
        self.assertIn("WAIT-PUSH: relay: 16 shifts today, over the limit", self.verdict("tick"))
        self.assertTrue(self.data()["on"])

    def test_passing_without_a_watchdog_or_with_a_stop(self):
        self.baton("start")
        self.baton("take", "--title", "relay 12/10 06:30 state")
        out = self.baton("pass", "--reason", "done")
        self.assertIn("PASSED-NO-WATCHDOG: shift 1, 0 min, 1 slice finished. The scheduled task ticked never", out)
        self.assertEqual(out.splitlines()[-1], 'Last line of your message: "Open a new chat and type /relay."')
        self.baton("tick")
        self.at(100)                    # the last tick is 100 minutes old
        self.assertIn("PASSED-NO-WATCHDOG", self.verdict("pass", "--reason", "done"))
        self.baton("tick")
        self.assertIn("PASSED-STOPPED: shift 3, 0 min, 1 slice finished. The baton is stopped (the check is broken)",
                      self.verdict("pass", "--reason", "broken", "--stop", "the check is broken"))
        self.assertIn("WAIT: the baton is stopped (shift 3", self.verdict("tick"))
        out = self.baton("take", "--title", "relay 12/10 09:00 state")      # stopped by a shift, not by a guard
        self.assertIn("nothing starts after this shift", out)
        self.assertIn("PASSED-STOPPED", self.verdict("pass", "--reason", "done"))

    def test_status_gives_the_link_and_says_if_it_shows_on_the_phone(self):
        records = self.app / "account" / "org"
        records.mkdir(parents=True)
        (records / "local_one.json").write_text(json.dumps({
            "sessionId": "local_one", "cliSessionId": "first", "title": "relay 12/10 02:00 F1 B2",
            "previousTitles": ["relay 12/10 02:00 state"], "cwd": str(self.root)}))
        (records / "local_two.json").write_text(json.dumps({
            "sessionId": "local_two", "cliSessionId": "second", "title": "relay 12/10 04:00 F3",
            "bridgeSessionIds": ["bridge"], "cwd": str(self.root)}))
        (records / "local_helper.json").write_text(json.dumps({     # a helper in a clone, with the same kind of title
            "sessionId": "local_helper", "cliSessionId": "x", "title": "relay 12/10 02:00 F1",
            "cwd": str(self.root) + "-agents/F1"}))
        self.baton("start")
        self.env["RELAY_BATON_SESSION"] = "first"
        self.baton("tick")
        self.baton("sign", "--title", "relay 12/10 02:00 state")
        self.at(50)
        self.baton("pass", "--reason", "context threshold")
        self.env["RELAY_BATON_SESSION"] = "second"
        self.baton("tick")
        self.baton("sign", "--title", "relay 12/10 04:00 state")
        out = self.baton("status")
        self.assertIn('Shift 2 ("relay 12/10 04:00 F3", scheduled', out)
        self.assertIn("open it: claude://claude.ai/epitaxy/local_two (it shows on the phone)", out)
        self.assertIn('50 min, 1 slice finished, passed: context threshold ("relay 12/10 02:00 F1 B2")', out)
        self.assertIn("open it: claude://claude.ai/epitaxy/local_one (not on the phone: Remote Control is off for it)", out)
        data = self.data()              # a shift recorded without its session id is found by its title
        data["history"][0]["session"] = None
        (self.plan / "baton.json").write_text(json.dumps(data))
        shown = json.loads(self.baton("status", "--json"))
        self.assertEqual(shown["history"][0]["link"], "claude://claude.ai/epitaxy/local_one")
        self.assertEqual((shown["current"]["phone"], shown["current"]["alive"], shown["on"]), (True, True, True))
        shutil.rmtree(str(self.app))    # without the app's records only the links are missing
        out = self.baton("status")
        self.assertIn('Shift 2 ("relay 12/10 04:00 state"', out)
        self.assertNotIn("open it", out)

    def test_closing_leaves_the_last_line_to_the_baton(self):
        self.baton("start")
        self.baton("take", "--title", "relay 12/10 06:30 state")
        out = self.run_ok("state", "close", "--session", "relay 12/10 06:30 state", "--next", "the filter", "--context", "9000")
        self.assertIn("The baton is on: after the commit of the plan folder, run `baton.py pass", out)
        self.assertNotIn("Continue in this chat", out)
        self.assertEqual(self.state()["resume"]["mode"], "new_chat")

    # ---------- what the cold-read trial of relay 4 found ----------

    def task_text(self, out):
        """The instructions of the scheduled task, as printed between the two rules."""
        rule = "-" * 20
        rows = out.splitlines()
        first = rows.index(rule)
        return rows[first + 1:rows.index(rule, first + 1)]

    def test_start_prints_the_scheduled_task_with_the_paths_filled_in(self):
        out = self.baton("start")
        self.assertIn("No tick seen yet", out)
        root = self.root.resolve()
        self.assertIn("  Folder: %s\n" % root, out)            # the project, not the plan folder inside it
        self.assertIn("  Schedule: every 30 minutes", out)
        command = "python3 %s tick --plan %s" % (SCRIPTS / "baton.py", root / "plan" / "demo")
        self.assertIn(command, self.task_text(out))
        self.assertIn("only if they say so in words", out)
        self.baton("tick")
        self.assertNotIn("Folder:", self.baton("start"))        # the watchdog ticks: no need to create it again
        again = self.baton("task")
        self.assertEqual(self.task_text(again), self.task_text(out))
        # references/baton.md shows the same instructions, with two placeholders in the command
        page = (SCRIPTS.parent / "references" / "baton.md").read_text(encoding="utf-8")
        shown = page.split("```text\n")[1].split("\n```")[0].splitlines()
        self.assertEqual([row for row in shown if not row.startswith("python3 ")],
                         [row for row in self.task_text(out) if not row.startswith("python3 ")])
        self.assertIn("python3 <R>/scripts/baton.py tick --plan <project>/plan/<slug>", shown)

    def test_the_chat_that_turns_the_baton_on_becomes_the_first_shift(self):
        self.run_ok("state", "lock", "--owner", "relay 12/10 06:30 F1")
        out = self.baton("start")
        self.assertIn('Shift 1 is the build chat that holds the session lock ("relay 12/10 06:30 F1")', out)
        self.assertIn('WAIT: shift 1 ("relay 12/10 06:30 F1") is alive', self.verdict("tick"))
        self.assertIn("is already yours", self.verdict("take", "--title", "relay 12/10 06:30 F2"))
        self.assertIn("PASSED: shift 1", self.verdict("pass", "--reason", "done"))
        self.assertEqual(self.data()["history"][0]["origin"], "user")
        self.assertNotIn("Shift 2 is the build chat", self.baton("start"))      # no lock: nobody to make a shift of

    def test_the_first_shift_is_the_chat_of_the_lock_not_the_chat_that_ran_start(self):
        chat = self.projects / "-some-project" / "abc.jsonl"
        chat.parent.mkdir(parents=True)
        chat.write_text(json.dumps({"type": "custom-title", "customTitle": "relay 12/10 06:30 F1"}) + "\n")
        self.run_ok("state", "lock", "--owner", "relay 12/10 06:30 state")
        self.env["RELAY_BATON_SESSION"] = "another-chat"
        self.baton("start")
        self.assertEqual((self.data()["holder"]["session"], self.data()["holder"]["transcript"]), ("abc", str(chat)))
        self.assertIn("LOST", self.refused("pulse", "--title", "relay 12/10 06:30 F1"))
        self.env["RELAY_BATON_SESSION"] = "abc"
        self.assertIn("PULSE: shift 1", self.verdict("pulse", "--title", "relay 12/10 06:30 F1"))

    def test_an_old_lock_does_not_make_a_shift(self):
        self.run_ok("state", "lock", "--owner", "relay 12/10 01:00 F1")
        old = time.time() - 3 * 3600
        os.utime(str(self.plan / ".active"), (old, old))
        self.assertNotIn("Shift 1 is the build chat", self.baton("start"))
        self.assertIsNone(self.data()["holder"])

    def test_the_lock_is_refused_while_the_baton_is_on(self):
        self.baton("start")
        out = self.run_fail("state", "lock", "--owner", "relay 12/10 06:30 state")
        self.assertIn('baton.py take --title "relay 12/10 06:30 state"', out)
        self.assertFalse((self.plan / ".active").exists())
        self.baton("stop", "--reason", "holiday")
        self.run_ok("state", "lock", "--owner", "relay 12/10 06:30 state")

    def test_resume_and_status_say_who_holds_the_baton(self):
        self.assertNotIn("baton:", self.run_ok("state", "resume"))
        self.baton("start")
        for command in ("resume", "status"):
            self.assertIn("baton: on, no shift in progress", self.run_ok("state", command))
        self.env["RELAY_BATON_SESSION"] = "first"
        self.baton("tick")
        self.assertIn("baton: on, this chat holds it (shift 1, not signed yet)", self.run_ok("state", "resume"))
        self.baton("sign", "--title", "relay 12/10 02:00 state")
        self.assertIn("baton: on, this chat holds it (shift 1): `baton.py pulse", self.run_ok("state", "status"))
        self.env["RELAY_BATON_SESSION"] = "second"
        for command in ("resume", "status"):
            self.assertIn('baton: on, shift 1 holds it ("relay 12/10 02:00 state", started by the watchdog)',
                          self.run_ok("state", command))

    def test_busy_names_the_shift_as_the_app_shows_it_and_gives_its_link(self):
        records = self.app / "account" / "org"
        records.mkdir(parents=True)
        (records / "local_one.json").write_text(json.dumps({
            "sessionId": "local_one", "cliSessionId": "first", "title": "relay 12/10 02:00 F3",
            "previousTitles": ["relay 12/10 02:00 state"], "cwd": str(self.root)}))
        self.baton("start")
        self.env["RELAY_BATON_SESSION"] = "first"
        self.baton("tick")
        self.baton("sign", "--title", "relay 12/10 02:00 state")
        self.env["RELAY_BATON_SESSION"] = "second"
        out = self.refused("take", "--title", "relay 12/10 02:00 state")      # started in the same minute
        self.assertIn('BUSY: shift 1 ("relay 12/10 02:00 F3", scheduled', out)
        self.assertIn("open it: claude://claude.ai/epitaxy/local_one", out)
        self.assertIn("Give the user its title and that link, then stop", out)
        self.assertEqual(self.data()["holder"]["session"], "first")

    def test_only_this_projects_heavy_commands_keep_a_silent_shift_alive(self):
        del self.env["RELAY_BATON_BUSY"]            # measured for real, with a name no other project uses
        heavy = "relay-test-heavy-%d" % os.getpid()
        self.baton("start", "--processes", heavy)
        self.baton("tick")
        self.baton("sign", "--title", "relay 12/10 02:00 state")
        sleeper = [sys.executable, "-c", "import time; time.sleep(120)", heavy]
        elsewhere = tempfile.mkdtemp(prefix="relay-other-project-")
        self.addCleanup(shutil.rmtree, elsewhere, True)
        for folder in (elsewhere, str(self.root)):
            process = subprocess.Popen(sleeper, cwd=folder)
            self.addCleanup(process.wait)
            self.addCleanup(process.kill)
            if folder == elsewhere:                 # another project's command: the silent shift is replaced
                self.at(65)
                self.assertIn("TAKE: shift 2", self.verdict("tick"))
                self.baton("sign", "--title", "relay 12/10 03:05 state")
        self.at(130)                                # this project's own command keeps a silent shift for a while
        self.assertIn("is alive: the chat wrote 65 min ago, heavy commands still run", self.verdict("tick"))

    def test_a_chat_that_lost_the_baton_cannot_close_the_plan(self):
        self.baton("start")
        self.env["RELAY_BATON_SESSION"] = "first"
        self.baton("tick")
        self.baton("sign", "--title", "relay 12/10 02:00 state")
        self.env["RELAY_BATON_SESSION"] = "second"
        self.at(40)
        self.assertIn("TAKE: shift 2", self.verdict("tick"))
        self.baton("sign", "--title", "relay 12/10 02:40 state")
        self.env["RELAY_BATON_SESSION"] = "first"
        out = self.refused("pulse", "--title", "relay 12/10 02:00 F1")
        self.assertIn('LOST: the baton is with shift 2 ("relay 12/10 02:40 state"', out)
        self.assertIn("no `state.py close`", out)
        out = self.run_fail("state", "close", "--session", "relay 12/10 02:00 F1", "--next", "finish F1")
        self.assertIn("LOST: the baton is with shift 2", out)
        self.assertIsNone(self.state()["resume"])                    # the note of the shift that works is not overwritten
        self.assertEqual((self.plan / ".active").read_text().strip(), "relay 12/10 02:40 state")
        self.env["RELAY_BATON_SESSION"] = "second"
        out = self.run_ok("state", "close", "--session", "relay 12/10 02:40 F2", "--next", "the filter")
        self.assertIn("run `baton.py pass", out)

    def test_a_chat_that_took_a_stopped_baton_still_passes_it(self):
        self.baton("start")
        self.baton("stop", "--reason", "holiday")
        line = self.verdict("tick")
        self.assertIn("WAIT: the baton is stopped (user", line)
        self.assertIn("`baton.py start` turns it on", line)
        self.assertNotIn("/relay typed by the user", line)
        out = self.run_ok("state", "close", "--session", "relay 12/10 08:00 state", "--next", "n")
        self.assertIn("Open a new chat and type /relay.", out)       # a chat that holds no baton closes as before
        self.env["RELAY_BATON_SESSION"] = "first"
        out = self.baton("take", "--title", "relay 12/10 09:00 state")
        self.assertIn("PASSED-STOPPED", out)
        self.assertNotIn("normal build chat", out)
        out = self.run_ok("state", "close", "--session", "relay 12/10 09:00 F1", "--next", "n", "--context", "9000")
        self.assertIn("The baton is stopped, and this chat still holds it", out)
        self.assertIn("baton.py pass", out)
        self.assertIn("PASSED-STOPPED", self.verdict("pass", "--reason", "done"))
        self.env["RELAY_BATON_SESSION"] = "second"                   # the next /relay is not told BUSY
        self.assertIn("TAKE: shift 2", self.verdict("take", "--title", "relay 12/10 09:05 state"))


class UsageDaysTests(Case):
    """Tokens per day, counted from synthetic transcripts dated today and yesterday (local noon)."""

    def setUp(self):
        super().setUp()
        self.root = self.root.resolve()
        self.plan = self.root / "plan" / "demo"
        home = Path(tempfile.mkdtemp(prefix="relay-claude-")).resolve()
        self.addCleanup(shutil.rmtree, str(home), True)
        self.projects = home / "projects"
        noon = datetime.datetime.now().replace(hour=12, minute=0, second=0, microsecond=0)
        self.today, self.yesterday = noon, noon - datetime.timedelta(days=1)

    def answer(self, key, when, fresh=0, read=0, five=0, hour=0, out=0):
        stamp = when.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        return {"type": "assistant", "timestamp": stamp, "message": {"id": key, "usage": {
            "input_tokens": fresh, "cache_read_input_tokens": read, "cache_creation_input_tokens": five + hour,
            "output_tokens": out, "cache_creation": {"ephemeral_5m_input_tokens": five, "ephemeral_1h_input_tokens": hour}}}}

    def write(self, path, rows):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8")

    def usage(self, *args):
        return self.run_ok("usage", "--projects-dir", str(self.projects), *args)

    def row(self, out, day):
        return next(row.split() for row in out.splitlines() if row.strip().startswith(day))

    def test_days_in_millions_counted_once_and_kept(self):
        mine = self.projects / re.sub(r"[^A-Za-z0-9]", "-", str(self.root))
        big = self.answer("m1", self.today, fresh=1000000, read=10000000, five=2000000, hour=3000000, out=1000000)
        self.write(mine / "aaaa.jsonl", [big, big,                      # the same answer on two rows
                                         self.answer("m2", self.yesterday, read=5000000)])
        self.write(mine / "aaaa" / "subagents" / "agent-a1.jsonl", [big])   # and once more in a subagent file
        self.write(self.projects / "-another-project" / "bbbb.jsonl", [self.answer("m3", self.today, read=4000000)])
        out = self.usage("--days", "2")
        today, yesterday = self.today.date().isoformat(), self.yesterday.date().isoformat()
        self.assertEqual(self.row(out, today), [today + "*", "21.0", "15.9", "17.0", "2"])
        self.assertEqual(self.row(out, yesterday), [yesterday, "5.0", "0.5", "5.0", "1"])
        self.assertEqual(self.row(out, "total"), ["total", "5.0", "0.5", "5.0", "1"])    # today is still running
        kept = json.loads((self.plan / "usage-days.json").read_text())["days"]
        self.assertEqual(list(kept), [yesterday])
        shutil.rmtree(str(self.projects))       # the transcripts are deleted: a finished day keeps its numbers
        self.projects.mkdir()
        for extra in ([], ["--recount"]):
            out = self.usage("--days", "3", *extra)
            self.assertEqual(self.row(out, yesterday), [yesterday, "5.0", "0.5", "5.0", "1"])
            self.assertEqual(self.row(out, today)[1:], ["-", "-", "-", "0"])
        self.assertIn("at least 1", self.run_fail("usage", "--projects-dir", str(self.projects), "--days", "0"))


class PageTests(Case):
    """The plan as a page: what it shows comes from the other scripts, and it changes only the order."""

    def setUp(self):
        super().setUp()
        if str(SCRIPTS) not in sys.path:
            sys.path.insert(0, str(SCRIPTS))
        import page
        self.page = page
        self.add("Grid", "--kind", "feature", "--writes", "src/grid.css", "--name", "The project grid",
                 "--description", "The projects show as a grid.", "--done-when", "the grid shows")
        self.add("Filter", "--kind", "feature", "--writes", "src/filter.js", "--needs", "F1", "--brief", "b.md")
        self.add("Domain", "--kind", "user")

    def test_json_shows_the_queue_in_plain_words(self):
        data = json.loads(self.run_ok("page", "--json"))
        cards = {c["id"]: c for c in data["queue"]}
        self.assertEqual(cards["F1"]["name"], "The project grid")
        self.assertTrue(cards["F1"]["ready"])
        self.assertIn("waits for F1 (position", cards["F2"]["reasons"][0])
        self.assertEqual(cards["U1"]["reasons"], ["a step only you can take"])
        self.assertEqual(data["counters"]["can_start"], 1)
        self.assertEqual(data["for_you"]["steps"], 1)
        self.assertIn("No build chat is working", data["chat"])
        self.add("Footer", "--kind", "feature")             # no files listed
        self.run_ok("slices", "start", "F1")
        cards = {c["id"]: c for c in json.loads(self.run_ok("page", "--json"))["queue"]}
        # Solo: one slice at a time, so the footer only waits for the chat to be free, not for files.
        self.assertEqual((cards["F3"]["ready"], cards["F3"]["reasons"]), (True, []))
        self.assertEqual(cards["F1"]["status"], "doing")

    def test_a_move_is_logged_and_undo_puts_it_back_exactly(self):
        before = self.state()
        self.assertEqual(self.order()[0], "U1")       # triage puts the user's step first
        self.assertEqual(self.page.move(self.plan, "F2", top=True), "now")
        self.assertEqual(self.order()[0], "F2")
        self.page.move(self.plan, "U1", bottom=True)
        self.assertEqual(self.order()[-1], "U1")
        self.assertEqual(self.page.undo(self.plan), "U1")
        self.assertEqual(self.page.undo(self.plan), "F2")
        self.assertEqual(self.state(), before)
        self.assertIsNone(self.page.undo(self.plan))
        with self.assertRaises(ValueError):
            self.page.move(self.plan, "F1", before="NOPE")
        self.assertEqual(self.state(), before)        # a refused move changes nothing
        self.assertEqual(len((self.plan / "moves.log").read_text().splitlines()), 4)

    def serve(self):
        import http.client
        import threading
        from http.server import ThreadingHTTPServer
        server = ThreadingHTTPServer(("127.0.0.1", 0), self.page.Page)
        self.page.Page.plan, self.page.Page.port = self.plan, server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        host = "127.0.0.1:%d" % server.server_address[1]

        def call(method, path, body=None, origin="http://" + host, host_header=host):
            connection = http.client.HTTPConnection(host, timeout=10)
            headers = {"Host": host_header, "Content-Type": "application/json"}
            if origin:
                headers["Origin"] = origin
            connection.request(method, path, body=json.dumps(body) if body is not None else None, headers=headers)
            answer = connection.getresponse()
            return answer.status, answer.read()
        return call

    def test_server_accepts_changes_only_from_its_own_page(self):
        call = self.serve()
        self.assertEqual(call("POST", "/api/move", {"id": "F2", "top": True}, origin="http://evil.example")[0], 403)
        self.assertEqual(call("POST", "/api/move", {"id": "F2", "top": True}, origin=None)[0], 403)
        self.assertEqual(call("GET", "/api/data", host_header="evil.example:80")[0], 403)
        self.assertEqual(self.order()[0], "U1")
        status, body = call("POST", "/api/move", {"id": "F2", "top": True})
        self.assertEqual((status, json.loads(body)["ok"]), (200, True))
        self.assertEqual(self.order()[0], "F2")
        self.assertEqual(call("POST", "/api/move", {"id": "NOPE", "top": True})[0], 400)
        status, body = call("GET", "/api/data")
        self.assertEqual(json.loads(body)["queue"][0]["id"], "F2")

    def test_own_css_is_served_from_the_plan(self):
        call = self.serve()
        self.assertEqual(call("GET", "/theme.css"), (200, b""))
        (self.plan / "page.css").write_text(":root { --accent: #d6336c; }", encoding="utf-8")
        self.assertIn(b"#d6336c", call("GET", "/theme.css")[1])
        self.assertIn(b'href="/theme.css"', call("GET", "/")[1])


if __name__ == "__main__":
    unittest.main()
