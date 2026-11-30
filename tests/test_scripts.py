"""End-to-end tests of the relay scripts, run the way the skill runs them.

  python3 -m unittest discover -s tests
"""
import json
import os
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
            self.run_ok("slices", "finish", item, "--evidence", "ok")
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
    def git(self, folder, *args):
        return subprocess.run(["git", "-C", str(folder), *args], check=True, capture_output=True,
                              env=self.env).stdout

    def setUp(self):
        super().setUp()
        self.git(self.root, "init", "-q")
        (self.root / "app.txt").write_text("one\n")
        (self.root / ".gitignore").write_text("plan/\n")
        self.git(self.root, "add", "app.txt", ".gitignore")
        self.git(self.root, "commit", "-qm", "base")
        self.base = self.git(self.root, "rev-parse", "HEAD").decode().strip()
        holder = Path(tempfile.mkdtemp(prefix="relay-worker-"))
        self.addCleanup(shutil.rmtree, str(holder), True)
        self.worker = holder / "clone"
        self.git(self.root, "clone", "-q", str(self.root), str(self.worker))
        (self.worker / "app.txt").write_text("two\n")
        (self.worker / "new.bin").write_bytes(b"\x00\x01\x02")
        self.git(self.worker, "add", "-A")
        self.patch = holder / "F1.patch"
        self.patch.write_bytes(self.git(self.worker, "diff", "--cached", "--binary", self.base))

    def verify(self, *extra):
        return self.run_script("verify_patch", "--patch", str(self.patch), "--base", self.base,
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


if __name__ == "__main__":
    unittest.main()
