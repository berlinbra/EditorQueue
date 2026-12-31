"""Queue tests. Each test uses its own temporary project. Run all tests with python -m unittest discover tests"""
import json
import os
import time
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SOURCE = Path(__file__).resolve().parent.parent / "editor-queue"
sys.path.insert(0, str(SOURCE))
import coordination as co


class QueueTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.dir = self.root / ".editor-queue"
        self.dir.mkdir(parents=True)
        for filename in ("editorq.py", "coordination.py", "project.py"):
            shutil.copy(SOURCE / filename, self.dir)
        self.env = dict(os.environ, TEMP=tmp.name, TMP=tmp.name, TMPDIR=tmp.name)
        self.env.pop("CLAUDE_CODE_HOST_SESSION_ID", None)
        self.env.pop("CODEX_THREAD_ID", None)
        for guide in (self.root / "AGENTS.md", self.root / "CLAUDE.md", self.dir / "GUIDE.md"):
            guide.write_text("initial")
        self.cmd = [sys.executable, str(self.dir / "editorq.py")]

    def call(self, *args, ok=True):
        r = subprocess.run(self.cmd + list(args), env=self.env, capture_output=True, text=True, timeout=8)
        self.assertEqual(r.returncode == 0, ok, (args, r.stdout, r.stderr))
        return r.stdout + r.stderr

    def start(self, *args):
        child = subprocess.Popen(self.cmd + list(args), env=self.env, stdout=subprocess.PIPE, text=True)
        self.addCleanup(child.communicate)
        self.addCleanup(lambda: child.poll() is None and child.kill())
        return child

    def data(self):
        return json.loads((self.dir / "queue.json").read_text())

    def take(self, name, mode):
        return self.call("acquire", name, "5", "test", "1", "--"+mode)

    def test_advisories_read_only(self):
        host = dict(name="host", session="a", mode="editor", what="scene=Coast test=spray")
        guest = dict(name="guest", session="b", mode="editor", what="Coast.unity screenshots")
        q = dict(holder=host, line=[guest])
        before = json.dumps(q)
        self.assertIn("offer observations", " ".join(co.advisories(q, "host")))
        self.assertEqual(json.dumps(q), before)
        host["offer"] = "Shore pictures"
        self.assertIn("request", " ".join(co.advisories(q, "guest")))
        for task in ("scene=Desert test=spray", "Coast.unity FPS", "unrelated compile"):
            guest["what"] = task
            self.assertFalse(list(co.advisories(q)))
        guest["what"] = "test=spray"
        self.assertTrue(list(co.advisories(q)))
        guest["mode"] = "worker"
        self.assertFalse(list(co.advisories(q)))
        host.pop("session")
        guest.pop("session")
        self.assertFalse(list(co.advisories(q)))

    def test_duplicate_session_keeps_both_reservations(self):
        for env in ("CODEX_THREAD_ID", "CLAUDE_CODE_HOST_SESSION_ID"):
            self.env[env] = "one-session"
            self.take("copy", "worker")
            output = self.take("controller", "editor")
            self.assertIn("Same session", output)
            self.assertIn("YOUR TURN", output)
            before = self.data()
            self.assertIn("Same session", self.call("check", "copy", "--worker"))
            self.assertEqual(self.data(), before)
            self.assertNotIn("messages", before)
            self.call("done", "controller")
            self.assertNotIn("Same session", self.call("check", "copy", "--worker"))
            self.call("done", "copy")
            del self.env[env]

    def test_offline_advice_keeps_exclusive(self):
        output = self.call("acquire", "offline", "3", "offline tests on a copy, no editor", "2")
        self.assertIn("may fit --worker", output)
        self.assertIn("YOUR TURN", output)
        self.assertEqual(self.data()["holder"]["mode"], "exclusive")
        self.call("done", "offline")
        for task in ("offline benchmark", "test copy and timing", "offline tests then edit Assets",
                     "offline compile then refresh", "standalone performance measurements"):
            self.assertFalse(co.offline_only(task), task)

    def test_watch_suggests_without_waking(self):
        self.call("acquire", "host", "5", "Battle screenshots", "2", "--editor")
        watch = subprocess.Popen(self.cmd + ["watch", "host"], env=self.env,
                                 stdout=subprocess.PIPE, text=True)
        waiter = subprocess.Popen(self.cmd + ["acquire", "guest", "5", "Battle logs", "12", "--editor"],
                                  env=self.env, stdout=subprocess.PIPE, text=True)
        try:
            for _ in range(60):
                if self.data()["line"] and self.data()["holder"].get("pulse"):
                    break
                time.sleep(.05)
            ticket = self.data()["line"][0]["ticket"]
            time.sleep(2.3)
            self.assertIsNone(watch.poll())
            self.assertIsNone(waiter.poll())
            self.assertEqual(ticket, self.data()["line"][0]["ticket"])
            self.assertIn("Possible shared test", self.call("show"))
            self.call("done", "host")
            self.assertEqual(watch.communicate(timeout=4)[0].count("Possible shared test"), 1)
            result = waiter.communicate(timeout=5)[0]
            self.assertEqual(result.count("Possible shared test"), 1)
            self.assertIn("YOUR TURN", result)
            self.call("done", "guest")
        finally:
            for child in (watch, waiter):
                if child.poll() is None:
                    child.kill()
                child.communicate()


    def test_shared_reports(self):
        self.env["CODEX_THREAD_ID"] = "controller"
        self.take("Host", "editor")
        self.env["CODEX_THREAD_ID"] = "different"
        self.call("shared", "Host", "test", "battle", "Guest", ok=False)
        self.take("Copy", "worker")
        self.call("shared", "Copy", "test", "battle", "Guest", ok=False)
        self.env["CODEX_THREAD_ID"] = "controller"
        self.call("shared", "Host", "test", "battle", "Host", ok=False)
        self.call("shared", "Host", "test", "battle", "Guest", "Third")
        self.assertIn("Host + Guest + Third", self.call("show"))
        self.call("shared", "Host", "batch", "files", "Guest", ok=False)
        self.call("shared", "Host", "finish", "Captured sunset")
        self.call("shared", "Host", "finish", "duplicate", ok=False)
        self.call("shared", "Host", "batch", "A.cs and B.cs", "Guest")
        self.call("shared", "Host", "cancel", "conflict")
        self.call("shared", "Host", "batch", "A.cs and C.cs", "Third")
        self.call("done", "Host")
        q = self.data()
        self.assertNotIn("messages", q)
        self.assertEqual(q["holder"]["name"], "Copy")
        self.assertNotIn("shared", q["holder"])
        self.assertEqual([x["status"] for x in q["shared_history"]],
                         ["Completed", "Cancelled", "Outcome unknown"])
        self.assertEqual(q["shared_history"][0]["result"], "Captured sunset")


    def test_instruction_versions(self):
        self.env["CODEX_THREAD_ID"] = "codex-one"
        self.assertIn("AGENTS.md", self.call("show"))
        self.assertNotIn("QUEUE INSTRUCTIONS", self.call("show"))
        self.env["CODEX_THREAD_ID"] = "codex-two"
        self.assertIn("QUEUE INSTRUCTIONS", self.call("show"))
        self.env["CLAUDE_CODE_HOST_SESSION_ID"] = "claude-one"
        self.assertIn("CLAUDE.md", self.call("show"))
        (self.root / "AGENTS.md").write_text("new Codex guidance")
        self.assertNotIn("QUEUE INSTRUCTIONS", self.call("show"))
        del self.env["CLAUDE_CODE_HOST_SESSION_ID"]
        self.assertIn("QUEUE INSTRUCTIONS", self.call("show"))
        self.assertNotIn("QUEUE INSTRUCTIONS", self.call("show"))
        self.assertIn("QUEUE INSTRUCTIONS", self.call("instructions"))
        self.assertFalse((self.dir / "queue.json").exists())

    def test_updates_during_work(self):
        self.take("host", "editor")
        watch = subprocess.Popen(self.cmd + ["watch", "host"], env=self.env,
                                 stdout=subprocess.PIPE, text=True)
        waiter = subprocess.Popen(self.cmd + ["acquire", "next", "5", "test", "20"],
                                  env=dict(self.env, CLAUDE_CODE_HOST_SESSION_ID="other"),
                                  stdout=subprocess.PIPE, text=True)
        try:
            for _ in range(60):
                q = self.data()
                if q["line"] and q["holder"].get("pulse"):
                    break
                time.sleep(.05)
            ticket = q["line"][0]["ticket"]
            time.sleep(.4)
            (self.dir / "GUIDE.md").write_text("updated shared guidance")
            time.sleep(6.5)
            self.assertIsNone(watch.poll())
            self.assertIsNone(waiter.poll())
            self.assertEqual(ticket, self.data()["line"][0]["ticket"])
            self.assertIn("QUEUE INSTRUCTIONS", self.call("check", "host"))
            self.assertNotIn("QUEUE INSTRUCTIONS", self.call("check", "host"))
            self.call("done", "host")
            self.assertIn("QUEUE INSTRUCTIONS", watch.communicate(timeout=4)[0])
            text = waiter.communicate(timeout=5)[0]
            self.assertEqual(text.count("QUEUE INSTRUCTIONS"), 2)
            self.assertIn("YOUR TURN", text)
            self.assertEqual(text.count("Waiting for shared access"), 1)
            self.call("done", "next")
        finally:
            for child in (watch, waiter):
                if child.poll() is None:
                    child.kill()
                child.communicate()

    def test_missing_instructions(self):
        self.take("editor", "editor")
        (self.dir / "GUIDE.md").unlink()
        self.call("check", "editor")
        self.call("done", "editor")
        self.assertIsNone(self.data()["holder"])


    def test_both_orders(self):
        for first, second in [("editor", "worker"), ("worker", "editor")]:
            self.take(first, first)
            self.take(second, second)
            self.call("check", "editor")
            self.call("check", "worker", ok=False)
            self.call("check", "worker", "--worker")
            self.call("check", "editor", "--worker", ok=False)
            self.call("offer", "worker", "unavailable", ok=False)
            self.call("doing", "worker", "testing copies")
            self.call("done", first, "finished")
            self.assertEqual(self.data()["holder"]["name"], second)
            self.call("done", second)
            self.assertIsNone(self.data()["holder"])

    def test_no_mode_is_exclusive(self):
        self.call("join", "old", "3", "test")
        self.call("take", "old")
        q = self.data()
        q["holder"].pop("mode")
        q["holder"].pop("turn")
        (self.dir / "queue.json").write_text(json.dumps(q))
        self.call("acquire", "new", "2", "job", "1", "--worker", ok=False)
        self.assertEqual(q, self.data())
        self.call("check", "old")
        self.call("done", "old")

    def test_fairness(self):
        q = dict(holder=dict(mode="editor"), line=[dict(ticket="a",mode="editor"),
                 dict(ticket="b",mode="worker"), dict(ticket="c"), dict(ticket="d",mode="worker")])
        self.assertFalse(co.eligible(q, "a"))
        self.assertTrue(co.eligible(q, "b"))
        self.assertFalse(co.eligible(q, "c"))
        del q["line"][1]
        self.assertFalse(co.eligible(q, "d"))
        q["holder"] = None
        self.assertFalse(co.eligible(q, "d"))

    def test_overlap(self):
        p = self.root / "demo.cs"
        p.write_text("original")
        self.call("intent", "a", "movement", "demo.cs")
        self.assertIn("overlap", self.call("intent", "b", "speed", "demo.cs"))
        self.assertIn("overlap", self.call("inbox", "a"))
        self.call("verify", "a")
        p.write_text("modified")
        self.call("verify", "a", ok=False)
        self.call("clear", "a")
        self.call("verify", "a", ok=False)
        self.call("intent", "b", "bad", "../outside", ok=False)

    def test_sharing(self):
        self.take("host", "editor")
        self.call("offer", "host", "Battle logs")
        self.call("request", "guest", "host", "ocean data")
        self.assertIn("ocean data", self.call("watch", "host"))
        self.call("message", "host", "guest", "logs available")
        self.assertIn("logs available", self.call("inbox", "guest"))
        self.call("check", "guest", ok=False)
        self.call("nudge")
        self.assertIn("NUDGE", self.call("watch", "host"))
        self.call("done", "host")
        self.call("request", "guest", "host", "again", ok=False)

    def test_wait_estimates(self):
        q = dict(holder=dict(mode="worker", since="now", minutes=10), line=[
            dict(mode="editor", name="e", minutes=4), dict(name="both", minutes=5),
            dict(name="w", mode="worker", minutes=2)])
        self.assertEqual(co.estimates(q, lambda _: 2), {"e": 0, "both": 8, "w": 13})
        self.assertTrue(list(co.warnings(q, dict(joined="now", pulse="old"), lambda _: 4)))

    def test_pause_keeps_the_turn(self):
        self.take("host", "editor")
        self.take("copy", "worker")
        watch = self.start("watch", "host")
        self.assertIn("paused", self.call("pause"))
        self.assertIn("already", self.call("pause"))
        self.assertIn("PAUSED", watch.communicate(timeout=6)[0])
        q = self.data()
        self.assertTrue(co.told(q, q["holder"]))
        self.assertNotIn("told", q["companion"])
        self.assertIn("PAUSED", self.call("check", "host", ok=False))
        self.call("check", "copy", "--worker")
        self.assertIn("PAUSED", self.call("show"))
        self.assertEqual(self.data()["holder"]["name"], "host")
        watch = self.start("watch", "host")
        time.sleep(1.5)
        self.assertIsNone(watch.poll())
        self.call("resume")
        self.assertIn("RESUMED", watch.communicate(timeout=6)[0])
        self.call("check", "host")
        self.assertNotIn("PAUSED", self.call("show").split("#")[0])
        self.call("done", "host")
        self.call("done", "copy")

    def test_pause_without_a_watch(self):
        self.take("host", "editor")
        self.call("pause")
        q = self.data()
        self.assertFalse(co.told(q, q["holder"]))
        self.call("check", "host", ok=False)
        q = self.data()
        self.assertTrue(co.told(q, q["holder"]))
        self.call("done", "host")
        self.assertIsNone(self.data()["holder"])

    def test_pause_holds_the_line(self):
        self.call("pause")
        waiter = self.start("acquire", "next", "5", "test", "2")       # may wait 2 seconds
        time.sleep(3.5)                                                # the pause does not use them up
        self.assertIsNone(waiter.poll())
        self.assertIsNone(self.data()["holder"])
        self.call("join", "hand", "5", "test")
        self.call("take", "hand", ok=False)
        self.call("skip", "next", ok=False)
        self.assertIn("WORKER TURN", self.take("copy", "worker"))      # passes the turns that cannot start
        self.call("done", "copy")
        self.call("resume")
        text = waiter.communicate(timeout=6)[0]
        self.assertEqual([text.count(w) for w in ("Your place is kept", "RESUMED", "YOUR TURN")], [1, 1, 1])
        self.call("done", "next")

    def test_paused_time_does_not_count(self):
        ages = dict(start=30, pause=10)
        q = dict(holder=dict(name="host", since="start", minutes=25, mode="editor"), line=[])
        self.assertIn("over estimate", co.warnings(q, q["holder"], ages.get))
        co.pause(q, "stop", "pause")
        self.assertEqual(co.used(q, q["holder"], ages.get), 20)
        self.assertFalse(list(co.warnings(q, q["holder"], ages.get)))
        co.resume(q, "go", "now", ages.get)
        self.assertEqual(co.used(q, q["holder"], ages.get), 20)
        self.assertNotIn("paused", q)
        self.assertEqual([m["text"] for m in co.inbox(q, "host")], ["stop", "go"])

    def wait_for(self, ready):
        for _ in range(200):
            try:
                if ready(self.data()):
                    return
            except ValueError:
                pass
            time.sleep(.05)
        self.fail("the queue did not get there")

    def test_acquire_and_watch_survive_an_unreadable_queue(self):
        self.take("host", "editor")
        watch = self.start("watch", "host")
        waiter = self.start("acquire", "next", "5", "test", "60")
        self.wait_for(lambda q: q["line"] and q["holder"].get("pulse"))
        queue = self.dir / "queue.json"
        whole = queue.read_text()
        queue.write_text(whole[:200] + whole[:300])
        self.assertIn("restore", self.call("check", "host", ok=False))      # reads for 3 seconds before it gives up
        time.sleep(2)
        self.assertIsNone(watch.poll())
        self.assertIsNone(waiter.poll())
        self.assertIn("Restored", self.call("restore"))
        self.assertEqual(self.data(), json.loads(whole))
        self.assertEqual(len(list(self.dir.glob("queue.damaged-*.json"))), 1)
        self.assertIn("Nothing restored", self.call("restore", ok=False))
        self.call("check", "host")
        time.sleep(2)
        self.call("done", "host")
        self.assertIn("reservation is over", watch.communicate(timeout=6)[0])
        text = waiter.communicate(timeout=6)[0]
        self.assertEqual([text.count(w) for w in ("QUEUE TROUBLE", "The queue works again", "YOUR TURN")], [1, 1, 1])
        self.call("done", "next")

    def test_reattach_keeps_the_place(self):
        self.env["CODEX_THREAD_ID"] = "mine"
        self.take("host", "editor")
        first = self.start("acquire", "first", "5", "test", "60", "--editor")
        self.wait_for(lambda q: len(q["line"]) == 1)
        second = self.start("acquire", "second", "5", "test", "60")
        self.wait_for(lambda q: len(q["line"]) == 2)
        first.kill()
        first.wait()
        self.call("reattach", "host", ok=False)
        self.call("reattach", "nobody", ok=False)
        self.env["CODEX_THREAD_ID"] = "other"
        self.assertIn("another session", self.call("reattach", "first", ok=False))
        self.env["CODEX_THREAD_ID"] = "mine"
        again = self.start("reattach", "first", "60")
        self.assertIn("place 1", again.stdout.readline())
        third = self.start("reattach", "first", "60")                       # the older process ends, the place stays
        self.assertIn("place 1", third.stdout.readline())
        again.communicate(timeout=6)
        self.assertEqual(again.returncode, 1)
        self.assertEqual([e["name"] for e in self.data()["line"]], ["first", "second"])
        self.call("done", "host")
        self.assertIn("YOUR TURN", third.communicate(timeout=6)[0])
        self.assertEqual(self.data()["holder"]["mode"], "editor")
        self.call("done", "first")
        self.assertIn("YOUR TURN", second.communicate(timeout=6)[0])
        self.call("done", "second")


if __name__ == "__main__":
    unittest.main()
