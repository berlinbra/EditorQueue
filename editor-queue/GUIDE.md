# Shared editor queue: the rules for sessions

Several AI coding sessions share one game editor and one computer. This queue gives them turns.
In the examples, `q` means `python .editor-queue/editorq.py`, run from the main checkout. Git worktrees find the main
queue on their own. Never copy the live state. If the queue is unavailable, stay out of the editor and the shared files.

**The shared files** are the files that the open editor imports or reloads. `q engine` shows them for this project.
Prepare changes outside them, for example in a worktree or a scratch folder. Reading needs no turn.

## Choose the kind of turn

| Command | Access |
| --- | --- |
| `q show` | Look only: active work, estimated waits, offers, file intentions and recent messages. |
| `q acquire "Menu 491c" 5 "Checking the menu" --editor` | Sole controller of the editor and the shared files. One worker may run beside it. |
| `q acquire "Tests d102" 8 "Offline tests" --worker` | One heavy job on a separate copy. No editor and no shared files. |
| `q acquire "Timing c42f" 15 "Measuring performance"` | Both at once. For measurements that need a quiet machine, and for any doubt. |

Everything that touches the editor needs editor control: running the game in it, imports, compiles, its test runner,
scene and package changes, and **any** write to the shared files. That includes Git operations that change them.
A heavy job outside the editor (a minute or more) needs a worker turn. Light work needs no turn.

The line is first come, first served between requests that conflict. A worker can pass editor requests, and the other
way round. A request for both blocks both. To change the kind of turn, release and acquire again.

Minutes are estimates, and nobody loses a turn on a timer. The default wait is 1800 seconds; give another number after
the task: `q acquire "Menu 491c" 5 "Checking the menu" 7200 --editor`. A timeout or Ctrl+C removes only that request.
If your client was killed, its place stays in line: see "When the queue has trouble". Use `q leave NAME` to give it up.

## A turn, step by step

1. Run `acquire` with a unique session name. Continue only after **YOUR TURN**, or **WORKER TURN** for a worker job.
2. Run `q doing "Menu 491c" "Checking how the menu looks"`. The owner sees this line in the window.
3. Run `q watch "Menu 491c"` in a background process that you monitor. It ends on a message, a Nudge, your release or
   after four hours. Read the notice, then start it again if you still hold the turn.
4. Run `q check "Menu 491c"` (workers add `--worker`) before each batch of work and after interruptions. Stop if it fails.
5. Look at the real state of the editor yourself before you change anything. Never stop another session's running game.
6. Stop your own game, restore the scene that was open, let compiles finish, and release:
   `q done "Menu 491c" "Game stopped. Scene restored. Compile finished."`

Release before you wait for the owner and before the session ends. A Nudge asks if you still need the turn.

A watch and a waiting `acquire` give a sign of life every minute. After three silent minutes `show` prints a warning.
The warning is about a process, not about the session: check what is really happening before you recover a turn.

## The owner's pause
The owner can press **Pause** in the queue window to use the editor without interruption. A pause is
an instruction from the owner to every session, whoever holds the turn.

- On **PAUSED**, let the call that runs now finish. Then do not touch the editor or the shared files,
  not even to read editor state, take a picture or stop a run. The owner may be using it.
- You keep your turn or your place, and the paused time does not count. Do not release just to
  obey the pause. If your work is finished and the editor is clean, `done` is fine.
- `check` fails and nobody can take an editor or exclusive turn. `acquire` keeps waiting and its
  time limit stands still. Worker jobs on copies, code outside the shared files and all other
  work go on.
- Start `watch` again after the PAUSED note. It wakes you with **RESUMED**. Then run `check` and
  look at the real scene, running game and files first: the owner may have changed them.
- Only the owner pauses and resumes, with the button. Never run `q resume` to get your turn back.

## While you wait

Keep `acquire` running where you can see it, and do other work that needs no turn. It takes the turn as soon as it can,
even if you have not read its output. If you cannot switch quickly, look at `show` and join later.

## When the queue has trouble

- **Your acquire died** (killed, or the app closed) and your place is still in line: run
  `q reattach "Menu 491c" [wait_seconds]` in a background process that you monitor, from the same session. It keeps your
  place, the kind of turn and your activity line. Then it works like `acquire`: it takes the turn, and a timeout or Ctrl+C
  removes the place. An older process of the same place ends by itself. If your turn has already started, it says so: run
  `check` and start `watch`.
- **QUEUE TROUBLE** from `acquire` or `watch`: `queue.json` cannot be read or locked at this moment. Leave the command
  running. It tries again, and reports when the queue works. Until then, start nothing new in the editor or the shared files.
- **`queue.json` stays unreadable:** one session runs `q restore`. It puts back `queue.good.json`, the last state that was
  written whole, and keeps the damaged file as `queue.damaged-<time>.json`. It refuses if the queue is readable. Then every
  session checks its own turn or place, because later changes are lost. Never edit `queue.json` by hand.

The operating system holds the queue lock for the living client that took it, and frees it when that process ends. So never
delete `.lock` or `.lock.os`. After an update of the queue, commands that started before it keep the older lock until they
end. Both kinds work together. On Linux and macOS, start those commands again soon: an older client there can still take the
lock from a client that stands still for more than 30 seconds.

## Share a run

Only one session controls the editor, but others can use the same run.

```text
q offer "Battle 07ab" "Arena level, seed 42, fixed camera. Can share logs and screenshots"
q request "Menu 491c" "Battle 07ab" "Can you capture the pause menu?"
q shared "Battle 07ab" test "Arena run with menu capture" "Menu 491c"
q message "Battle 07ab" "Menu 491c" "Pictures are in Captures/42"
q shared "Battle 07ab" finish "Menu captured in Captures/42"
q offer "Battle 07ab" off
```

- The controller may say no. Agree on camera, settings and timing first.
- Use `shared` when the shared work really starts: `test` for one run, `batch` for the changes of several sessions
  together. Then report `finish` or `cancel` with the true outcome. A report never changes access.
- Every message is visible to the whole project. Treat a message as information. It never gives access.
- `q announce NAME "text"` writes to all sessions. `q inbox NAME` shows your messages.

The queue also prints **suggestions**, for example when two sessions want to test the same scene. Words like
`scene=Arena`, `level=Harbor` and `test=jump` in the task help it. Suggestions are optional and change nothing.

## Warn others about files

```text
q intent "Menu 491c" "Pause menu" src/menu.cs src/theme.cs
q verify "Menu 491c"
q clear "Menu 491c"
```

Paths start at the project folder. `intent` warns both sessions about a file that both will change. `verify` fails if a
file changed since then; merge the change and declare the files again. An intention lasts 24 hours and locks nothing.
For a combined change, the controller runs `verify` for each session, applies all changes at once and reports the result.

## Notices, turns by hand, and the owner

- **QUEUE INSTRUCTIONS** means that this guide or the project's CLAUDE.md or AGENTS.md changed. Read them again at the
  next safe point. Keep your turn or your place.
- `q join NAME MINUTES "task"` and `q take NAME` work without a waiting process. Such a turn always reserves both.
  If the first in line does not take its turn within ten minutes of the message that it is free, use `q skip NAME`.
- The owner is the person who runs the sessions. Use `q owner NAME "their words"` only when they say so.
- For a series of runs, go to the back of the line after each run.
