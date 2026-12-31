"""The editor queue: one line for a game editor that several AI coding sessions share.

Every session that needs the editor or the machine takes a turn. The rules are in GUIDE.md beside this file.
Run it as: python .editor-queue/editorq.py COMMAND

    show                                      who holds the editor, and the line
    acquire NAME MINUTES "TASK" [WAIT_SECONDS] [--editor|--worker]
                                              join, wait and take the turn (no flag reserves both resources)
    check NAME [--worker]                     is the turn still mine
    doing NAME "ONE SHORT PLAIN LINE"         what you do now; the window shows it under your name
    watch NAME                                run it in the background after acquire; it ends when your turn ends,
                                              or prints a message or a NUDGE for you
    done NAME ["HANDOFF NOTE"]                give the turn back
    leave NAME                                leave the line before your turn
    reattach NAME [WAIT_SECONDS]              your acquire died: wait on in your own place
    restore                                   queue.json is damaged: put the last good copy back

    offer NAME TEXT|off                       share your run with others
    request NAME HOST TEXT                    ask to join an offered run
    message NAME TARGET TEXT | announce NAME TEXT | inbox NAME
    shared HOST test|batch DESCRIPTION GUEST...   report real shared work
    shared HOST finish|cancel RESULT
    intent NAME AREA FILE... | verify NAME | clear NAME      warn others about files you will change

    join NAME MINUTES "TASK" | take NAME      take a turn by hand
    skip NAME                                 the first in line did not take its turn: move it back one place
    owner NAME "THE OWNER'S WORDS"            only the owner (the person who runs the sessions) may move a session
                                              to the front
    nudge                                     the owner asks the holder to hand back (the window's Nudge button)
    pause | resume                            the owner keeps the editor for a while (the window's Pause button)
    instructions                              show the version of the rules
    engine                                    show the engine, the editor and the shared files of this project

Use a unique name for each session. Python 3.9 or newer, standard library only.
"""
import glob, hashlib, json, os, random, sys, tempfile, time, uuid
from pathlib import Path
import coordination as co
from project import EDITOR, ENGINE, FOLDER, HERE, ROOT, SHARED
if os.name == "nt":
    import msvcrt
else:
    import fcntl

QUEUE = os.path.join(HERE, "queue.json")
LOG = os.path.join(HERE, "log.jsonl")
GOOD = os.path.join(HERE, "queue.good.json")     # the last state that was written whole, for `restore`
LOCK = os.path.join(HERE, ".lock")
OSLOCK = os.path.join(HERE, ".lock.os")
OLD_LOCK_SECONDS = 30    # a lock file of a client from before OSLOCK counts as left behind after this time
LOCK_WAIT = 45           # longer than that, so a left-behind lock never ends a waiting command
NUDGE = os.path.join(HERE, "nudge.json")
WATCH_HOURS = 4
PLAIN_MAX = 200      # a guard against a whole paragraph; the window wraps a normal sentence


TOUCH = "%s or the shared files (%s)" % (EDITOR, SHARED)
PAUSED = ("PAUSED by the owner. Finish the call that runs now, then do not touch " + TOUCH + ". Keep your turn. Leave a "
          "running game as it is. Do other work, and keep a watch running: it wakes you on resume.")
RESUMED = ("RESUMED by the owner. You may continue. Run check first, and look at the real state of the editor: "
           "the owner may have changed the scene, the running game or files.")


def clean_plain(text):
    words = " ".join((text or "").split())
    return words if len(words) <= PLAIN_MAX else words[:PLAIN_MAX - 1].rstrip() + "…"


def session_id():
    """The id of the session that runs this command, from its own app: Claude's "local_<uuid>" or a Codex thread's uuid.
    None in a plain terminal. The window opens the session with it (a queue name need not be its title)."""
    return os.environ.get("CLAUDE_CODE_HOST_SESSION_ID") or os.environ.get("CODEX_THREAD_ID") or None


class InstructionNotice:
    """Advisory only. Never acquire the queue lock or touch reservation state."""

    def __init__(self, name):
        claude = os.environ.get("CLAUDE_CODE_HOST_SESSION_ID")
        codex = os.environ.get("CODEX_THREAD_ID")
        self.guides = ["CLAUDE.md"] if claude else ["AGENTS.md"] if codex else ["AGENTS.md", "CLAUDE.md"]
        self.guides.append(FOLDER + "/GUIDE.md")
        identity = [HERE, claude or "", codex if not claude else "", "" if session_id() else name]
        self.key = hashlib.sha256(json.dumps(identity).encode()).hexdigest()
        self.last = None
        self.next_poll = 0

    def poll(self, *, background=False, force=False):
        if time.monotonic() < self.next_poll:
            return
        self.next_poll = time.monotonic() + 5
        try:
            digest = hashlib.sha256()
            guides = [path for path in self.guides if (ROOT / path).is_file()]
            if not guides:
                raise OSError("no guides")
            for path in guides:
                digest.update(path.encode())
                digest.update(hashlib.sha256((ROOT / path).read_bytes()).digest())
            version = digest.hexdigest()[:12]
            if version == self.last:
                return
            cache = Path(tempfile.gettempdir()) / "editor-queue-notices" / self.key
            try:
                previous = cache.read_bytes()
            except OSError:
                previous = None
            self.last = version
            if not force and previous == version.encode():
                return
            print("QUEUE INSTRUCTIONS v%s - At the next safe point, reread %s in the main checkout. "
                  "Keep your current work and queue position. No restart needed." %
                  (version, " and ".join(guides)), flush=True)
            # A background process may have no visible console. Let the next normal
            # command surface the change too, even if a watch has already printed it.
            if not background:
                cache.parent.mkdir(exist_ok=True)
                tmp = cache.with_suffix("." + uuid.uuid4().hex)
                try:
                    tmp.write_bytes(version.encode())
                    os.replace(tmp, cache)
                finally:
                    tmp.unlink(missing_ok=True)
        except (OSError, ValueError):
            # Missing guides, a closed stream or an unavailable temp directory
            # must never interrupt a check, release or waiting ticket.
            if force:
                print("Instruction notice unavailable. Check the main checkout guides.")



def stamp(entry):
    """Note on a turn or a place in line which session it belongs to."""
    sid = session_id()
    if sid:
        entry["session"] = sid


def now():
    return time.strftime("%Y-%m-%d %H:%M:%S")


class Unavailable(SystemExit):
    """The queue cannot be read or locked now. Commands end with this message. acquire and watch wait and try again."""


class Patience:
    """`with Patience():` around one round of a waiting command: a queue that cannot be read or locked costs that round,
    not the command, and with it the place in line."""
    told = False

    def __enter__(self):
        return self

    def __exit__(self, kind, error, trace):
        if kind is None and self.told:
            self.told = False
            print("The queue works again. Your command goes on.", flush=True)
        if not isinstance(error, Unavailable):
            return False
        if not self.told:
            self.told = True
            print("QUEUE TROUBLE - %s\nThis command keeps trying. Until it reports that the queue works again, do not start "
                  "new work in %s." % (error, TOUCH), flush=True)
        time.sleep(1)
        return True


_held = []      # the open handles of the lock that this process holds


def take_system_lock(handle):
    """Lock the open file for this process. False while another process has it."""
    try:
        if os.name == "nt":
            msvcrt.locking(handle, msvcrt.LK_NBLCK, 1)
        else:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except (BlockingIOError, PermissionError):
        return False


def lock():
    """Take the queue lock. The operating system holds it (OSLOCK) and frees it when the process ends, killed or not, so
    the lock of a living client is never taken away, however slow that client is. LOCK is the older sign that clients from
    before OSLOCK look at. It names its owner. Windows refuses to delete it while the owner has it open. Linux and macOS do
    not, so there a client from before OSLOCK can still take the sign of an owner that is silent for 30 seconds."""
    deadline = time.monotonic() + LOCK_WAIT
    system = os.open(OSLOCK, os.O_CREAT | os.O_RDWR)
    try:
        while not take_system_lock(system):
            wait_for_lock(deadline)
        while True:
            sign = claim_sign()
            if sign is not None:
                break
            wait_for_lock(deadline)
    except BaseException:
        os.close(system)
        raise
    _held[:] = [system, sign]


def wait_for_lock(deadline):
    if time.monotonic() > deadline:
        try:
            with open(LOCK, encoding="utf-8") as f:
                owner = f.read() or "an older client"
        except (OSError, ValueError):
            owner = "unknown"
        raise Unavailable("the queue is locked (owner: %s); try again" % owner)
    time.sleep(random.uniform(0.02, 0.1))


def is_sign(handle):
    """Is the open file still the one that LOCK names? Only an older client on Linux or macOS can change that."""
    try:
        return os.name == "nt" or os.path.samestat(os.fstat(handle), os.stat(LOCK))
    except FileNotFoundError:
        return False


def claim_sign():
    """Make LOCK ours and return its open handle, or None while an older client has it. Only called with OSLOCK held, so
    a sign with a name in it is a leftover of a killed client. An empty one is from an older client: its age decides."""
    def left_behind(info):
        return info.st_size > 0 or time.time() - info.st_mtime > OLD_LOCK_SECONDS

    try:
        try:
            sign = os.open(LOCK, os.O_CREAT | os.O_EXCL | os.O_RDWR)
        except FileExistsError:
            if not left_behind(os.stat(LOCK)):
                return None
            sign = os.open(LOCK, os.O_RDWR)         # it can be another file by now: look again, at this one
            if not left_behind(os.fstat(sign)):
                os.close(sign)
                return None
    except (FileNotFoundError, PermissionError):    # released, or being deleted, at this moment
        return None
    owner = ("pid %d since %s" % (os.getpid(), now())).encode()
    os.write(sign, owner)
    os.ftruncate(sign, len(owner))
    if not is_sign(sign):
        os.close(sign)
        return None
    return sign


def unlock():
    """Release the lock if this process holds it. Never touches the lock of another process."""
    if not _held:
        return
    system, sign = _held
    _held.clear()
    try:
        try:
            if not is_sign(sign):
                return
            os.utime(LOCK)      # fresh, so no older client removes it in the moment between close and remove
        finally:
            os.close(sign)
        for _ in range(20):
            try:
                os.remove(LOCK)
                break
            except FileNotFoundError:
                break
            except PermissionError:     # somebody looks at it; if it stays, the next owner sees a leftover
                time.sleep(0.01)
    finally:
        os.close(system)


def read_queue():
    try:
        with open(QUEUE, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        if os.path.exists(GOOD):
            raise               # there was a queue: a missing file is damage, not an empty line
        return {"holder": None, "line": []}


def load():
    for _ in range(30):
        try:
            return read_queue()
        except (OSError, ValueError) as error:
            problem = error
        time.sleep(0.1)
    raise Unavailable("queue.json cannot be read (%s). Places in line are kept. If this stays, run: editorq.py restore" % problem)


def write_json(path, data):
    """Replace a file in one step. Every writer has its own temporary file. Call it with the lock held."""
    for left in glob.glob(glob.escape(path) + ".*.tmp"):        # of killed clients
        try:
            os.remove(left)
        except OSError:
            pass
    tmp = "%s.%d-%s.tmp" % (path, os.getpid(), uuid.uuid4().hex[:8])
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=1)
        for _ in range(100):     # Windows refuses the swap while a reader (the window, a watch) has the file open
            try:
                os.replace(tmp, path)
                break
            except PermissionError:
                time.sleep(0.05)
        else:
            raise Unavailable("%s is in use and cannot be written; try again" % os.path.basename(path))
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass
    if path == QUEUE:
        try:
            write_json(GOOD, data)
        except (OSError, Unavailable):
            pass                # the queue itself is written; only its copy is older now


def restore():
    """Put the last good copy back when queue.json is damaged. Never touches a readable queue."""
    lock()
    try:
        try:
            read_queue()
            raise SystemExit("queue.json is readable. Nothing restored.")
        except (OSError, ValueError):
            pass
        try:
            with open(GOOD, encoding="utf-8") as f:
                q = json.load(f)
        except (OSError, ValueError) as error:
            raise SystemExit("No good copy to restore (%s). Stay outside %s and tell the owner." % (error, TOUCH))
        saved = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(os.path.getmtime(GOOD)))
        if os.path.exists(QUEUE):
            os.replace(QUEUE, os.path.join(HERE, time.strftime("queue.damaged-%Y%m%d-%H%M%S.json")))
        save(q, "restore", saved=saved)
        print("Restored the queue as it was at %s. Later changes are lost: check your own place or turn." % saved)
        show(q)
    finally:
        unlock()


def log_line(op, **kw):
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(dict(t=now(), op=op, **kw)) + "\n")


def save(q, op, **kw):
    write_json(QUEUE, q)
    log_line(op, **kw)


def load_nudge():
    try:
        with open(NUDGE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def mins_since(t):
    return (time.time() - time.mktime(time.strptime(t, "%Y-%m-%d %H:%M:%S"))) / 60.0


def suggest(q, name=None, seen=None):
    """Print hints outside the queue lock, without posting messages or ending watches."""
    for hint in co.advisories(q, name):
        if seen is not None:
            if hint in seen:
                continue
            seen.add(hint)
        try:
            print("Suggestion - " + hint, flush=True)
        except (OSError, ValueError):
            return


def show(q):
    if q.get("paused"):
        print("PAUSED by the owner since %s (%.0f min). Do not touch %s. Worker jobs and other work may continue." %
              (q["paused"]["at"][11:16], mins_since(q["paused"]["at"]), TOUCH))
    if not q["holder"]:
        print("EDITOR FREE" + (" - check the line" if q["line"] else " - nobody waits"))
    for h in co.active(q):
        print("%s HELD by %s (%.1f of %d min, %s%s): %s" % (
            "EDITOR" if co.mode(h) == "exclusive" else co.mode(h).upper(), h["name"], co.used(q, h, mins_since), h["minutes"],
            co.mode(h), "".join(", " + w for w in co.warnings(q, h, mins_since)), h["what"]))
        if h.get("plain"):
            print("  " + h["plain"])
    waits = co.estimates(q, mins_since)
    for i, e in enumerate(q["line"], 1):
        print("  %d. %s [%s, %d min, waiting %.0f min, ETA ~%.0f min]: %s" %
              (i, e["name"], co.mode(e), e["minutes"], mins_since(e["joined"]), waits[e["name"]], e["what"]))
        for warning in co.warnings(q, e, mins_since):
            print("     " + warning)
    for line in co.board(q):
        print("  " + line)


def monitor(name, turn):
    lock()
    try:
        q = load()
        h = co.held(q, name)
        if not h or h.get("turn") != turn:
            return
        h["pulse"] = now()
        if co.on_hold(q, h):
            h["told"] = q["paused"]["at"]
        notices = co.inbox(q, name, h.get("seen", 0))
        h["seen"] = q.get("sequence", 0)
        write_json(QUEUE, q)
        return notices
    finally:
        unlock()


def pause(on):
    """The owner's Pause button. Sessions keep their turns and places, and stay out of the editor until resume."""
    lock()
    try:
        q = load()
        if bool(q.get("paused")) == on:
            print("already paused" if on else "not paused")
            return
        if on:
            co.pause(q, PAUSED, now())
        else:
            co.resume(q, RESUMED, now(), mins_since)
        save(q, "pause" if on else "resume")
        print("paused" if on else "resumed")
    finally:
        unlock()


def refuse_paused(name):
    """End the check of a paused turn, and note for the owner's window that this session knows."""
    lock()
    try:
        fresh = load()
        h = co.held(fresh, name)
        if h and co.on_hold(fresh, h):
            h["told"] = fresh["paused"]["at"]
            write_json(QUEUE, fresh)
    finally:
        unlock()
    raise SystemExit(PAUSED)


def same_turn(n, h):
    return bool(n and h and n.get("name") == h["name"] and n.get("since") == h["since"])


def nudge():
    """The Nudge button: a gentle note to the holder to hand the editor back if its work is done."""
    lock()
    try:
        h = load()["holder"]
        if not h:
            raise SystemExit("nobody holds the editor; no nudge")
        n = load_nudge()
        if same_turn(n, h) and not n.get("delivered") and mins_since(n["at"]) < 1:
            print("already nudged at %s; waiting for its watch" % n["at"][11:16])
            return
        write_json(NUDGE, dict(name=h["name"], since=h["since"], at=now(), delivered=None))
        log_line("nudge", name=h["name"])
        print("nudged %s" % h["name"])
    finally:
        unlock()


def watch(name):
    """Wake the monitoring session on a new notice, release or Nudge."""
    h = co.held(load(), name)
    if not h:
        raise SystemExit("No matching reservation")
    since, turn, start = h["since"], h.get("turn"), time.monotonic()
    updates = InstructionNotice(name)
    hints = set()
    next_pulse = 0
    patience = Patience()
    while time.monotonic() - start < WATCH_HOURS * 3600:
        with patience:
            q = load()
            h = co.held(q, name)
            if not h or h["since"] != since or h.get("turn") != turn:
                print("Watch ended. Your reservation is over.")
                return
            updates.poll(background=True)
            suggest(q, name, hints)
            if turn and (time.monotonic() >= next_pulse or q.get("sequence", 0) > h.get("seen", 0)):
                notices = monitor(name, turn)
                next_pulse = time.monotonic() + 60
                if notices:
                    for m in notices:
                        print(co.display(m))
                    print("Restart watch if still holding. Messages never grant permission.")
                    return
            time.sleep(1)
            n = load_nudge()
            if same_turn(n, h) and not n.get("delivered"):
                lock()
                try:
                    n = load_nudge()
                    if not (same_turn(n, h) and not n.get("delivered")):
                        continue
                    n["delivered"] = now()
                    write_json(NUDGE, n)
                    log_line("nudge-delivered", name=name)
                finally:
                    unlock()
                print("NUDGE - please check progress. Leave other sessions' Play alone. "
                      "Release if finished, otherwise restart watch.")
                return
    print("watch ended after %d hours; start it again in the background if you still hold the editor" % WATCH_HOURS)


def acquire(name, minutes, what, seconds, mode="exclusive"):
    """Join once, then let the existing locked take command decide ownership."""
    if minutes <= 0 or seconds <= 0 or not what.strip():
        raise SystemExit("Give positive minutes, a nonempty task and positive wait seconds.")
    ticket = uuid.uuid4().hex
    try:
        main(["join", name, str(minutes), what], ticket, mode)
    except BaseException:
        drop(name, ticket)
        raise
    wait_for_turn(name, ticket, seconds, mode)


def reattach(name, seconds):
    """Wait on in a place in line whose acquire died. The place gets a new ticket, so an old process that still runs ends
    by itself and cannot take the turn or remove the place."""
    if seconds <= 0:
        raise SystemExit("Give positive wait seconds.")
    ticket = uuid.uuid4().hex
    lock()
    try:
        q = load()
        entry = next((e for e in q["line"] if e["name"] == name), None)
        if co.held(q, name):
            raise SystemExit("%s already has its turn. Run check, then start watch." % name)
        if not entry:
            raise SystemExit("%s is not in line. Use acquire." % name)
        if entry.get("session") and entry["session"] != session_id():
            raise SystemExit("That place belongs to another session.")
        if not entry.get("ticket"):
            raise SystemExit("That place was joined by hand. Use show and take.")
        entry.update(ticket=ticket, pulse=now())
        save(q, "reattach", name=name)
        print("Back at place %d." % (q["line"].index(entry) + 1), flush=True)
    finally:
        unlock()
    wait_for_turn(name, ticket, seconds, co.mode(entry))


def drop(name, ticket):
    """Remove only this request. Never clear a holder."""
    lock()
    try:
        q = load()
        for i, e in enumerate(q["line"]):
            if e.get("ticket") == ticket:
                q["line"].pop(i)
                save(q, "leave", name=name, reason="wait ended")
                break
    finally:
        unlock()


def wait_for_turn(name, ticket, seconds, mode):
    deadline = time.monotonic() + seconds
    try:
        updates = InstructionNotice(name)
        seen = 0
        offers = set()
        hints = set()
        wait_hint_shown = False
        next_ping = time.monotonic() + 60
        paused = False
        sys.stdout.flush()
        patience = Patience()
        while time.monotonic() < deadline:
            with patience:
                q = load()
                hold = co.on_hold(q, dict(mode=mode))
                loop_start = time.monotonic()
                if hold != paused:
                    paused = hold
                    print("PAUSED by the owner. Your place is kept. Do other work that does not touch " + TOUCH + "."
                          if hold else "RESUMED by the owner. The line moves again.", flush=True)
                if not any(e.get("ticket") == ticket for e in q["line"]):
                    raise SystemExit("This request is no longer queued. Check show before retrying.")
                updates.poll()
                suggest(q, name, hints)
                if time.monotonic() >= next_ping:
                    lock()
                    try:
                        q = load()
                        for entry in q["line"]:
                            if entry.get("ticket") == ticket:
                                entry["pulse"] = now()
                                write_json(QUEUE, q)
                                break
                    finally:
                        unlock()
                    next_ping = time.monotonic() + 60
                for m in co.inbox(q, name, seen):
                    print(co.display(m), flush=True)
                seen = q.get("sequence", 0)
                current = {(h["name"], h["offer"]) for h in co.active(q) if h.get("offer")}
                for host, offer in current - offers:
                    print("OFFER from %s: %s" % (host, offer), flush=True)
                offers = current
                if co.eligible(q, ticket):
                    if main(["take", name], ticket):
                        return
                elif not wait_hint_shown:
                    wait_hint_shown = True
                    print("Waiting for shared access. Continue useful independent work in scope if available. "
                          "Monitor this command: it takes the turn automatically. If you cannot switch "
                          "promptly, defer acquiring until ready.", flush=True)
                time.sleep(2 if paused else min(2, max(0, deadline - time.monotonic())))
                if paused:                              # a pause does not use up the time that this request may wait
                    deadline += time.monotonic() - loop_start
        raise SystemExit("Timed out waiting. No editor permission.")
    except BaseException:
        drop(name, ticket)      # on timeout or Ctrl+C
        raise


def main(a, ticket=None, mode="exclusive"):
    if any(x in ("-h", "--help") for x in a[:2]):
        print(__doc__)
        if a[0] in ("check", "take", "acquire", "verify"):
            raise SystemExit("Help only. No editor permission.")
        return
    if not a or a[0] == "show":
        q = load()
        show(q)
        suggest(q)
        return
    if a[0] == "engine":
        print("%s. Shared program: %s. Shared files: %s." % (ENGINE["label"], EDITOR, SHARED))
        return
    if a[0] == "nudge":
        nudge()
        return
    if a[0] in ("pause", "resume"):
        pause(a[0] == "pause")
        return
    if a[0] == "restore":
        restore()
        return
    if a[0] == "watch":
        if len(a) < 2 or not a[1]:
            raise SystemExit("give your session name")
        watch(a[1])
        return
    cmd, name = a[0], (a[1] if len(a) > 1 else "")
    if not name.strip():
        raise SystemExit("give your session name")
    if cmd == "inbox":
        for m in co.inbox(load(), name):
            print(co.display(m))
        return
    if cmd == "verify":
        return co.verify(load(), name, ROOT)
    if cmd == "acquire":
        if len(a) >= 5 and a[-1] in ("--editor", "--worker"):
            mode = a[-1][2:]
            a = a[:-1]
        if len(a) not in (4, 5) or not a[2].isdecimal() or (len(a) == 5 and not a[4].isdecimal()):
            raise SystemExit('acquire "<unique session name>" <minutes> "<task>" [wait_seconds]')
        return acquire(name, int(a[2]), a[3], int(a[4]) if len(a) == 5 else 1800, mode)
    if cmd == "reattach":
        if len(a) not in (2, 3) or (len(a) == 3 and not a[2].isdecimal()):
            raise SystemExit('reattach "<unique session name>" [wait_seconds]')
        return reattach(name, int(a[2]) if len(a) == 3 else 1800)
    if cmd == "check":
        q = load()
        holder = co.held(q, name)
        worker = a[2:] == ["--worker"]
        if a[2:] not in ([], ["--worker"]) or not holder or (co.mode(holder) == "worker") != worker:
            raise SystemExit("NOT YOURS or wrong resource. Stop.")
        if co.on_hold(q, holder):
            refuse_paused(name)
        print(("WORKER " if worker else "") + "HELD: " + name)
        suggest(q, name)
        for m in co.inbox(q, name, holder.get("seen", q.get("sequence", 0))):
            print(co.display(m))
        return
    paths = co.files(ROOT, a[3:]) if cmd == "intent" else None
    lock()
    try:
        q = load()
        names = [e["name"] for e in q["line"]]
        if cmd == "shared":
            co.report_shared(q, a, session_id(), now(), clean_plain)
            save(q, "shared", name=name, action=a[2])
            print("Shared work recorded. Access and queue order unchanged.")
            return
        if cmd in ("intent", "clear", "offer", "message", "request", "announce"):
            co.coordinate(q, a, paths, now(), clean_plain)
            save(q, cmd, name=name)
            return
        if cmd == "join":
            if name in names:
                raise SystemExit("%s is already in line (place %d); one place a session" % (name, names.index(name) + 1))
            if co.held(q, name):
                raise SystemExit("%s holds the editor now; run done first, then join again" % name)
            minutes = int(a[2]) if len(a) > 2 else 15
            what = a[3] if len(a) > 3 else ""
            q["line"].append(dict(name=name, minutes=minutes, what=what, joined=now()))
            if ticket:
                q["line"][-1].update(ticket=ticket, mode=mode, pulse=now())
            stamp(q["line"][-1])
            save(q, "join", name=name, minutes=minutes, what=what)
            print("joined at place %d" % len(q["line"]))
        elif cmd == "take":
            if ticket:
                if not co.eligible(q, ticket):
                    return False
                index = next(i for i, e in enumerate(q["line"]) if e.get("ticket") == ticket)
            else:
                if q.get("paused"):
                    raise SystemExit("PAUSED by the owner. Your place is kept. Try again after resume.")
                if q["holder"] or not names or names[0] != name or co.mode(q["line"][0]) != "exclusive":
                    raise SystemExit("Manual take requires first place and a free editor.")
                index = 0
            e = q["line"].pop(index)
            h = dict(name=name, minutes=e["minutes"], what=e["what"], since=now(),
                     mode=co.mode(e), turn=uuid.uuid4().hex, seen=q.get("sequence", 0))
            co.reserve(q, h)
            for key in ("plain", "session"):
                if e.get(key):
                    h[key] = e[key]
            stamp(h)
            save(q, "take", name=name, mode=co.mode(h))
            if co.mode(h) == "worker":
                print("WORKER TURN: isolated copy only. No access to %s or to shared files (%s)." % (EDITOR, SHARED))
            else:
                if q.get("handoff"):
                    print("Previous turn: " + q["handoff"])
                print("YOUR TURN: %d minutes, from %s" % (h["minutes"], h["since"][11:16]))
            print("Run doing, start watch in background and check before each batch. See GUIDE.md.")
        elif cmd == "done":
            h = co.held(q, name)
            if not h:
                raise SystemExit("%s has no reservation" % name)
            used = co.used(q, h, mins_since)
            co.close_shared(q, h, "Outcome unknown", "Turn ended without a result.", now())
            co.release(q, name)
            note = clean_plain(a[2]) if len(a) > 2 else ""
            if co.mode(h) != "worker":
                q["handoff"] = note
            save(q, "done", name=name, used=round(used, 1), note=note, mode=co.mode(h))
            print("done after %.0f minutes" % used)
            if not q["holder"] and q["line"] and not q["line"][0].get("ticket"):
                print("NEXT: send free to manual waiter %s" % q["line"][0]["name"])
        elif cmd == "doing":
            words = clean_plain(a[2] if len(a) > 2 else "")
            if not words:
                raise SystemExit("give one short line in plain words")
            if co.held(q, name):
                h = co.held(q, name)
                h["plain"] = words
                stamp(h)
            elif name in names:
                q["line"][names.index(name)]["plain"] = words      # shown from take on
                stamp(q["line"][names.index(name)])
            else:
                raise SystemExit("%s does not hold the editor and is not in line; join first" % name)
            save(q, "doing", name=name, plain=words)
            print("the window shows under your name: %s" % words)
        elif cmd == "leave":
            if name not in names:
                raise SystemExit("%s is not in line" % name)
            q["line"].pop(names.index(name))
            save(q, "leave", name=name)
            print("left the line")
        elif cmd == "skip":
            if q.get("paused"):
                raise SystemExit("PAUSED by the owner. Nobody can take a turn now, so nobody is late.")
            if len(q["line"]) < 2 or names[0] != name:
                raise SystemExit("skip moves the FIRST in line back one place; give its name")
            q["line"][0], q["line"][1] = q["line"][1], q["line"][0]
            save(q, "skip", name=name)
            print("%s moved back one place; NEXT: send \"free\" to %s" % (name, q["line"][0]["name"]))
        elif cmd == "owner":
            words = a[2] if len(a) > 2 else ""
            if not words:
                raise SystemExit("give the owner's words")
            if name not in names:
                raise SystemExit("%s is not in line; join first" % name)
            q["line"].insert(0, q["line"].pop(names.index(name)))
            save(q, "owner", name=name, words=words)
            print("%s is first in line by the owner's word" % name)
        else:
            raise SystemExit("unknown command " + cmd)
        print()
        show(q)
    finally:
        unlock()
    if not ticket and cmd in ("join", "take", "doing"):
        suggest(q, name)
    return True


if __name__ == "__main__":
    if sys.stdout:
        sys.stdout.reconfigure(errors="replace")
    args = sys.argv[1:]
    command = args[0] if args else "show"
    if command == "instructions":
        InstructionNotice("").poll(force=True)
    else:
        main(args)
        # Print after the normal result, outside the lock. Long-running commands
        # poll inside their loops. Never change Nudge or owner control output.
        if command not in ("watch", "acquire", "reattach", "nudge", "pause", "resume", "skip", "owner", "-h", "--help"):
            InstructionNotice(args[1] if len(args) > 1 else "").poll()
