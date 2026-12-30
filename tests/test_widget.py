"""Window tests (Windows only). No window is shown."""
import runpy
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch

if sys.platform != "win32":
    raise unittest.SkipTest("The window runs on Windows only")

SOURCE = Path(__file__).resolve().parent.parent / "editor-queue"
sys.path.insert(0, str(SOURCE))
with patch.object(sys, "argv", ["queue_widget.pyw"]):
    widget = runpy.run_path(str(SOURCE / "queue_widget.pyw"))
App = widget["App"]
view = widget["coordination_view"]


def sample():
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    old = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time()-7200))
    def message(sender, target, text, at=now):
        return dict(sender=sender, target=target, text=text, at=at)
    return dict(holder=dict(name="Host", what="scene=Harbor", mode="editor", minutes=4,
                            since=now, offer="Harbor screenshots"),
                line=[dict(name="Guest", what="scene=Harbor", mode="editor", minutes=5, joined=now)],
                messages=[message("Guest", "Host", "Request for menu capture"),
                          message("Host", "Guest", "I'll take one"),
                          message("Host", "*", "Ready"),
                          message("Host", "Third", "Possible overlap on Menu.cs"),
                          message("Third", "Host", "Any logs?"),
                          message("Host", "Third", "Old reply", old)],
                intentions={"Guest": dict(until=time.time()+600, area="Menu", files={"Menu.cs": None})})


class WidgetTests(unittest.TestCase):
    def test_evidence(self):
        q = sample()
        v = view(q)
        self.assertFalse(v["live"])
        self.assertEqual(v["tests"] + v["batches"], 0)
        self.assertEqual(len(v["hints"]), 1)
        self.assertEqual(len(v["offers"]), 1)
        self.assertEqual(len(v["exchanges"]), 1)
        self.assertEqual(len(v["direct"]), 1)
        self.assertIn("Third → Host", v["direct"][0])
        self.assertEqual((v["requests"], v["announcements"], v["alerts"]), (1, 1, 1))
        self.assertEqual(len(v["history"]), 6)
        self.assertFalse(view(dict(holder=None, line=[]))["hints"])

    def test_hidden_window(self):
        with patch.object(App, "place", lambda a: a.root.withdraw()), \
             patch.object(App, "poll", lambda a: None), \
             patch.object(App, "show_in_taskbar", lambda a: None), \
             patch.object(widget["Sessions"], "run", lambda s: None), \
             patch.object(widget["tk"], "Toplevel", HiddenWindow):
            app = App()
            self.addCleanup(app.root.destroy)
            app.data = sample()
            app.rebuild()
            app.update_clock()
            app.open_activity()
            app.root.update_idletasks()
            content = app.activity_text.get("1.0", "end")
            for word in ["Possible shared test", "Menu.cs", "Harbor screenshots", "↔", "Old reply"]:
                self.assertIn(word, content)
            self.assertIn("Possible shared test", app.tip_text(app.data["holder"], "now"))
            self.assertEqual(str(app.activity_text["state"]), "disabled")
            co = widget["co"]
            now = app.data["holder"]["since"]
            co.report_shared(app.data, ["shared", "Host", "batch", "Menu files", "Guest"], None, now, str)
            app.rebuild()
            content = app.activity_text.get("1.0", "end")
            self.assertIn("In progress  ·  Combined changes  ·  Host + Guest", content)
            self.assertNotIn("Possible shared test", content)
            co.close_shared(app.data, app.data["holder"], "Completed", "One refresh", now)
            app.rebuild()
            self.assertIn("Completed  ·  One refresh", app.activity_text.get("1.0", "end"))
            self.assertEqual(app.activity["batches"], 1)
            app.data["shared_history"][0]["status"] = "Cancelled"
            self.assertEqual(view(app.data)["batches"], 0)
            app.data = dict(holder=None, line=[])
            app.rebuild()
            self.assertIn("No open offers", app.activity_text.get("1.0", "end"))
            app.panel.destroy()
            app.open_activity()
            app.rebuild()

    def test_pause(self):
        with patch.object(App, "place", lambda a: a.root.withdraw()), \
             patch.object(App, "poll", lambda a: None), \
             patch.object(App, "show_in_taskbar", lambda a: None), \
             patch.object(widget["Sessions"], "run", lambda s: None):
            app = App()
            self.addCleanup(app.root.destroy)
            co, q = widget["co"], sample()
            for m in q["messages"]:
                m["id"] = 0
            app.data = q
            app.rebuild()
            self.assertIsNone(app.pause_state())
            self.assertEqual(app.pause_word["text"], "Pause")
            co.pause(q, "stop", q["holder"]["since"])
            self.assertEqual(app.pause_state(), [0, "Host", "waiting"])
            q["paused"]["at"] = "2020-01-01 00:00:00"
            self.assertEqual(app.pause_state()[2], "unseen")
            q["holder"]["told"] = q["paused"]["at"]
            app.rebuild()
            app.update_clock()
            self.assertEqual(app.pause_state()[2], "told")
            self.assertEqual((app.pause_word["text"], app.clock[2]["text"]), ("Resume", "Paused"))
            self.assertEqual(len(view(q)["direct"]), 1)         # the pause note is not a message between sessions
            sent = []
            app.run_queue, app.read_queue = lambda c: sent.append(c), lambda: None
            app.pause_click()
            q.pop("paused")
            app.pause_click()
            self.assertEqual(sent, ["resume", "pause"])
            q["holder"] = None
            app.data = q
            q["paused"] = dict(at=time.strftime("%Y-%m-%d %H:%M:%S"), seq=0)
            app.rebuild()
            self.assertEqual(app.pause_state(), [0, "", ""])


class HiddenWindow(widget["tk"].Toplevel):
    def __init__(self, parent):
        super().__init__(parent)
        self.withdraw()


if __name__ == "__main__":
    unittest.main()
