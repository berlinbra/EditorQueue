"""Where the queue lives and which game engine the project uses.

The engine only changes words and hints: the names of the shared folders, the name of the editor and the scene file
types. The queue itself never talks to an engine, so any tool that only one session can use at a time will work.
Set the engine in config.json beside this file. Without a config, the project files decide.
"""
import json
import os
import subprocess
from pathlib import Path

FOLDER = ".editor-queue"
MADE_BY = "Doodle Drift Games"
MADE_BY_LINK = ""       # a web address here makes the credit in the window a link

# editor: the program that sessions share.
# shared: what only the controller may write, because the open editor imports or reloads it.
# scenes: file types that name a scene, level, map or room in a task description.
# find:   files in the project folder that identify the engine.
ENGINES = {
    "unity": dict(label="Unity", editor="the Unity editor", scenes=["unity"],
                  shared=["Assets", "Packages", "ProjectSettings"],
                  find=["ProjectSettings/ProjectVersion.txt"]),
    "unreal": dict(label="Unreal Engine", editor="the Unreal editor", scenes=["umap"],
                   shared=["Content", "Config", "Source", "Plugins"], find=["*.uproject"]),
    "godot": dict(label="Godot", editor="the Godot editor", scenes=["tscn", "scn"],
                  shared=["every file under the project folder"], find=["project.godot"]),
    "gamemaker": dict(label="GameMaker", editor="GameMaker", scenes=[],
                      shared=["every file under the project folder"], find=["*.yyp"]),
    "defold": dict(label="Defold", editor="the Defold editor", scenes=["collection"],
                   shared=["every file under the project folder"], find=["game.project"]),
    "cocos": dict(label="Cocos Creator", editor="Cocos Creator", scenes=["scene"],
                  shared=["assets", "settings", "extensions"], find=[]),
    "o3de": dict(label="O3DE", editor="the O3DE editor", scenes=[],
                 shared=["Assets", "Levels", "Gem", "Registry"], find=[]),
    "cryengine": dict(label="CRYENGINE", editor="the CRYENGINE Sandbox editor", scenes=["level", "cry"],
                      shared=["Assets", "Code"], find=["*.cryproject"]),
    "flax": dict(label="Flax", editor="the Flax editor", scenes=["scene"],
                 shared=["Content", "Source"], find=["*.flaxproj"]),
    "stride": dict(label="Stride", editor="Stride Game Studio", scenes=["sdscene"],
                   shared=["every asset and resource folder"], find=["*.sdpkg", "*/*.sdpkg"]),
    "rpgmaker": dict(label="RPG Maker", editor="RPG Maker", scenes=[],
                     shared=["data", "js", "img", "audio"], find=["*.rmmzproject", "*.rpgproject"]),
    "roblox": dict(label="Roblox Studio", editor="Roblox Studio", scenes=["rbxl", "rbxlx"],
                   shared=["the open place", "every synced source folder"],
                   find=["*.rbxl", "*.rbxlx", "default.project.json"]),
    "custom": dict(label="Custom", editor="the editor", scenes=[],
                   shared=["every file the editor imports"], find=[]),
}


def package(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def detect(root):
    """The engine of the project in this folder, or "custom"."""
    root = Path(root)
    for key, engine in ENGINES.items():
        if any(next(root.glob(pattern), None) for pattern in engine["find"]):
            return key
    if "creator" in package(root / "package.json"):
        return "cocos"
    if "project_name" in package(root / "project.json"):
        return "o3de"
    return "custom"


def main_directory(here):
    """The queue folder of the main checkout. A linked Git worktree must never start a second line."""
    here = Path(here).resolve()
    top = next((p for p in here.parents if (p / ".git").exists()), None)
    if not top or (top / ".git").is_dir():
        return here
    try:
        found = subprocess.check_output(
            ["git", "rev-parse", "--path-format=absolute", "--git-dir", "--git-common-dir"],
            cwd=top, text=True, creationflags=0x08000000 if os.name == "nt" else 0)      # no console window
    except (OSError, subprocess.CalledProcessError):
        raise SystemExit("Cannot ask Git for the main checkout. Stop.")
    own, common = (Path(line).resolve() for line in found.splitlines())
    if own == common:           # a submodule, not a worktree
        return here
    main = common.parent / here.relative_to(top)
    if common.name != ".git" or not (main / "editorq.py").is_file():
        raise SystemExit("Cannot find the editor queue of the main checkout. Stop.")
    return main


def load(here, root):
    """The engine words for this project. Any value in config.json replaces the built-in one."""
    path = Path(here) / "config.json"
    config = package(path)
    if path.exists() and not config:
        raise SystemExit("Cannot read " + str(path))
    key = config.get("engine") or detect(root)
    if key not in ENGINES:
        raise SystemExit("Unknown engine in config.json: %s. Use one of %s." % (key, ", ".join(ENGINES)))
    return dict(ENGINES[key], sessions=True, **{"engine": key}) | {k: v for k, v in config.items() if k != "engine"}


DIRECTORY = main_directory(Path(__file__).parent)
HERE = str(DIRECTORY)
ROOT = DIRECTORY.parent
ENGINE = load(DIRECTORY, ROOT)
NAME = ENGINE.get("name") or ROOT.name
EDITOR = ENGINE["editor"]
SHARED = ", ".join(ENGINE["shared"])
