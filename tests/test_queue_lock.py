"""Lock tests: many processes write one temporary queue, never a live one.

The fault behind them: a client that held the lock for more than 30 seconds lost it to a waiting client. Then two clients
wrote one temporary file together, and queue.json held parts of two versions. These tests stall and kill holders. They make
a lock file look old, so no test waits 30 seconds.

To run the same tests against another version of the script, set EDITORQ_UNDER_TEST to the path of its editorq.py.
"""
import collections
import importlib.util
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path

SOURCE = Path(__file__).resolve().parent.parent / "editor-queue"
SCRIPT = Path(os.environ.get("EDITORQ_UNDER_TEST") or SOURCE / "editorq.py").resolve()
FILLER = 400            # makes the file longer than several 8 KB write blocks, like the real one


class OldLock:
    """The first version of the lock and the writer. A client that started before an update still runs them."""

    def __init__(self, new):
        self.path, self.queue, self.load = new.LOCK, new.QUEUE, new.load

    def lock(self):
        for _ in range(100):
            try:
                os.close(os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
                return
            except (FileExistsError, PermissionError):
                try:
                    if time.time() - os.path.getmtime(self.path) > 30:
                        os.remove(self.path)
                except (FileNotFoundError, PermissionError):
                    pass
                time.sleep(0.2)
        raise SystemExit("the queue is locked; try again")

    def unlock(self):
        try:
            os.remove(self.path)
        except FileNotFoundError:
            pass

    def write_json(self, path, data):
        with open(path + ".tmp", "w", encoding="utf-8") as f:
            json.dump(data, f, indent=1)
        for _ in range(50):
            try:
                os.replace(path + ".tmp", path)
                return
            except PermissionError:
                time.sleep(0.05)
        os.replace(path + ".tmp", path)


def module(folder):
    sys.path.insert(0, str(folder))
    spec = importlib.util.spec_from_file_location("editorq", folder / "editorq.py")
    q = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(q)
    assert Path(q.HERE).resolve() == folder.resolve(), "never the live queue"
    return q


def worker(folder, kind, seconds):
    """One client: take the lock, prove that nobody else is inside, add one to a counter in the file."""
    new = module(folder)
    client = OldLock(new) if kind == "old" else new
    inside = folder / "inside"
    report = collections.Counter()
    print("ready", flush=True)
    sys.stdin.readline()
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            client.lock()
            try:
                try:
                    os.close(os.open(inside, os.O_CREAT | os.O_EXCL))
                except FileExistsError:
                    report["two holders"] += 1
                try:
                    data = new.load()
                    data["count"] = data.get("count", 0) + 1
                    data["filler"] = [random.random()] * random.randrange(FILLER, 3 * FILLER)
                    client.write_json(new.QUEUE, data)
                    report["writes"] += 1
                finally:
                    try:
                        os.remove(inside)
                    except OSError:
                        pass
            finally:
                client.unlock()
        except (Exception, SystemExit) as error:
            report["%s: %s" % (type(error).__name__, str(error)[:60])] += 1
        time.sleep(random.random() / 50)
    print(json.dumps(report))


def die(folder, age):
    """A client that is killed with the lock in its hand. `age` is how long ago that was, in seconds."""
    q = module(folder)
    q.lock()
    Path(q.QUEUE + ".dead.tmp").write_text("half a file")
    os.utime(q.LOCK, (time.time() - age,) * 2)
    print("dying", flush=True)
    os._exit(1)


def stall(folder):
    """A living client that stands still for more than 30 seconds in the middle of its write."""
    q = module(folder)
    q.lock()
    data = q.load()
    data.update(count=data["count"] + 1, filler=["stalled"] * 3 * FILLER)
    (folder / "inside").touch()

    def slow_dump(data, f, **kw):
        text = json.dumps(data, **kw)
        f.write(text[:len(text) // 2])
        f.flush()
        os.utime(q.LOCK, (time.time() - 31,) * 2)
        print("stalled", flush=True)
        sys.stdin.readline()
        f.write(text[len(text) // 2:])

    q.json = types.SimpleNamespace(dump=slow_dump, dumps=json.dumps, loads=json.loads, load=json.load)
    q.write_json(q.QUEUE, data)
    (folder / "inside").unlink(missing_ok=True)
    q.unlock()


def hold(folder):
    """A client that holds the lock until it is told to go on."""
    q = module(folder)
    q.lock()
    print("held", flush=True)
    sys.stdin.readline()
    q.unlock()


class LockTests(unittest.TestCase):
    maxDiff = None

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name) / ".editor-queue"
        self.dir.mkdir(parents=True)
        shutil.copy(SCRIPT, self.dir / "editorq.py")
        for helper in ("coordination.py", "project.py"):
            shutil.copy(SCRIPT.with_name(helper), self.dir)
        self.queue = self.dir / "queue.json"
        self.queue.write_text(json.dumps(dict(holder=None, line=[], count=0)))

    def spawn(self, *args):
        return subprocess.Popen([sys.executable, __file__, *map(str, args)], text=True,
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE)

    def crash(self, age):
        self.assertIn("dying", self.spawn("die", self.dir, age).communicate(timeout=60)[0])

    def run_clients(self, kinds, seconds, crashes=0, stalled=None):
        clients = [self.spawn("worker", self.dir, kind, seconds) for kind in kinds]
        for c in clients:
            self.assertEqual(c.stdout.readline().strip(), "ready")
        for c in clients:
            c.stdin.write("go\n")
            c.stdin.flush()
        if stalled:
            time.sleep(seconds / 2)
            stalled.communicate("go on\n", timeout=60)
        for _ in range(crashes):
            time.sleep(seconds / (crashes + 1))
            self.crash(31)
        if crashes:         # the last kill can come after the last write: one more client must clean up after it
            clients.append(self.spawn("worker", self.dir, "new", 0.5))
            clients[-1].stdin.write("go\n")
            clients[-1].stdin.flush()
            self.assertEqual(clients[-1].stdout.readline().strip(), "ready")
        report = collections.Counter()
        for c in clients:
            report.update(json.loads(c.communicate(timeout=120)[0]))
        writes = report.pop("writes", 0)
        try:
            count = json.loads(self.queue.read_bytes())["count"]
        except ValueError as error:
            count = "unreadable file: %s" % error
        self.assertEqual((dict(report), count), ({}, writes + bool(stalled)),
                         "expected no trouble, and every change of every client in the file")
        self.assertGreater(writes, 20)
        self.assertFalse(list(self.dir.glob("queue.json*.tmp")), "temporary files stay behind")

    def test_many_clients_and_killed_holders(self):
        self.run_clients(["new"] * 12, 12, crashes=6)

    def test_a_stalled_holder_keeps_the_lock(self):
        holder = self.spawn("stall", self.dir)
        self.assertEqual(holder.stdout.readline().strip(), "stalled")
        self.run_clients(["new"] * 4, 4, stalled=holder)

    def test_with_clients_that_started_before_the_update(self):
        self.run_clients(["new"] * 6 + ["old"] * 6, 8)

    def test_a_killed_holder_blocks_nobody(self):
        self.crash(0)
        start = time.monotonic()
        self.run_clients(["new"], 1)
        self.assertLess(time.monotonic() - start, 10)

    def test_only_the_owner_releases(self):
        holder = self.spawn("hold", self.dir)
        self.assertEqual(holder.stdout.readline().strip(), "held")
        other = "import sys; sys.path.insert(0, sys.argv[1]); import editorq; editorq.unlock()"
        subprocess.run([sys.executable, "-c", other, str(self.dir)], check=True, timeout=30)
        kept = (self.dir / ".lock").exists()
        holder.communicate("go on\n", timeout=30)
        self.assertTrue(kept, "another process released the lock")
        self.assertFalse((self.dir / ".lock").exists())


if __name__ == "__main__":
    if sys.argv[1:2] == ["worker"]:
        worker(Path(sys.argv[2]), sys.argv[3], float(sys.argv[4]))
    elif sys.argv[1:2] == ["die"]:
        die(Path(sys.argv[2]), float(sys.argv[3]))
    elif sys.argv[1:2] == ["stall"]:
        stall(Path(sys.argv[2]))
    elif sys.argv[1:2] == ["hold"]:
        hold(Path(sys.argv[2]))
    else:
        unittest.main()
