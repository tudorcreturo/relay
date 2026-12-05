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


if __name__ == "__main__":
    unittest.main()
