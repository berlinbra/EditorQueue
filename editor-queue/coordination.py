"""Scheduling and advisory coordination. A reservation without a mode reserves both resources."""
import hashlib
import re
import time

from project import EDITOR, ENGINE, ENGINES


def active(q):
    return [q[k] for k in ("holder", "companion") if q.get(k)]


def held(q, name):
    return next((h for h in active(q) if h["name"] == name), None)


def mode(e):
    return e.get("mode", "exclusive")


def compatible(a, b):
    return {mode(a), mode(b)} == {"editor", "worker"}


# These hints only read snapshots. Scheduling never consults them.
_ISOLATION = re.compile(
    r"\b(?:benchmark\w*|timing|profil\w*|fps|performance|quiet|exclusive|"
    r"isolation|isolated run|frame times?|latency|no sharing|do not share)\b")
_OFFLINE = re.compile(
    r"\b(?:offline|standalone|outside (?:the )?editor|on (?:a |the )?cop(?:y|ies)|"
    r"test copy|player copy|built game|no editor)\b")
_EDITOR = re.compile(
    r"\b(?:editor|assets|play mode|play|refresh|reimport|hot reload|live coding|"
    r"build(?:ing)? (?:a |the )?(?:player|game|copy|test copy)|apply|land|lands|%s)\b" %
    "|".join(re.escape(word.casefold()) for word in [*ENGINE["shared"], "in " + ENGINE["label"]]))
_SCENE_FILE = "|".join(sorted({x for e in [*ENGINES.values(), ENGINE] for x in e["scenes"]}, key=len, reverse=True))
_SCENE = re.compile(r"\b(?:scene|level|map|room)\s*[=:]\s*([\w.-]+)|\b([\w.-]+)\.(?:%s)\b" % _SCENE_FILE)
_SCENE_END = re.compile(r"\.(?:%s)$" % _SCENE_FILE)
_TEST = re.compile(r"\btest\s*[=:]\s*([\w.-]+)")
_FEATURES = re.compile(r"\b(?:combat|battle|match(?:es)?|enemy|enemies|movement|camera|menu|inventory|save|network|"
                       r"physics|animation|water|weather|lighting|terrain|particle|audio|explosion)s?\b")


def description(entry):
    return " ".join(str(entry.get(k) or "") for k in ("what", "plain", "offer")).casefold()


def offline_only(text):
    text = text.casefold()
    text = re.sub(r"\b(?:outside (?:the )?editor|no editor|no play|no refresh|"
                  r"no (?:writes?|changes?) (?:to|under|in) assets)\b", " offline ", text)
    return bool(_OFFLINE.search(text)) and not _EDITOR.search(text) and not _ISOLATION.search(text)


def topics(text):
    scenes = {_SCENE_END.sub("", a or b) for a, b in _SCENE.findall(text)}
    features = {{"matches": "match", "enemies": "enemy", "physics": "physics"}.get(word, word.removesuffix("s"))
                for word in _FEATURES.findall(text)}
    features.update(_TEST.findall(text))
    return scenes, features


def advisories(q, name=None):
    """Yield relevant suggestions for a session, or all suggestions for show."""
    holders = active(q)
    entries = holders + q["line"]
    descriptions = [description(e) for e in entries]
    for i, entry in enumerate(entries):
        left = entry["name"]
        text = descriptions[i]
        if (name is None or name == left) and mode(entry) == "exclusive" and offline_only(text):
            yield (f"{left}: offline work may fit --worker on a future acquire if independent. "
                   "Keep exclusive access if isolation or shared changes are needed.")
        for j in range(i + 1, len(entries)):
            other = entries[j]
            right = other["name"]
            if name is not None and name not in (left, right):
                continue
            if entry.get("session") and entry["session"] == other.get("session"):
                def label(k):
                    state = "holding" if k < len(holders) else "waiting for"
                    return f"{entries[k]['name']} ({state} {mode(entries[k])})"
                yield (f"Same session: {label(i)} and {label(j)}. "
                       "Check whether both are needed and can be monitored.")
                continue
            if right in entry.get("shared", {}).get("guests", ()):
                continue
            # Only suggest sharing with a controller willing to coexist or offering help.
            if any(mode(e) != "editor" and not (mode(e) == "exclusive" and e.get("offer"))
                   for e in (entry, other)):
                continue
            if _ISOLATION.search(text) or _ISOLATION.search(descriptions[j]):
                continue
            scene_a, tests_a = topics(text)
            scene_b, tests_b = topics(descriptions[j])
            if scene_a and scene_b and scene_a.isdisjoint(scene_b):
                continue
            common = (scene_a & scene_b) or (tests_a & tests_b)
            if not common:
                continue
            if entry.get("offer"):
                action = f"{right} can use request with {left}'s offer"
            elif i < len(holders):
                action = f"{left} can offer observations to {right}"
            else:
                action = f"{left} and {right} can message about sharing a run"
            yield f"Possible shared test ({min(common)}): {action} if compatible. Only the controller operates {EDITOR}."



OWNER = "Owner"       # the sender of the pause and resume notes


def on_hold(q, e):
    """The owner's pause stops the editor and exclusive turns. A worker job on a copy goes on."""
    return bool(q.get("paused")) and mode(e) != "worker"


def told(q, h):
    """True when the pause note reached the holder's session: its watch or its check took it."""
    p = q["paused"]
    return h.get("told") == p["at"] or (h["since"] <= p["at"] and h.get("seen", 0) >= p["seq"])


def used(q, h, age):
    """The minutes of a turn without the owner's pauses."""
    minutes = age(h["since"]) - h.get("paused_minutes", 0)
    if on_hold(q, h):
        minutes -= min(age(h["since"]), age(q["paused"]["at"]))
    return max(0, minutes)


def pause(q, note, now):
    q["paused"] = dict(at=now)
    for h in active(q):
        if on_hold(q, h):
            post(q, OWNER, h["name"], note, now)
    q["paused"]["seq"] = q.get("sequence", 0)


def resume(q, note, now, age):
    for h in active(q):
        if on_hold(q, h):
            h["paused_minutes"] = round(h.get("paused_minutes", 0) + min(age(h["since"]), age(q["paused"]["at"])), 2)
            post(q, OWNER, h["name"], note, now)
    del q["paused"]


def eligible(q, ticket):
    earlier = active(q)
    for e in q["line"]:
        if e.get("ticket") == ticket:
            return not on_hold(q, e) and all(compatible(e, other) for other in earlier)
        if not on_hold(q, e):       # in a pause a worker may pass the turns that cannot start
            earlier.append(e)
    return False


def reserve(q, h):
    # The editor controller is always the holder, so the window and Nudge find it.
    if not q["holder"]:
        q["holder"] = h
    elif mode(h) == "worker":
        q["companion"] = h
    else:
        q["companion"], q["holder"] = q["holder"], h


def release(q, name):
    if q["holder"]["name"] == name:
        q["holder"] = q.pop("companion", None)
    else:
        del q["companion"]


def estimates(q, age):
    free = dict(editor=0, worker=0)
    result = {}
    for e in active(q) + q["line"]:
        keys = [mode(e)] if mode(e) in free else list(free)
        start = max(free[k] for k in keys)
        duration = e["minutes"]
        if "since" in e:
            duration = max(0, duration - used(q, e, age))
        else:
            result[e["name"]] = start
        for k in keys:
            free[k] = start + duration
    return result


def warnings(q, e, age):
    if "joined" in e and "pulse" in e and age(e["pulse"]) > 3:
        yield "waiter silent >3 min, verify status"
    if "since" in e:
        if used(q, e, age) > e["minutes"]:
            yield "over estimate"
        if "pulse" in e and age(e["pulse"]) > 3:
            yield "watch silent >3 min, verify status"
        elif "turn" in e and "pulse" not in e and age(e["since"]) > 3:
            yield "no watch seen, verify status"


def files(root, paths):
    result = {}
    for path in paths:
        p = (root / path).resolve()
        if not p.is_relative_to(root) or (p.exists() and not p.is_file()):
            raise SystemExit("Expected a project file: " + path)
        key = p.relative_to(root).as_posix()
        try:
            with p.open("rb") as f:
                digest = hashlib.sha256()
                for block in iter(lambda: f.read(1024*1024), b""):
                    digest.update(block)
                result[key] = digest.hexdigest()
        except FileNotFoundError:
            result[key] = None
    return result


def intentions(q):
    for name, entry in q.get("intentions", {}).items():
        if entry["until"] > time.time():
            yield name, entry


def overlaps(q, name, paths):
    keys = {p.casefold() for p in paths}
    for other, entry in intentions(q):
        if other != name:
            for path in entry["files"]:
                if path.casefold() in keys:
                    yield other, path


def post(q, sender, target, text, now):
    messages = q.setdefault("messages", [])
    seq = q["sequence"] = q.get("sequence", 0) + 1
    messages.append(dict(id=seq, at=now, sender=sender, target=target, text=text))
    del messages[:-100]


def inbox(q, name, after=0):
    return [m for m in q.get("messages", []) if m["id"] > after
            and m["target"] in (name, "*") and m["sender"] != name]


def display(m):
    return "#{id} {at} {sender} -> {target}: {text}".format(**m)


def close_shared(q, holder, status, result, when):
    item = holder.pop("shared", None)
    if item:
        history = q.setdefault("shared_history", [])
        history.append(dict(item, status=status, result=result, ended=when))
        del history[:-100]


def report_shared(q, args, sid, when, clean):
    """Controller reports only. Never post a message or change access."""
    _, name, *rest = args
    h = held(q, name)
    if not h or mode(h) == "worker" or (h.get("session") and h["session"] != sid):
        raise SystemExit("Only the current editor controller can report shared work.")
    if len(rest) < 2 or not clean(rest[1]):
        raise SystemExit("Use shared HOST test|batch DESCRIPTION GUEST... or shared HOST finish|cancel RESULT")
    action, detail, *guests = rest
    if action in ("finish", "cancel") and not guests:
        if not h.get("shared"):
            raise SystemExit("No shared work in progress.")
        close_shared(q, h, "Completed" if action == "finish" else "Cancelled", clean(detail), when)
        return
    if action not in ("test", "batch") or not guests:
        raise SystemExit("Use shared HOST test|batch DESCRIPTION GUEST...")
    if h.get("shared"):
        raise SystemExit("A shared activity is already open. Finish or cancel it first.")
    guests = list(dict.fromkeys(g.strip() for g in guests))
    own_names = {e["name"].casefold() for e in active(q) + q["line"]
                 if sid and e.get("session") == sid}
    own_names.add(name.casefold())
    if any(not g or g == "*" or g.casefold() in own_names for g in guests):
        raise SystemExit("Give the other participating sessions' queue names.")
    h["shared"] = dict(host=name, guests=guests, kind=action, detail=clean(detail), started=when)


def shared_label(item):
    kind = "Shared test" if item["kind"] == "test" else "Combined changes"
    return kind + "  ·  " + " + ".join([item["host"], *item["guests"]])



def board(q):
    for h in active(q):
        if h.get("shared"):
            yield "In progress: " + shared_label(h["shared"]) + " - " + h["shared"]["detail"]
        if h.get("offer"):
            yield h["name"] + " offers: " + h["offer"]
    for name, entry in intentions(q):
        yield "%s [%s] %s: %s" % (name, entry["at"], entry["area"], ", ".join(entry["files"]))
    for m in q.get("messages", [])[-5:]:
        yield display(m)


def coordinate(q, args, paths, now, clean):
    cmd, name, *rest = args
    h = held(q, name)
    if cmd == "intent" and len(rest) >= 2:
        q["intentions"] = dict(intentions(q))
        q["intentions"][name] = dict(files=paths, area=clean(rest[0]), at=now, until=time.time()+86400)
        for other, path in overlaps(q, name, paths):
            text = "Possible overlap on " + path
            print(text + " with " + other)
            post(q, name, other, text, now)
    elif cmd == "clear" and not rest:
        q.get("intentions", {}).pop(name, None)
    elif cmd == "offer" and len(rest) == 1:
        if not h or mode(h) == "worker":
            raise SystemExit("Only the editor controller can offer a shared observation or batch.")
        h["offer"] = "" if rest[0] == "off" else clean(rest[0])
    elif cmd == "request" and len(rest) == 2:
        host = held(q, rest[0])
        if not host or not host.get("offer"):
            raise SystemExit("No active offer. Check show.")
        post(q, name, rest[0], clean("Request for " + host["offer"][:70] + ": " + rest[1]), now)
    elif cmd == "message" and len(rest) == 2:
        post(q, name, rest[0], clean(rest[1]), now)
    elif cmd == "announce" and len(rest) == 1:
        post(q, name, "*", clean(rest[0]), now)
    else:
        raise SystemExit("Check coordination command arguments in GUIDE.md")
    print("Updated coordination board. No change to permissions.")


def verify(q, name, root):
    entry = dict(intentions(q)).get(name)
    if not entry:
        raise SystemExit("No current file intention for " + name)
    original = entry["files"]
    for other, path in overlaps(q, name, original):
        print("Possible overlap with %s on %s" % (other, path))
    current = files(root, original)
    changed = [p for p in original if current.get(p) != original[p] or p not in current]
    if changed:
        raise SystemExit("Changed since intent. Reconcile before applying: " + ", ".join(changed))
    print("Declared files unchanged. This does not grant editor access.")
