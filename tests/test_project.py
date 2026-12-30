"""Engine detection, the installer and Git worktrees. Each test uses its own temporary project."""
import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "editor-queue"))
import install
import project

MARKERS = {
    "unity": ("ProjectSettings/ProjectVersion.txt", ""), "unreal": ("Shooter.uproject", "{}"),
    "godot": ("project.godot", ""), "gamemaker": ("Game.yyp", ""), "defold": ("game.project", ""),
    "cocos": ("package.json", '{"creator": {"version": "3.8.0"}}'), "o3de": ("project.json", '{"project_name": "A"}'),
    "cryengine": ("Game.cryproject", ""), "flax": ("Game.flaxproj", ""), "stride": ("Game/Game.sdpkg", ""),
    "rpgmaker": ("game.rmmzproject", ""), "roblox": ("default.project.json", "{}"), "custom": ("package.json", "{}"),
}


class ProjectTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def game(self, engine, name=None):
        folder = self.root / (name or engine)
        path, text = MARKERS[engine]
        (folder / path).parent.mkdir(parents=True, exist_ok=True)
        (folder / path).write_text(text)
        return folder

    def install(self, *args, **kw):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            install.install(*args, **kw)
        return out.getvalue()

    def queue(self, folder, *args, ok=True):
        r = subprocess.run([sys.executable, str(folder / ".editor-queue/editorq.py"), *args],
                           capture_output=True, text=True, timeout=20)
        self.assertEqual(r.returncode == 0, ok, (r.stdout, r.stderr))
        return r.stdout + r.stderr

    def git(self, folder, *args):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "protocol.file.allow=always",
                        *args], cwd=folder, check=True, capture_output=True)

    def test_every_engine(self):
        self.assertEqual(set(MARKERS), set(project.ENGINES))
        for engine, words in project.ENGINES.items():
            with self.subTest(engine):
                folder = self.game(engine)
                self.assertEqual(project.detect(folder), engine)
                self.install(folder, with_rules=True)
                self.assertIn(words["label"], self.queue(folder, "engine"))
                self.assertIn(words["editor"], (folder / "CLAUDE.md").read_text())
                turn = self.queue(folder, "acquire", "copy", "5", "tests on a copy", "2", "--worker")
                self.assertIn(words["editor"], turn)
                self.assertIn(words["shared"][0], turn)
                self.queue(folder, "done", "copy")

    def test_update_keeps_settings_and_state(self):
        folder = self.game("godot")
        guide = folder / "AGENTS.md"
        guide.write_bytes(b"# Mine\r\n\r\nKeep this.\r\n")
        self.install(folder, with_rules=True)
        self.assertFalse((folder / "CLAUDE.md").exists())
        config = folder / ".editor-queue/config.json"
        config.write_text(json.dumps(dict(engine="godot", editor="Godot 4 on the lab PC", shared=["scenes"])))
        self.queue(folder, "join", "first", "5", "test")
        self.install(folder, with_rules=True)
        self.assertIn("first", self.queue(folder, "show"))
        text = guide.read_bytes()
        self.assertTrue(text.startswith(b"# Mine\r\n\r\nKeep this.\r\n"))
        self.assertEqual(text.count(b"editor-queue:start"), 1)
        self.assertIn(b"Godot 4 on the lab PC", text)
        self.assertEqual(text.count(b"\n"), text.count(b"\r\n"))

    def test_bad_config_stops(self):
        folder = self.game("unity")
        self.install(folder)
        for text in ("{", '{"engine": "nope"}'):
            (folder / ".editor-queue/config.json").write_text(text)
            self.queue(folder, "show", ok=False)

    def test_worktree_uses_the_main_line(self):
        repo = self.root / "repo"
        folder = self.game("unity", "repo/games/one")        # a project below the top of its repository
        self.install(folder)
        self.git(repo, "init", "-q")
        self.git(repo, "add", ".")
        self.git(repo, "commit", "-qm", "start")
        self.git(repo, "worktree", "add", "-q", str(self.root / "other"))
        self.queue(self.root / "other/games/one", "join", "from worktree", "5", "test")
        self.assertIn("from worktree", self.queue(folder, "show"))
        self.assertFalse((self.root / "other/games/one/.editor-queue/queue.json").exists())

    def test_submodule_is_its_own_project(self):
        folder = self.game("unity", "game")
        self.install(folder)
        self.git(folder, "init", "-q")
        self.git(folder, "add", ".")
        self.git(folder, "commit", "-qm", "start")
        outer = self.root / "outer"
        outer.mkdir()
        self.git(outer, "init", "-q")
        self.git(outer, "submodule", "add", "-q", str(folder), "game")
        self.queue(outer / "game", "join", "inside", "5", "test")
        self.assertTrue((outer / "game/.editor-queue/queue.json").exists())


if __name__ == "__main__":
    unittest.main()
