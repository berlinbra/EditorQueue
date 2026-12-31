"""Put the editor queue into a game project, or update it there.

    python install.py PATH_TO_PROJECT [--engine NAME] [--rules]

--engine   use this engine instead of the detected one
--rules    write the rules for the AI sessions into the project's CLAUDE.md and AGENTS.md
           (both are made when the project has neither; without this flag the rules are only printed)

An update keeps config.json, the queue and its log.
"""
import argparse
import json
import re
import shutil
import sys
from pathlib import Path

SOURCE = Path(__file__).resolve().parent / "editor-queue"
sys.path.insert(0, str(SOURCE))
from project import ENGINES, FOLDER, detect, load

FILES = ("editorq.py", "coordination.py", "project.py", "queue_widget.pyw", "GUIDE.md")
IGNORE = "queue.json\nqueue.good.json\nqueue.damaged-*.json\nnudge.json\nlog.jsonl\n.lock\n.lock.os\n*.tmp\n__pycache__/\n"
START, END = "<!-- editor-queue:start -->", "<!-- editor-queue:end -->"
RULES = """{start}
## Shared editor queue ({label})

Several AI sessions share {editor}. Only the session that holds the turn may operate it or change
the shared files: {shared}.

- Read `{folder}/GUIDE.md` in the main checkout before the first turn. On a QUEUE INSTRUCTIONS notice, read it again.
- Take a turn: `python {folder}/editorq.py acquire "<unique session name>" <minutes> "<task>" --editor`.
  Continue only after YOUR TURN. Use `--worker` for a heavy job on a separate copy, and no flag for a quiet machine.
- Then run `doing NAME "<one short plain line>"`, and run `watch NAME` in the background.
- Run `check NAME` before each batch of editor work and after each interruption. Stop if it fails.
- On PAUSED, the owner uses the editor: do not touch it or the shared files until RESUMED. Do other work. Keep your turn.
- Run `done NAME "<handoff note>"` as soon as the work is done, before you wait for the user, and before the session ends.
- Never stop another session's running game. Never edit `queue.json` by hand.
- Reading files needs no turn. While you wait, do other work that needs no turn.
{end}"""


def rules(engine):
    return RULES.format(start=START, end=END, folder=FOLDER, label=engine["label"], editor=engine["editor"],
                        shared=", ".join(engine["shared"]))


def write_rules(path, block):
    """Add the block at the end of the file, or replace the block that is there. Nothing else changes."""
    old = path.read_bytes().decode("utf-8") if path.exists() else ""
    line = "\r\n" if "\r\n" in old else "\n"
    block = block.replace("\n", line)
    pattern = re.compile(re.escape(START) + ".*?" + re.escape(END), re.S)
    if pattern.search(old):
        new = pattern.sub(lambda _: block, old, count=1)
    else:
        new = (old.rstrip() + line * 2 if old.strip() else "") + block + line
    path.write_bytes(new.encode("utf-8"))


def install(project, engine=None, with_rules=False):
    project = Path(project).resolve()
    if not project.is_dir():
        raise SystemExit("There is no folder " + str(project))
    target = project / FOLDER
    config = target / "config.json"
    settings = json.loads(config.read_text(encoding="utf-8-sig")) if config.exists() else {}
    settings["engine"] = engine or settings.get("engine") or detect(project)
    target.mkdir(exist_ok=True)
    for name in FILES:
        shutil.copyfile(SOURCE / name, target / name)
    (target / ".gitignore").write_text(IGNORE, encoding="utf-8")
    config.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")
    words = load(target, project)
    block = rules(words)
    print("Installed in %s" % target)
    print("Engine: %s. Shared files: %s." % (words["label"], ", ".join(words["shared"])))
    if with_rules:
        guides = [project / n for n in ("CLAUDE.md", "AGENTS.md")]
        for path in [p for p in guides if p.exists()] or guides:
            write_rules(path, block)
            print("Rules written to %s" % path)
    else:
        print("\nPut these rules in CLAUDE.md and AGENTS.md, or run this again with --rules:\n\n" + block)
    print("\nOpen the window (Windows): pythonw %s" % (target / "queue_widget.pyw"))


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="replace")
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("project")
    p.add_argument("--engine", choices=ENGINES)
    p.add_argument("--rules", action="store_true")
    a = p.parse_args()
    install(a.project, a.engine, a.rules)
