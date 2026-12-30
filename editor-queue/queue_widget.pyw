"""The editor queue window: a small desktop window that shows who holds the game editor and which sessions wait.

It reads queue.json beside this file every 2 seconds and never writes it. Turns go through editorq.py. The Pause
button runs `editorq.py pause` and `resume`: all sessions stay out of the editor, and keep their turns and places. The
Nudge button runs `editorq.py nudge`, and the holder's background `editorq.py watch` hands the note to that session. Under the holder's name is its own plain line (`editorq.py doing`). Click Coordination for offers,
suggestions, file intentions and recent queue messages.

Below the queue are Continuing and Done: this project's Claude Code sessions that are not in the queue. They come from
the Claude desktop app's session records (%APPDATA%/Claude/claude-code-sessions) and the session logs
(~/.claude/projects) on this computer. The window only reads them, and sends nothing anywhere. These files are not a
public interface, so an app update can change them. Then the two lists stay empty and the queue still works.
Set "sessions": false in config.json to turn the lists off.
    needs you (amber bell)   the turn ended with a question for you, or a step waits for you in the app
    stopped (red !)          an error, or no sign of life in the middle of a turn (a restart, a stop)
    working (green dot)      a turn runs now
    job running (green ring) the turn ended, but a background job it started still runs
    done (check)             the turn ended with nothing for you and no job running

    pythonw .editor-queue/queue_widget.pyw            (no console window)
    pythonw .editor-queue/queue_widget.pyw <path to queue.json>

Drag the top bar to move it. The pin keeps it on top of other windows. Hover a name to see the full name and the work.
The place and the pin are kept in %APPDATA%/EditorQueueWindow. Windows only. Python 3.9 or newer, standard library only.
"""
import calendar
import ctypes
import ctypes.wintypes
import hashlib
import json
import msvcrt
import os
import re
import subprocess
import sys
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
import webbrowser

import coordination as co
from project import EDITOR, ENGINE, HERE, MADE_BY, MADE_BY_LINK, NAME, ROOT

QUEUE = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "queue.json")
NUDGE = os.path.join(os.path.dirname(os.path.abspath(QUEUE)), "nudge.json")
EDITORQ = os.path.join(os.path.dirname(os.path.abspath(QUEUE)), "editorq.py")
NOT_SEEN_S = 15       # a watch hands a nudge on within about a second; no hand-on after this = the holder runs no watch
WINDOW = hashlib.sha256(os.path.normcase(os.path.abspath(QUEUE)).encode()).hexdigest()[:12]     # one window a project
PREFS = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "EditorQueueWindow", WINDOW + ".json")
POLL_MS = 2000
MAX_ROWS = 12
WIDTH = 320           # pixels at 100 % display scale

BORDER = "#34342f"
BG = "#1e1e1c"
BAR_BG = "#191917"
HOVER = "#262624"
TRACK = "#2c2c2a"
TEXT = "#e8e6df"
SECOND = "#b4b2a9"
MUTED = "#888780"
GREEN = "#1D9E75"
GREEN_BG = "#0f3d2e"
GREEN_TEXT = "#9FE1CB"
AMBER = "#EF9F27"
AMBER_BG = "#412402"
AMBER_TEXT = "#FAC775"
RED = "#E24B4A"
RED_TEXT = "#F09595"

ICON_LIST, ICON_PIN, ICON_UNPIN, ICON_CLOSE = "", "", "", ""
ICON_BELL, ICON_STOP, ICON_DOT, ICON_RING, ICON_CHECK = "", "", "", "", ""
ICON_PAUSE, ICON_PLAY = "\ue769", "\ue768"
ICON_OPEN, ICON_SHUT = "", ""    # chevron down (list open), chevron right (list shut)
ICON_GO = ""                           # open in window: show this session in the Claude app
SID_LINKS = (   # a session's id, the app it is in, and that app's own link to it (Windows hands the link over; no mouse)
    (re.compile(r"^local_[0-9a-f-]{36}$"), "Claude", "claude://claude.ai/epitaxy/%s"),
    (re.compile(r"^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$"), "Codex", "codex://threads/%s"),
)

# ---- the sessions (Continuing and Done) ----
RECORDS = os.path.join(os.environ.get("APPDATA") or "", "Claude", "claude-code-sessions")
PROJECTS = os.path.join(os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".claude"),
                        "projects")
REPO = os.path.normcase(str(ROOT))
KEEP_H = 24           # a session with no activity for a day leaves the window
DONE_H = 8            # a done session stays in Done this long
JOB_H = 3             # a background job older than this counts as gone (a restart kills jobs without an end note)
STALL_MIN = 20        # in the middle of a turn with no sign of life this long = stopped
WAIT_TOOL_MIN = 12    # a step with no result this long (tools stop at 10 min) = it waits for an approval in the app
WAIT_TOOLS = ("Bash", "PowerShell", "Edit", "Write", "Read", "NotebookEdit", "WebFetch")
ASK_TOOLS = ("AskUserQuestion", "ExitPlanMode")
WRAP_UP = "mcp__ccd_turn__wrap_up"   # its "ask" is the question in the app's next-step box. The app copies it to the
# record's turnWrapUp.needsUser only when the session marks it "blocked", and keeps it there until your next
# message. A question that "can wait" is never stored: it counts until you open that session (lastFocusedAt).
# The app's own summary status "blocked" is not used: it also marks finished reports.
MAX_CONT, MAX_DONE = 8, 5
SCAN_S = 3
TAIL = 2 * 1024 * 1024    # a log is first read from its last 2 MB, then only what is added
LAUNCH = re.compile(r"(?:running in background with ID: |moved to the background \(ID: )([A-Za-z0-9_-]+)")
CLOSE = re.compile(r"<task-id>([A-Za-z0-9_-]+)</task-id>")
LOOK = {   # state: (icon, icon colour, word, word colour)
    "needs": (ICON_BELL, AMBER, "needs you", AMBER_TEXT),
    "stopped": (ICON_STOP, RED, "stopped", RED_TEXT),
    "working": (ICON_DOT, GREEN, "working", MUTED),
    "job": (ICON_RING, GREEN, "job running", MUTED),
    "done": (ICON_CHECK, GREEN, "", MUTED),
}
ORDER = {"needs": 0, "stopped": 1, "working": 2, "job": 3}


def dpi_aware():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def one_instance():
    """True when no other queue window runs (a second start only closes itself)."""
    try:
        ctypes.windll.kernel32.CreateMutexW(None, False, "EditorQueueWindow-" + WINDOW)
        return ctypes.windll.kernel32.GetLastError() != 183      # ERROR_ALREADY_EXISTS
    except Exception:
        return True


def mins_since(t):
    try:
        return (time.time() - time.mktime(time.strptime(t, "%Y-%m-%d %H:%M:%S"))) / 60.0
    except Exception:
        return 0.0


def load_prefs():
    try:
        with open(PREFS, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_prefs(p):
    try:
        os.makedirs(os.path.dirname(PREFS), exist_ok=True)
        with open(PREFS, "w", encoding="utf-8") as f:
            json.dump(p, f)
    except Exception:
        pass


def elide(text, font, px):
    if font.measure(text) <= px:
        return text
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if font.measure(text[:mid].rstrip() + "…") <= px:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo].rstrip() + "…"


def read_shared(path, start=0, size=None):
    """Read bytes with every share flag set, so the app can still rename, replace or append the file while we read."""
    k32 = ctypes.windll.kernel32
    k32.CreateFileW.restype = ctypes.c_void_p
    k32.CreateFileW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32,
                                ctypes.c_uint32, ctypes.c_void_p]
    h = k32.CreateFileW(path, 0x80000000, 7, None, 3, 0, None)    # GENERIC_READ, share read+write+delete, OPEN_EXISTING
    if h is None or h == ctypes.c_void_p(-1).value:
        raise OSError("cannot open " + path)
    with os.fdopen(msvcrt.open_osfhandle(h, os.O_RDONLY | os.O_BINARY), "rb") as f:
        if start:
            f.seek(start)
        return f.read() if size is None else f.read(size)


def parse_ts(t):
    """'2026-11-07T01:12:37.123Z' -> epoch seconds (0 when absent)."""
    try:
        return calendar.timegm(time.strptime(t[:19], "%Y-%m-%dT%H:%M:%S"))
    except Exception:
        return 0


def hhmm(epoch):
    return time.strftime("%H:%M", time.localtime(epoch)) if epoch else "?"


class Transcript:
    """What a session's log says: is a turn running, which step waits, which background jobs still run."""

    def __init__(self, path):
        self.path, self.offset, self.rest, self.skip_first = path, None, b"", False
        self.ended, self.tool, self.tool_since, self.jobs, self.mtime = True, None, 0, {}, 0
        self.ask, self.blocked = None, False    # the question in this turn's wrap-up box (the app's next-step box)

    def update(self):
        st = os.stat(self.path)
        if self.offset is None or st.st_size < self.offset:
            self.offset = max(0, st.st_size - TAIL)
            self.rest, self.skip_first, self.jobs, self.ask, self.blocked = b"", self.offset > 0, {}, None, False
        self.mtime = st.st_mtime
        if st.st_size == self.offset:
            return
        data = self.rest + read_shared(self.path, self.offset, st.st_size - self.offset)
        self.offset = st.st_size
        lines = data.split(b"\n")
        self.rest = lines.pop()                 # an unfinished last line waits for the next read
        if self.skip_first and lines:
            lines.pop(0)                        # the first line of a tail read is cut
            self.skip_first = False
        for raw in lines:
            self.take_line(raw.decode("utf-8", "replace"))

    def take_line(self, line):
        try:
            e = json.loads(line)
        except Exception:
            return
        if not isinstance(e, dict) or e.get("isSidechain"):
            return
        kind, ts = e.get("type"), parse_ts(e.get("timestamp")) or self.mtime
        for m in CLOSE.finditer(line):
            self.jobs.pop(m.group(1), None)
        msg = e.get("message") if isinstance(e.get("message"), dict) else {}
        blocks = msg.get("content") if isinstance(msg.get("content"), list) else []
        if kind == "user":
            for m in LAUNCH.finditer(line):
                self.jobs.setdefault(m.group(1), ts)
            self.ended, self.tool = False, None
            if not isinstance(msg.get("content"), list) or any(
                    not (isinstance(b, dict) and b.get("type") == "tool_result") for b in blocks):
                self.ask, self.blocked = None, False    # a new prompt (not a step's result): the question is answered
        elif kind == "assistant":
            stop = msg.get("stop_reason")
            if stop in ("end_turn", "stop_sequence", "max_tokens"):
                self.ended, self.tool = True, None
            else:
                self.ended = False
                for b in blocks:
                    if isinstance(b, dict) and b.get("type") == "tool_use":
                        self.tool, self.tool_since = b.get("name"), ts
                        if b.get("name") == WRAP_UP:
                            inp = b.get("input") if isinstance(b.get("input"), dict) else {}
                            self.ask = " ".join(str(inp.get("ask") or "").split()) or None
                            self.blocked = bool(inp.get("blocked"))

    def open_jobs(self, now):
        return sorted(t for t in self.jobs.values() if now - t < JOB_H * 3600)


class Sessions:
    """Scans the app's session records every few seconds in its own thread; `rows` is the latest result."""

    FIELDS = ("sessionId", "cliSessionId", "lastAssistantCliSessionId", "cwd", "originCwd", "title", "isArchived",
              "lastActivityAt", "lastTurnEdgeAt", "turnWrapUp", "lastTurnReport", "error", "errorAt",
              "interruptedAwaitingPerson", "lastFocusedAt")

    def __init__(self):
        self.recs, self.logs, self.paths, self.rows = {}, {}, {}, []

    def run(self):
        while True:
            try:
                self.rows = self.scan()
            except Exception:
                pass
            time.sleep(SCAN_S)

    def records(self, now):
        try:
            accounts = [os.path.join(RECORDS, a, o) for a in os.listdir(RECORDS)
                        for o in os.listdir(os.path.join(RECORDS, a)) if os.path.isdir(os.path.join(RECORDS, a, o))]
        except OSError:
            return
        for folder in accounts:
            for d in os.scandir(folder):
                if not (d.name.startswith("local_") and d.name.endswith(".json")):
                    continue
                try:
                    mt = d.stat().st_mtime
                except OSError:
                    continue
                if now - mt > KEEP_H * 3600:
                    continue
                old = self.recs.get(d.path)
                if not old or old[0] != mt:
                    try:
                        rec = json.loads(read_shared(d.path).decode("utf-8"))
                        self.recs[d.path] = (mt, {k: rec.get(k) for k in self.FIELDS})
                    except Exception:
                        if not old:
                            continue
                yield self.recs[d.path][1]

    def log_for(self, rec):
        best = None
        for cid in {rec.get("lastAssistantCliSessionId"), rec.get("cliSessionId")} - {None}:
            if cid not in self.paths:
                self.paths[cid] = None
                try:
                    for p in os.listdir(PROJECTS):
                        f = os.path.join(PROJECTS, p, cid + ".jsonl")
                        if os.path.exists(f):
                            self.paths[cid] = f
                            break
                except OSError:
                    pass
            f = self.paths[cid]
            if f and os.path.exists(f) and (not best or os.path.getmtime(f) > os.path.getmtime(best)):
                best = f
        if not best:
            return None
        if best not in self.logs:
            self.logs[best] = Transcript(best)
        tr = self.logs[best]
        tr.update()
        return tr

    def scan(self):
        now, rows = time.time(), []
        for rec in self.records(now):
            cwd = os.path.normcase(rec.get("cwd") or rec.get("originCwd") or "")
            if rec.get("isArchived") or not (cwd + os.sep).startswith(REPO + os.sep) or not rec.get("title"):
                continue
            act = (rec.get("lastActivityAt") or 0) / 1000.0
            if now - act > KEEP_H * 3600:
                continue
            try:
                tr = self.log_for(rec)
            except Exception:
                tr = None
            state, detail = self.classify(rec, tr, now)
            if state == "done" and now - act > DONE_H * 3600:
                continue
            rows.append(dict(title=rec["title"], state=state, detail=detail, act=act, sid=rec.get("sessionId") or ""))
        rows.sort(key=lambda r: -r["act"])
        return rows

    @staticmethod
    def classify(rec, tr, now):
        tw = rec.get("turnWrapUp") if isinstance(rec.get("turnWrapUp"), dict) else None
        report = (tw or {}).get("description") or (rec.get("lastTurnReport") if isinstance(rec.get("lastTurnReport"), str)
                                                   else "") or ""
        err, err_at, edge = rec.get("error"), rec.get("errorAt") or 0, rec.get("lastTurnEdgeAt") or 0
        try:
            if err and float(err_at) >= float(edge):
                return "stopped", "Stopped with an error:\n%s" % str(err)[:300]
        except (TypeError, ValueError):
            pass
        if rec.get("interruptedAwaitingPerson"):
            return "needs", "It was stopped and waits for you."
        if tw and tw.get("needsUser"):
            return "needs", "It asks you:\n%s" % tw["needsUser"]
        if tr and not tr.ended:
            if tr.tool in ASK_TOOLS:
                return "needs", "It asks you a question in the app."
            if tr.tool in WAIT_TOOLS and now - tr.tool_since > WAIT_TOOL_MIN * 60 and now - tr.mtime > WAIT_TOOL_MIN * 60:
                return "needs", "A step (%s) has waited since %s: maybe for your approval in the app." % (
                    tr.tool, hhmm(tr.tool_since))
            if now - tr.mtime > STALL_MIN * 60 and not tr.open_jobs(now):
                return "stopped", "No sign of life since %s in the middle of a turn (a restart or a stop?)." % hhmm(tr.mtime)
            return "working", "A turn runs now."
        if tr and tr.ask:
            if tr.blocked:
                return "needs", "It asks you:\n%s" % tr.ask
            try:
                seen = float(rec.get("lastFocusedAt") or 0) >= float(edge)
            except (TypeError, ValueError):
                seen = False
            if not seen:
                return "needs", "It asks you (not opened since):\n%s" % tr.ask
            report = "%s\nIts question can wait: %s" % (report or "Its last turn ended.", tr.ask)
        if tr and tr.open_jobs(now):
            return "job", "Its turn ended, but a background job it started at %s still runs." % hhmm(tr.open_jobs(now)[0])
        return "done", report or "Its last turn ended with nothing for you."


def work_area(x, y):
    """(left, top, right, bottom) of the work area of the monitor under the point (no taskbar), or None."""
    class MonitorInfo(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.wintypes.DWORD), ("rcMonitor", ctypes.wintypes.RECT),
                    ("rcWork", ctypes.wintypes.RECT), ("dwFlags", ctypes.wintypes.DWORD)]
    try:
        u32 = ctypes.windll.user32
        u32.MonitorFromPoint.restype = ctypes.c_void_p
        u32.MonitorFromPoint.argtypes = [ctypes.wintypes.POINT, ctypes.c_uint32]
        u32.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.POINTER(MonitorInfo)]
        mon = u32.MonitorFromPoint(ctypes.wintypes.POINT(int(x), int(y)), 2)      # MONITOR_DEFAULTTONEAREST
        mi = MonitorInfo()
        mi.cbSize = ctypes.sizeof(MonitorInfo)
        if mon and u32.GetMonitorInfoW(mon, ctypes.byref(mi)):
            r = mi.rcWork
            return r.left, r.top, r.right, r.bottom
    except Exception:
        pass
    return None


class Tip:
    """The full name and the work of a session, shown when the pointer rests on its row.

    Windows can lose the Leave event, so a note does not trust it alone: while it is open it checks the pointer 5 times
    a second and closes when the pointer is off its row. It opens only while the pointer is still on the row, one note
    at a time, beside the pointer on the pointer's own monitor."""

    CHECK_MS = 200

    def __init__(self, app, widgets, text):
        self.app, self.text, self.widgets = app, text, tuple(w for w in widgets if w)
        self.win = self.job = self.watch = None
        app.tips.append(self)                   # a redraw closes every open note (its row is gone)
        for w in self.widgets:
            w.bind("<Enter>", self.enter, add="+")
            w.bind("<Leave>", self.leave, add="+")

    def enter(self, _e):
        self.cancel()
        self.job = self.app.root.after(450, self.show)

    def leave(self, _e=None):
        self.cancel()
        if self.watch:
            self.app.root.after_cancel(self.watch)
            self.watch = None
        if self.win:
            try:
                self.win.destroy()
            except tk.TclError:
                pass
            self.win = None

    def cancel(self):
        if self.job:
            self.app.root.after_cancel(self.job)
            self.job = None

    def over(self):
        """True while the pointer is on one of this note's widgets (by their place on screen, not by events) and not
        on a smaller widget inside it with a note of its own (the open icon, the bell, the Nudge button)."""
        try:
            px, py = self.app.pointer()
            best = None
            for t in self.app.tips:
                for w in t.widgets:
                    if w.winfo_exists() and w.winfo_ismapped():
                        x, y, ww, hh = w.winfo_rootx(), w.winfo_rooty(), w.winfo_width(), w.winfo_height()
                        if x <= px < x + ww and y <= py < y + hh and (best is None or ww * hh < best[0]):
                            best = (ww * hh, t)
            return best is not None and best[1] is self
        except tk.TclError:
            return False

    def check(self):
        self.watch = None
        if not self.win:
            return
        if not self.over():
            self.leave()                        # the pointer left, and its Leave event was lost
            return
        self.watch = self.app.root.after(self.CHECK_MS, self.check)

    def show(self):
        self.job = None
        if not self.over():
            return
        for t in self.app.tips:                 # one note at a time
            if t is not self and (t.win or t.job):
                t.leave()
        self.leave()                            # never a second window over a lost one
        a = self.app
        text = self.text() if callable(self.text) else self.text
        self.win = tk.Toplevel(a.root)
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True)
        self.win.configure(bg=BORDER)
        tk.Label(self.win, text=text, bg=TRACK, fg=TEXT, font=a.f_small, justify="left",
                 wraplength=a.px(340), padx=a.px(8), pady=a.px(6)).pack(padx=1, pady=1)
        self.win.update_idletasks()
        w, h = self.win.winfo_reqwidth(), self.win.winfo_reqheight()
        px, py = a.pointer()
        left, top, right, bottom = work_area(px, py) or (0, 0, a.root.winfo_screenwidth(), a.root.winfo_screenheight())
        x = max(left, min(px + a.px(12), right - w - 4))
        y = py + a.px(16) if py + a.px(16) + h < bottom else py - h - a.px(8)
        self.win.geometry("+%d+%d" % (x, max(top, y)))
        self.watch = a.root.after(self.CHECK_MS, self.check)


def coordination_view(q):
    """Summarize only observable queue activity. Message names can change between turns."""
    hints = list(co.advisories(q))
    offers = [(h["name"], h["offer"]) for h in co.active(q) if h.get("offer")]
    history = list(reversed(q.get("messages", [])))
    pairs = {}
    requests = announcements = alerts = 0
    for m in history:
        if not 0 <= mins_since(m["at"]) < 60:
            continue
        a, b = m["sender"], m["target"]
        if a == co.OWNER:                       # a pause or resume note is not coordination between sessions
            continue
        if b == "*":
            announcements += 1
        elif m["text"].startswith("Possible overlap on "):
            alerts += 1
        elif a != b:
            requests += int(m["text"].startswith("Request for "))
            pairs.setdefault(tuple(sorted((a, b))), []).append(m)
    exchanges = []
    direct = []
    for messages in pairs.values():
        latest = messages[0]
        both = len({m["sender"] for m in messages}) == 2
        arrow = " ↔ " if both else " → "
        label = latest["sender"] + arrow + latest["target"]
        (exchanges if both else direct).append(
            "%s   %s   (%d)" % (latest["at"][11:16], label, len(messages)))
    live = [h["shared"] for h in co.active(q) if h.get("shared")]
    recent = [item for item in reversed(q.get("shared_history", []))
              if 0 <= mins_since(item["ended"]) < 24 * 60]
    completed = [r["kind"] for r in recent if r["status"] == "Completed"]
    return dict(live=live, recent=recent, tests=completed.count("test"), batches=completed.count("batch"),
                hints=hints, offers=offers, exchanges=exchanges, direct=direct,
                requests=requests, announcements=announcements, alerts=alerts,
                files=list(co.intentions(q)), history=history)



class App:
    def __init__(self):
        self.root = r = tk.Tk()
        self.s = r.winfo_fpixels("1i") / 96.0
        self.W = self.px(WIDTH)
        r.title("Editor queue  ·  " + NAME)
        r.overrideredirect(True)
        r.configure(bg=BORDER)
        self.prefs = load_prefs()
        self.topmost = self.prefs.get("topmost", True)
        r.attributes("-topmost", self.topmost)

        self.f_body = tkfont.Font(family="Segoe UI", size=10)
        self.f_bold = tkfont.Font(family="Segoe UI Semibold", size=10)
        self.f_small = tkfont.Font(family="Segoe UI", size=8)
        self.f_icon = tkfont.Font(family="Segoe MDL2 Assets", size=8)
        self.f_dot = tkfont.Font(family="Segoe MDL2 Assets", size=6)
        self.f_head = tkfont.Font(family="Segoe UI Semibold", size=8)
        self.data = self.error = None
        self.f_caret = tkfont.Font(family="Segoe MDL2 Assets", size=7)
        self.tips = []

        self.inner = tk.Frame(r, bg=BG)
        self.inner.pack(fill="both", expand=True, padx=1, pady=1)
        self.build_title_bar()
        self.body = tk.Frame(self.inner, bg=BG)
        self.body.pack(fill="x")

        self.sig = None
        self.panel = None
        self.clock = None          # (bar canvas, minutes label, pill label) of the holder, updated every poll
        self.nudge, self.nudge_note, self.nbtn, self.nhover = None, None, None, False
        self.sessions, self.srows = Sessions(), []
        if ENGINE["sessions"]:
            threading.Thread(target=self.sessions.run, daemon=True).start()
        self.place()
        r.after(20, self.show_in_taskbar)
        self.poll()

    def px(self, n):
        return int(round(n * self.s))

    def pointer(self):
        """Where the pointer is now, in the same screen units as winfo_rootx (it reads, never moves, the mouse)."""
        return self.root.winfo_pointerxy()

    # ---- the window ----

    def build_title_bar(self):
        bar = tk.Frame(self.inner, bg=BAR_BG)
        bar.pack(fill="x")
        icon = tk.Label(bar, text=ICON_LIST, font=self.f_icon, bg=BAR_BG, fg=MUTED, padx=self.px(4))
        icon.pack(side="left", padx=(self.px(6), 0), pady=self.px(5))
        close = tk.Label(bar, text=ICON_CLOSE, font=self.f_icon, bg=BAR_BG, fg=MUTED, padx=self.px(8), cursor="hand2")
        close.pack(side="right", fill="y")
        self.pin = tk.Label(bar, font=self.f_icon, bg=BAR_BG, padx=self.px(6), cursor="hand2")
        self.pin.pack(side="right", fill="y")
        self.pause_error = None
        self.pause_btn = tk.Frame(bar, bg=BAR_BG, cursor="hand2")
        self.pause_btn.pack(side="right", fill="y", padx=(0, self.px(4)))
        self.pause_icon = tk.Label(self.pause_btn, font=self.f_icon, bg=BAR_BG, cursor="hand2")
        self.pause_icon.pack(side="left")
        self.pause_word = tk.Label(self.pause_btn, font=self.f_small, bg=BAR_BG, padx=self.px(3), cursor="hand2")
        self.pause_word.pack(side="left")
        for w in (self.pause_btn, self.pause_icon, self.pause_word):
            w.bind("<Button-1>", self.pause_click)
            w.bind("<Enter>", lambda _e: self.paint_pause(True))
            w.bind("<Leave>", lambda _e: self.paint_pause())
        self.pause_tip = Tip(self, (self.pause_btn, self.pause_icon, self.pause_word), self.pause_text)
        self.paint_pause()
        self.paint_pin()
        room = self.W - self.px(165)
        title = tk.Label(bar, text=elide("Editor queue  ·  " + NAME, self.f_small, room), font=self.f_small, bg=BAR_BG,
                         fg=MUTED)
        title.pack(side="left")
        close.bind("<Button-1>", lambda _e: self.quit())
        self.pin.bind("<Button-1>", lambda _e: self.toggle_pin())
        for w, hot in ((close, TEXT), (self.pin, TEXT)):
            w.bind("<Enter>", lambda _e, w=w, hot=hot: w.configure(fg=hot))
            w.bind("<Leave>", lambda _e, w=w: w.configure(fg=MUTED if w is close else self.pin_colour()))
        for w in (bar, icon, title):
            w.bind("<ButtonPress-1>", self.drag_start)
            w.bind("<B1-Motion>", self.drag_move)
            w.bind("<ButtonRelease-1>", lambda _e: self.remember())
        tk.Frame(self.inner, bg=BORDER, height=1).pack(fill="x")

    def pin_colour(self):
        return SECOND if self.topmost else MUTED

    def paint_pin(self):
        self.pin.configure(text=ICON_PIN if self.topmost else ICON_UNPIN, fg=self.pin_colour())

    def toggle_pin(self):
        self.topmost = not self.topmost
        self.root.attributes("-topmost", self.topmost)
        if self.panel and self.panel.winfo_exists():
            self.panel.attributes("-topmost", self.topmost)
        self.paint_pin()
        self.remember()

    def drag_start(self, e):
        self.dx, self.dy = e.x_root - self.root.winfo_x(), e.y_root - self.root.winfo_y()

    def drag_move(self, e):
        self.root.geometry("+%d+%d" % (e.x_root - self.dx, e.y_root - self.dy))

    def place(self):
        r = self.root
        x, y = self.prefs.get("x"), self.prefs.get("y")
        try:
            m = ctypes.windll.user32.GetSystemMetrics
            vx, vy, vw, vh = m(76), m(77), m(78), m(79)       # the whole desktop over all screens
        except Exception:
            vx, vy, vw, vh = 0, 0, r.winfo_screenwidth(), r.winfo_screenheight()
        if x is None or y is None or not (vx <= x <= vx + vw - self.px(60) and vy <= y <= vy + vh - self.px(40)):
            x, y = r.winfo_screenwidth() - self.W - self.px(24), self.px(80)
        r.geometry("%dx%d+%d+%d" % (self.W, self.px(120), x, y))

    def remember(self):
        self.prefs.update(x=self.root.winfo_x(), y=self.root.winfo_y(), topmost=self.topmost)
        save_prefs(self.prefs)

    def show_in_taskbar(self):
        """A window without a frame has no taskbar button on Windows; this gives it one, so it is easy to find."""
        try:
            u = ctypes.windll.user32
            hwnd = u.GetParent(self.root.winfo_id())
            style = u.GetWindowLongW(hwnd, -20)                # GWL_EXSTYLE
            u.SetWindowLongW(hwnd, -20, (style & ~0x00000080) | 0x00040000)   # no TOOLWINDOW, APPWINDOW
            self.root.withdraw()
            self.root.after(20, self.reshow)
        except Exception:
            pass

    def reshow(self):
        self.root.deiconify()
        self.root.attributes("-topmost", self.topmost)

    def quit(self):
        self.remember()
        self.root.destroy()

    # ---- the queue ----

    def read_queue(self):
        try:
            with open(QUEUE, encoding="utf-8-sig") as f:
                self.data, self.error = json.load(f), None
        except FileNotFoundError:
            self.data, self.error = {"holder": None, "line": []}, None
        except Exception:
            self.error = "cannot read queue.json"

    def poll(self):
        self.read_queue()
        self.read_nudge()
        self.srows = self.sessions.rows
        try:
            shown = [(r["title"], r["state"], r["detail"], hhmm(r["act"]) if r["state"] == "done" else "")
                     for r in self.srows]
            sig = json.dumps([self.data, self.error, shown, int(time.time() // 60), self.pause_state()], sort_keys=True)
            if sig != self.sig:
                self.sig = sig
                self.rebuild()
            self.update_clock()
        except Exception:
            self.sig = None        # draw it again on the next poll
        finally:
            self.root.after(POLL_MS, self.poll)   # always poll again: one bad entry must not stop the refresh

    def rebuild(self):
        for t in self.tips:
            t.leave(None)
        self.tips = [self.pause_tip]           # the title bar stays when the body is drawn again
        self.paint_pause()
        for w in self.body.winfo_children():
            w.destroy()
        self.clock = None
        q = self.data or {"holder": None, "line": []}
        line = q.get("line") or []
        self.by_sid = {r["sid"]: r for r in self.srows if r["sid"]}
        self.by_title = {}
        for r in self.srows:                                # newest first: of two sessions with one title, the newest
            self.by_title.setdefault(r["title"], r)
        self.build_pause()
        self.build_holder(q.get("holder"), bool(line))
        self.waits = co.estimates(q, mins_since)
        details = []
        for h in co.active(q):
            label = "%s | %s" % (co.mode(h).title(), h["name"])
            if h is not q["holder"]:
                label += " - " + (h.get("plain") or h["what"])
            details.append(" | ".join([label, *co.warnings(q, h, mins_since)]))
        for e in line:
            details.extend(e["name"] + " | " + w for w in co.warnings(q, e, mins_since))
        if details:
            summary = "\n".join(elide(item, self.f_small, self.W-self.px(30)) for item in details[:4])
            if len(details) > 4:
                summary += "\n+ %d more (hover)" % (len(details)-4)
            info = tk.Label(self.body, text=summary, font=self.f_small, bg=BG, fg=SECOND,
                            anchor="w", justify="left", wraplength=self.W-self.px(26))
            info.pack(fill="x", padx=self.px(12))
            Tip(self, (info,), "\n".join(details))
        self.build_coordination(q)
        for i, e in enumerate(line[:MAX_ROWS], 1):
            self.build_row(i, e)
        tk.Frame(self.body, bg=BORDER, height=1).pack(fill="x")
        if line:
            foot = "%d waiting. Row times estimate wait." % len(line)
            if len(line) > MAX_ROWS:
                foot += " (%d more not shown)" % (len(line) - MAX_ROWS)
        else:
            foot = "nobody waits"
        if self.error:
            foot = self.error + "; " + foot
        tk.Label(self.body, text=foot, font=self.f_small, bg=BG, fg=AMBER_TEXT if self.error else MUTED,
                 anchor="w", padx=self.px(12), pady=self.px(5)).pack(fill="x")
        entries = line + co.active(q)
        queued = {e.get("name") for e in entries}
        queued_sids = {e["session"] for e in entries if e.get("session")}
        others = [r for r in self.srows if r["title"] not in queued and r["sid"] not in queued_sids]
        cont = sorted((r for r in others if r["state"] != "done"), key=lambda r: (ORDER[r["state"]], -r["act"]))
        done = [r for r in others if r["state"] == "done"]
        self.build_section("Continuing", cont, MAX_CONT)
        self.build_section("Done", done, MAX_DONE)
        self.build_credit()
        self.update_clock()                                 # a click draws at once, not on the next poll
        self.root.update_idletasks()
        self.root.geometry("%dx%d" % (self.W, self.inner.winfo_reqheight() + 2))

    def build_credit(self):
        tk.Frame(self.body, bg=BORDER, height=1).pack(fill="x")
        credit = tk.Label(self.body, text="Made by " + MADE_BY, font=self.f_small, bg=BAR_BG, fg=MUTED, anchor="e",
                          padx=self.px(12), pady=self.px(3))
        credit.pack(fill="x")
        if MADE_BY_LINK:
            credit.configure(cursor="hand2")
            credit.bind("<Button-1>", lambda _e: webbrowser.open(MADE_BY_LINK))
            credit.bind("<Enter>", lambda _e: credit.configure(fg=TEXT))
            credit.bind("<Leave>", lambda _e: credit.configure(fg=MUTED))

    # ---- the Pause button ----

    def pause_state(self):
        """[minutes, holder, "told" | "waiting" | "unseen" | ""] of a pause, or None. The holder is the session that
        has the editor; a worker job on a copy goes on in a pause."""
        q = self.data or {}
        p = q.get("paused")
        if not p:
            return None
        minutes = mins_since(p["at"])
        h = next((h for h in co.active(q) if co.on_hold(q, h)), None)
        if not h:
            return [int(minutes), "", ""]
        return [int(minutes), h["name"],
                "told" if co.told(q, h) else "waiting" if minutes * 60 < NOT_SEEN_S else "unseen"]

    def build_pause(self):
        state = self.pause_state()
        if not state:
            return
        minutes, name, news = state
        box = tk.Frame(self.body, bg=AMBER_BG, padx=self.px(12), pady=self.px(8))
        box.pack(fill="x")
        clear = news in ("", "told")
        head = EDITOR[:1].upper() + EDITOR[1:] + " is yours." if clear else "Pausing…" if news == "waiting" else "Not confirmed yet"
        tk.Label(box, text="%s  ·  paused %d min" % (head, minutes), font=self.f_bold, bg=AMBER_BG, fg=AMBER_TEXT,
                 anchor="w").pack(fill="x")
        text = {"": "No session has the editor. Nobody takes a turn until you press Resume.",
                "told": "%s knows and waits. The call it had already started can still finish.",
                "waiting": "Telling %s to stop.",
                "unseen": "%s has not read the note yet. It gets the note at its next check. To be sure, message it "
                          "in the app."}[news]
        tk.Label(box, text=text % name if name else text, font=self.f_small, bg=AMBER_BG, fg=TEXT, anchor="w",
                 justify="left", wraplength=self.W - 2 - self.px(24)).pack(fill="x")

    def paint_pause(self, hot=False):
        on = bool((self.data or {}).get("paused"))
        word = "Resume" if on else "Pause"
        if self.pause_error:
            word += " failed"
        colour = TEXT if hot else AMBER_TEXT if on or self.pause_error else SECOND
        self.pause_icon.configure(text=ICON_PLAY if on else ICON_PAUSE, fg=colour)
        self.pause_word.configure(text=word, fg=colour)

    def pause_text(self):
        if self.pause_error:
            return "It did not work. Click to try again.\n" + self.pause_error
        if (self.data or {}).get("paused"):
            return "Give the editor back. The session that had it goes on, and the line moves again."
        return ("Keep the editor for yourself. Sessions keep their turns and places, and do other work until you press "
                "Resume. A game that runs now is not stopped.")

    def pause_click(self, _e=None):
        self.pause_error = self.run_queue("resume" if (self.data or {}).get("paused") else "pause")
        self.read_queue()
        self.sig = None                                     # the next poll draws all of it
        self.root.after_idle(self.rebuild)

    def run_queue(self, command):
        """Run one owner command of editorq.py. Returns None, or what went wrong."""
        try:
            r = subprocess.run([sys.executable, EDITORQ, command], capture_output=True, text=True, timeout=30,
                               creationflags=0x08000000)              # CREATE_NO_WINDOW
            if r.returncode != 0:
                return (r.stderr or r.stdout or "").strip() or "editorq.py %s failed" % command
        except Exception as ex:
            return "editorq.py %s failed: %s" % (command, ex)

    def build_coordination(self, q):
        view = self.activity = coordination_view(q)
        hints, offers = view["hints"], view["offers"]
        replies, direct = view["exchanges"], view["direct"]
        box = tk.Frame(self.body, bg=BAR_BG, padx=self.px(12), pady=self.px(6))
        box.pack(fill="x", pady=(self.px(4), 0))
        top = tk.Frame(box, bg=BAR_BG)
        top.pack(fill="x")
        tk.Label(top, text="Coordination", font=self.f_head, bg=BAR_BG, fg=TEXT).pack(side="left")
        count = "%d suggestion%s" % (len(hints), "" if len(hints) == 1 else "s")
        tk.Label(top, text=count + "   ›", font=self.f_head, bg=BAR_BG,
                 fg=AMBER_TEXT if hints else SECOND).pack(side="right")
        def row(text, color):
            tk.Label(box, text=elide(text, self.f_small, self.W-self.px(32)), font=self.f_small,
                     anchor="w", fg=color, bg=BAR_BG).pack(fill="x")
        for item in view["live"]:
            row("Live  ·  " + co.shared_label(item), GREEN_TEXT)
        if not view["live"]:
            row("No shared work reported now", MUTED)
        if view["recent"]:
            row("Completed in 24h  ·  %d tests  ·  %d batches" % (view["tests"], view["batches"]), SECOND)
        if offers:
            row("Open offer  ·  " + offers[0][0], GREEN_TEXT)
        if replies or direct:
            row("Last hour  ·  %d two-way  ·  %d one-way" % (len(replies), len(direct)),
                GREEN_TEXT if replies else SECOND)
            row((replies or direct)[0], SECOND)
        else:
            row("No direct queue messages in the last hour", SECOND)
        if hints:
            row(hints[0], AMBER_TEXT)
        for w in [box, *box.winfo_children(), *top.winfo_children()]:
            w.configure(cursor="hand2")
            w.bind("<Button-1>", self.open_activity)
        self.refresh_activity()

    def open_activity(self, _event=None):
        if self.panel and self.panel.winfo_exists():
            self.panel.deiconify()
            self.panel.lift()
            return
        win = self.panel = tk.Toplevel(self.root)
        win.title("Editor queue  ·  Coordination")
        win.configure(bg=BG)
        win.attributes("-topmost", self.topmost)
        win.bind("<Escape>", lambda _e: win.destroy())
        x, y = self.root.winfo_x(), self.root.winfo_y()
        left, top, right, bottom = work_area(x, y) or (0, 0, win.winfo_screenwidth(), win.winfo_screenheight())
        width, height = min(self.px(500), right-left-32), min(self.px(600), bottom-top-80)
        side = x + self.W + 12
        if side + width > right - 12:
            side = max(left + 12, x - width - 12)
        win.geometry("%dx%d+%d+%d" % (width, height, side, max(top+8, min(y, bottom-height-64))))
        bar = tk.Scrollbar(win)
        bar.pack(side="right", fill="y")
        t = self.activity_text = tk.Text(win, bg=BG, fg=TEXT, font=self.f_body,
            padx=self.px(16), pady=self.px(10), wrap="word", relief="flat", highlightthickness=0,
            spacing3=self.px(4), yscrollcommand=bar.set, cursor="arrow")
        bar.configure(command=t.yview)
        t.pack(fill="both", expand=True)
        t.tag_configure("heading", font=self.f_bold, spacing1=self.px(10), foreground=TEXT)
        t.tag_configure("info", font=self.f_small, foreground=SECOND)
        t.tag_configure("hint", foreground=AMBER_TEXT)
        t.tag_configure("active", foreground=GREEN_TEXT)
        self.rendered_activity = None
        self.refresh_activity()

    def refresh_activity(self):
        if not self.panel or not self.panel.winfo_exists():
            return
        v = self.activity
        if self.rendered_activity == (v, self.error):
            return
        self.rendered_activity = (v, self.error)
        t = self.activity_text
        pos = t.yview()[0]
        t.configure(state="normal")
        t.delete("1.0", "end")
        def add(line, style="body"):
            t.insert("end", line + "\n", style)
        if self.error:
            add("Queue unavailable. Showing the last known activity.", "hint")
        add("Shared work  ·  controller reports", "heading")
        if not v["live"]:
            add("No shared work reported now.", "info")
        for item in v["live"]:
            add("In progress  ·  " + co.shared_label(item), "active")
            add("Since " + item["started"][11:16] + "  ·  " + item["detail"])
        add("Completed in 24h  ·  %d shared tests  ·  %d combined batches" %
            (v["tests"], v["batches"]), "info")
        if v["recent"]:
            add("Latest outcome  ·  " + v["recent"][0]["status"] + "  ·  " + v["recent"][0]["result"])
        add("Live offers", "heading")
        if not v["offers"]:
            add("No open offers.", "info")
        for name, text in v["offers"]:
            add(name + "  ·  " + text, "active")
        add("Direct messages  ·  last hour", "heading")
        add("↔ Both names sent messages.  → One direction only. Numbers count messages.", "info")
        for line in v["exchanges"]:
            add(line, "active")
        for line in v["direct"]:
            add(line)
        if not v["exchanges"] and not v["direct"]:
            add("No direct messages recorded.", "info")
        add("%d requests in direct messages  ·  %d announcements  ·  %d file alerts" %
            (v["requests"], v["announcements"], v["alerts"]), "info")
        add("Suggestions  ·  optional", "heading")
        for item in v["hints"]:
            add(item, "hint")
        if not v["hints"]:
            add("No current suggestions.", "info")
        if v["recent"]:
            add("Shared work history  ·  last 24 hours", "heading")
            add("Up to 100 reports. Completed means the work ran, regardless of test results.", "info")
            for item in v["recent"]:
                add(co.shared_label(item))
                add(item["started"][:16] + " – " + item["ended"][11:16] + "  ·  " + item["detail"], "info")
                add(item["status"] + "  ·  " + item["result"],
                    "active" if item["status"] == "Completed" else "hint")
        add("File intentions", "heading")
        if not v["files"]:
            add("No active declarations.", "info")
        for name, entry in v["files"]:
            add(name + "  ·  " + entry["area"])
            add("\n".join(entry["files"]), "info")
        add("Queue history  ·  newest first", "heading")
        add("Based on up to 100 retained messages. An exchange does not confirm a shared test.", "info")
        for m in v["history"]:
            kind = "Announcement" if m["target"] == "*" else (
                "File alert" if m["text"].startswith("Possible overlap on ") else
                "Request" if m["text"].startswith("Request for ") else "Message")
            target = "Everyone" if m["target"] == "*" else m["target"]
            add(f"{m['at'][:16]}   {kind}   {m['sender']} → {target}", "info")
            add(m["text"])
        t.configure(state="disabled")
        t.yview_moveto(pos)



    # ---- Continuing and Done ----

    def build_section(self, title, rows, cap):
        if not rows:
            return
        tk.Frame(self.body, bg=BORDER, height=1).pack(fill="x")
        head = tk.Frame(self.body, bg=BAR_BG, padx=self.px(12), pady=self.px(4))
        head.pack(fill="x")
        fold = title == "Done"                              # a click on its header folds the Done list
        shut = fold and bool(self.prefs.get("done_collapsed"))
        if fold:
            caret = tk.Label(head, text=ICON_SHUT if shut else ICON_OPEN, font=self.f_caret, bg=BAR_BG, fg=MUTED)
            caret.pack(side="left", padx=(0, self.px(6)))
        name = tk.Label(head, text=title, font=self.f_head, bg=BAR_BG, fg=SECOND)
        name.pack(side="left")
        count = tk.Label(head, text=str(len(rows)), font=self.f_small, bg=BAR_BG, fg=MUTED)
        count.pack(side="left", padx=self.px(6))
        needs = sum(1 for r in rows if r["state"] == "needs")
        if needs:
            tk.Label(head, text="%d need%s you" % (needs, "" if needs > 1 else "s"), font=self.f_small, bg=BAR_BG,
                     fg=AMBER_TEXT).pack(side="right")
        if fold:
            for w in (head, caret, name, count):            # the whole header is the target, not only the caret
                w.configure(cursor="hand2")
                w.bind("<Button-1>", lambda _e: self.toggle_done())
                w.bind("<Enter>", lambda _e: caret.configure(fg=TEXT), add="+")
                w.bind("<Leave>", lambda _e: caret.configure(fg=MUTED), add="+")
        if shut:
            return
        for r in rows[:cap]:
            self.build_session_row(r)
        if len(rows) > cap:
            tk.Frame(self.body, bg=BORDER, height=1).pack(fill="x")
            tk.Label(self.body, text="%d more not shown" % (len(rows) - cap), font=self.f_small, bg=BG, fg=MUTED,
                     anchor="w", padx=self.px(12), pady=self.px(3)).pack(fill="x")

    def toggle_done(self):
        self.prefs["done_collapsed"] = not self.prefs.get("done_collapsed")
        self.remember()                                     # kept, so the list stays shut after a restart
        self.root.after_idle(self.rebuild)                  # not inside the click: the click's own label goes away

    def build_session_row(self, r):
        icon, icolour, word, wcolour = LOOK[r["state"]]
        done = r["state"] == "done"
        if done:
            word = hhmm(r["act"])
        tk.Frame(self.body, bg=BORDER, height=1).pack(fill="x")
        row = tk.Frame(self.body, bg=BG, padx=self.px(12), pady=self.px(5))
        row.pack(fill="x")
        small = r["state"] in ("working", "job")
        ic = self.cell(row, icon, self.f_dot if small else self.f_icon, icolour)
        w = tk.Label(row, text=word, font=self.f_small, bg=BG, fg=wcolour)
        w.pack(side="right")
        room = self.W - 2 - self.px(24) - self.px(16) - self.px(8) - self.f_small.measure(word) - self.px(12)
        go = self.go_button(row, r)
        room -= self.go_width(go)
        name = tk.Label(row, text=elide(r["title"], self.f_body, room), font=self.f_body, bg=BG,
                        fg=SECOND if done else TEXT, anchor="w")
        name.pack(side="left", fill="x")
        parts = tuple(p for p in (row, ic, ic.master, name, w, go) if p)
        for p in parts:
            p.bind("<Enter>", lambda _e: [x.configure(bg=HOVER) for x in parts], add="+")
            p.bind("<Leave>", lambda _e: [x.configure(bg=BG) for x in parts], add="+")
        Tip(self, [p for p in parts if p is not go], "%s\n\n%s\n\nLast activity %s" % (r["title"], r["detail"],
                                                                                   hhmm(r["act"])))   # go has its own

    def cell(self, row, text, font, colour):
        """A fixed-width cell at the left of a row (a queue number or a session icon), so every name starts at one x."""
        box = tk.Frame(row, bg=BG, width=self.px(16), height=self.px(18))
        box.pack_propagate(False)
        box.pack(side="left", padx=(0, self.px(8)))
        lab = tk.Label(box, text=text, font=font, bg=BG, fg=colour)
        lab.pack(side="right")
        return lab

    def session_of(self, e):
        """The session of a queue entry: by the id editorq.py noted on it, else by a session title equal to its name.
        A Codex session has no row of its own here: only its id is known then."""
        sid = e.get("session")
        if sid:
            return self.by_sid.get(sid) or {"sid": sid}
        return self.by_title.get(e.get("name"))

    def go_button(self, parent, r, bg=BG):
        """A small icon left of a row's time or minutes: a click shows that session in its app (Claude or Codex), through
        the app's own link (no mouse, no keys). Returns the icon label, or None when the session's id is unknown."""
        sid = str((r or {}).get("sid") or "")
        app, link = next(((a, l % sid) for rx, a, l in SID_LINKS if rx.match(sid)), (None, None))
        if not link:
            return None
        b = tk.Label(parent, text=ICON_GO, font=self.f_icon, bg=bg, fg=MUTED, cursor="hand2")
        b.pack(side="right", padx=(self.px(6), self.px(6)))
        b.bind("<Button-1>", lambda _e: self.go_to(link))
        b.bind("<Enter>", lambda _e: b.configure(fg=TEXT), add="+")
        b.bind("<Leave>", lambda _e: b.configure(fg=MUTED), add="+")
        Tip(self, (b,), "Show this session in the %s app" % app)
        return b

    def go_width(self, b):
        return self.f_icon.measure(ICON_GO) + self.px(12) if b else 0

    def go_to(self, link):
        try:
            os.startfile(link)
        except OSError:
            pass

    def bell(self, parent, r):
        """An amber bell beside a queue name when that session waits for you."""
        if r and r.get("state") in ("needs", "stopped"):
            colour = AMBER if r["state"] == "needs" else RED
            b = tk.Label(parent, text=ICON_BELL if r["state"] == "needs" else ICON_STOP, font=self.f_icon, bg=BG,
                         fg=colour)
            b.pack(side="right", padx=(self.px(6), 0))
            Tip(self, (b,), "%s\n\n%s" % (r["title"], r["detail"]))
            return self.f_icon.measure(ICON_BELL) + self.px(6)
        return 0

    def build_holder(self, h, waiting):
        box = tk.Frame(self.body, bg=BG, padx=self.px(12), pady=self.px(10))
        box.pack(fill="x")
        top = tk.Frame(box, bg=BG)
        top.pack(fill="x")
        pill = tk.Label(top, font=self.f_small, padx=self.px(7), pady=0)
        pill.pack(side="left", padx=(0, self.px(8)))
        if not h:
            pill.configure(text="Free", bg=TRACK, fg=SECOND)
            text = "the first in line takes it" if waiting else EDITOR + " is free"
            if (self.data or {}).get("paused"):
                text = "nobody has the editor"
            tk.Label(top, text=text, font=self.f_body, bg=BG, fg=SECOND, anchor="w").pack(side="left", fill="x")
            return
        room = self.W - 2 - self.px(24) - (self.f_small.measure("Over time") + self.px(14)) - self.px(8)
        room -= self.bell(top, self.session_of(h))
        name = tk.Label(top, text=elide(h.get("name", "?"), self.f_bold, room), font=self.f_bold, bg=BG, fg=TEXT,
                        anchor="w")
        name.pack(side="left", fill="x")
        plain = " ".join(str(h.get("plain") or "").split())     # the holder's own plain line
        if plain:
            tk.Label(box, text=plain, font=self.f_small, bg=BG, fg=SECOND, anchor="w", justify="left",
                     wraplength=self.W - 2 - self.px(24)).pack(fill="x", pady=(self.px(3), 0))
        bar = tk.Canvas(box, height=self.px(6), bg=TRACK, highlightthickness=0, bd=0)
        bar.pack(fill="x", pady=(self.px(7), 0))
        under = tk.Frame(box, bg=BG)
        under.pack(fill="x", pady=(self.px(4), 0))
        since = tk.Label(under, text="since %s" % h.get("since", "")[11:16], font=self.f_small, bg=BG, fg=MUTED)
        since.pack(side="left")
        edge = tk.Frame(under, bg=BORDER)                     # the Nudge button: a thin frame round a label
        edge.pack(side="right")
        btn = tk.Label(edge, font=self.f_small, bg=BG, padx=self.px(8), pady=0)
        btn.pack(padx=1, pady=1)
        mins = tk.Label(under, font=self.f_small, bg=BG, fg=MUTED)
        mins.pack(side="right", padx=(0, self.px(10)))
        self.go_button(under, self.session_of(h))
        self.clock = (bar, mins, pill, h)
        self.nbtn, self.nhover, self.nudge_note = btn, False, None
        btn.bind("<Button-1>", self.nudge_click)
        btn.bind("<Enter>", lambda _e: self.hover_nudge(True), add="+")
        btn.bind("<Leave>", lambda _e: self.hover_nudge(False), add="+")
        Tip(self, (box, top, pill, name, bar, under, since, mins), self.tip_text(h, "asked %d min" % int(h.get("minutes", 0))))
        Tip(self, (btn,), self.nudge_tip)

    # ---- the Nudge button ----

    def read_nudge(self):
        try:
            with open(NUDGE, encoding="utf-8-sig") as f:
                self.nudge = json.load(f)
        except Exception:
            self.nudge = None

    def nudge_state(self):
        """(state, button text, colour, can click) for the holder's turn."""
        h = (self.data or {}).get("holder")
        n = self.nudge
        if self.nudge_note:
            return "failed", "Nudge failed", AMBER_TEXT, True
        if not (n and h and n.get("name") == h.get("name") and n.get("since") == h.get("since")):
            return "ready", "Nudge", SECOND, True
        if n.get("delivered"):
            return "delivered", "Delivered %s" % n["delivered"][11:16], GREEN_TEXT, True
        if mins_since(n.get("at", "")) * 60 < NOT_SEEN_S:
            return "sending", "Nudging…", MUTED, False
        return "unseen", "Not delivered", AMBER_TEXT, True

    def nudge_tip(self):
        state = self.nudge_state()[0]
        n = self.nudge or {}
        at = (n.get("at") or "")[11:16]
        if state == "failed":
            return "The nudge did not go out:\n" + self.nudge_note
        if state == "sending":
            return "Sent at %s. Waiting for the session's nudge watch to take it." % at
        if state == "delivered":
            return ("The session's nudge watch took the note at %s and woke the session. The session hands the editor "
                    "back if its work is done." % (n.get("delivered") or "")[11:16])
        if state == "unseen":
            return ("Sent at %s, but no nudge watch took it. This session runs no "
                    "watch. Message the session in the app." % at)
        return "A gentle note to this session: hand the editor back if your work is done."

    def hover_nudge(self, on):
        self.nhover = on
        self.paint_nudge()

    def paint_nudge(self):
        if not self.clock:
            return
        _state, text, colour, can = self.nudge_state()
        hot = self.nhover and can
        self.nbtn.configure(text=text, fg=TEXT if hot else colour, bg=HOVER if hot else BG,
                            cursor="hand2" if can else "")

    def nudge_click(self, _e=None):
        if not self.nudge_state()[3]:
            return
        self.nudge_note = self.run_queue("nudge")
        self.read_nudge()
        self.paint_nudge()

    def update_clock(self):
        if not self.clock:
            return
        bar, mins, pill, h = self.clock
        asked = max(1, int(h.get("minutes", 1)))
        used = co.used(self.data, h, mins_since)
        over, hold = used > asked, co.on_hold(self.data, h)
        pill.configure(text="Paused" if hold else "Over time" if over else "Now",
                       bg=AMBER_BG if over or hold else GREEN_BG, fg=AMBER_TEXT if over or hold else GREEN_TEXT)
        mins.configure(text="%.0f of %d min" % (used, asked), fg=AMBER_TEXT if over else MUTED)
        w = self.W - 2 - self.px(24)          # the bar's width; fixed, so it is right before the window shows
        bar.delete("all")
        bar.create_rectangle(0, 0, int(w * min(1.0, used / asked)), self.px(6), width=0, fill=AMBER if over else GREEN)
        self.paint_nudge()

    def build_row(self, i, e):
        tk.Frame(self.body, bg=BORDER, height=1).pack(fill="x")
        row = tk.Frame(self.body, bg=BG, padx=self.px(12), pady=self.px(5))
        row.pack(fill="x")
        n = self.cell(row, str(i), self.f_small, MUTED)
        mtext = "%s ~%.0fm" % (co.mode(e), self.waits[e["name"]])
        m = tk.Label(row, text=mtext, font=self.f_small, bg=BG, fg=MUTED)
        m.pack(side="right")
        room = self.W - 2 - self.px(24) - self.px(16) - self.px(8) - self.f_small.measure(mtext) - self.px(12)
        ses = self.session_of(e)
        go = self.go_button(row, ses)
        room -= self.go_width(go)
        room -= self.bell(row, ses)
        name = tk.Label(row, text=elide(e.get("name", "?"), self.f_body, room), font=self.f_body, bg=BG, fg=TEXT,
                        anchor="w")
        name.pack(side="left", fill="x")
        parts = tuple(p for p in (row, n, n.master, name, m, go) if p)
        for w in parts:
            w.bind("<Enter>", lambda _e: [p.configure(bg=HOVER) for p in parts], add="+")
            w.bind("<Leave>", lambda _e: [p.configure(bg=BG) for p in parts], add="+")
        Tip(self, [p for p in parts if p is not go],                                         # go has its own note
            self.tip_text(e, "asks %d min, joined %s" % (int(e.get("minutes", 0)), e.get("joined", "")[11:16])))

    def tip_text(self, e, tail):
        what = (e.get("what") or "").strip()
        hints = list(co.advisories(self.data, e["name"]))
        return "\n\n".join(part for part in [e["name"], what, tail, *hints] if part)


def main():
    dpi_aware()
    if not one_instance():
        return
    App().root.mainloop()


if __name__ == "__main__":
    main()
