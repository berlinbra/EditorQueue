# Editor Queue

**One game editor, many AI coding sessions, no collisions.**

You run several Claude Code or Codex sessions on one game. They all want the same open editor. One session recompiles
while another one tests, and both lose their work. Editor Queue gives them turns, and a small window shows you who has
the editor, who waits, and which session needs you.

![The Editor Queue window](docs/window.png)

- **Turns.** Sessions join a line, wait and take over on their own. No server and no account: a few files in your project.
- **Two lanes.** A heavy job on a separate copy can run beside the session that holds the editor.
- **Teamwork.** Sessions can share one test run, send short messages and warn each other about the same file.
- **Nudge.** One click asks the session that holds the editor to hand it back if it is done.
- **Pause.** One click keeps the editor for you. Sessions stop using it, keep their places and do other work until you
  press Resume. The window tells you when the session that had the editor knows.
- **Worktrees.** Sessions in linked Git worktrees use the same line. A project without Git works too.

## Engines

Unity, Unreal Engine, Godot, GameMaker, Defold, Cocos Creator, O3DE, CRYENGINE, Flax, Stride, RPG Maker and Roblox Studio
are detected from the project files. Any other editor works with the `custom` setting.

The queue never talks to the engine. The engine setting only changes the names of the editor and of the files that need
a turn. It was built and used on a Unity project. The other engines have automatic tests for detection and wording, but
no real use yet. Reports are welcome.

## Install

You need Python 3.9 or newer. Nothing else.

```
git clone https://github.com/berlinbra/EditorQueue.git
python EditorQueue/install.py path/to/your/game --rules
```

This makes a `.editor-queue` folder in your project. `--rules` adds a short block to the project's `CLAUDE.md` and
`AGENTS.md`, so that your sessions know the queue. Leave it out to see the block and paste it yourself. Commit the folder:
its own `.gitignore` keeps the live state out. To update, run the same command again.

Open the window (Windows only):

```
pythonw .editor-queue/queue_widget.pyw
```

The queue itself is plain Python and also runs on Linux. macOS should work, but it is not tested yet.

## How it looks to a session

```
$ python .editor-queue/editorq.py acquire "Menu 491c" 5 "Checking the pause menu" --editor
joined at place 1
YOUR TURN: 5 minutes, from 14:02

$ python .editor-queue/editorq.py done "Menu 491c" "Game stopped. Scene restored."
done after 4 minutes
```

(Shortened.) All commands and rules are in [GUIDE.md](editor-queue/GUIDE.md).

The queue depends on sessions that follow the rules. It cannot stop a session that ignores them.

## Settings

`.editor-queue/config.json` holds the engine. Add a value to replace a built-in one:

| Key | Meaning | Example |
| --- | --- | --- |
| `engine` | The engine words to use | `"godot"` |
| `name` | The project name in the window | `"My Game"` |
| `editor` | The shared program | `"the level editor"` |
| `shared` | What only the turn holder may change | `["Content", "Source"]` |
| `scenes` | File types that name a scene | `["umap"]` |
| `sessions` | Show the Continuing and Done lists | `false` |

## Privacy

Everything stays on your computer. The queue and the window make no network requests. For the Continuing and Done lists,
the window reads the session records and logs of the Claude desktop app for this project. It never changes them. Set
`"sessions": false` to turn this off. Those files are not a public interface, so an app update can make the lists empty.

## Tests

```
python -m unittest discover tests
```

## Licence

MIT. See [LICENSE](LICENSE).

---

Made by **Doodle Drift Games**. We built this to make our own game.
