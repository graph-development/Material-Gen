"""Where your presets and palettes are kept.

Not in the extension's own user folder: Blender deletes that on uninstall, and it depends on
which repository the add-on came from. Blender's config folder survives both, and Blender copies
it to each new version. A folder of your own can be chosen in the add-on's Preferences.
"""

import glob
import json
import os
import shutil
import time

import bpy

from . import gt_updates
from . import links

PACKAGE = __package__
DEFAULT = "graph_team/materials_gen"
PARTS = ("presets", "camo", "brands")                 # sub-folders we own
PART_OF = {"presets.json": "presets", "palettes.json": "camo", "brands.json": "brands"}
MARKER = ".migrated_from_extension_folder"
# files that hold several entries: merged entry by entry, never replaced as a whole
MERGED = {"presets.json": "presets", "palettes.json": None, "brands.json": None}
AWAY = "saved_while_away.json"      # what was saved in the default folder because the chosen one was not there
_again = 0.0                        # when to try once more to move that over


def default_root():
    return bpy.utils.user_resource('CONFIG', path=DEFAULT, create=True)


def preferences():
    addon = bpy.context.preferences.addons.get(PACKAGE)
    return addon.preferences if addon else None


def _usable(path):
    try:
        os.makedirs(path, exist_ok=True)
        probe = os.path.join(path, ".materials_gen_write_test")
        with open(probe, "w") as f:
            f.write("ok")
        os.remove(probe)
        return True
    except OSError:
        return False


def custom_root():
    """The chosen folder as an absolute path, or '' when none is set."""
    prefs = preferences()
    path = prefs.folder.strip() if prefs else ""
    return os.path.abspath(bpy.path.abspath(os.path.expanduser(path))) if path else ""


def problem():
    """Why the chosen folder is not used, or ''."""
    path = custom_root()
    return f"Cannot write to {path}; using the default folder" if path and not _usable(path) else ""


def root():
    path = custom_root()
    if path and _usable(path):
        bring_home(path)
        return path
    migrate()
    return default_root()


def folder(part):
    path = os.path.join(root(), part)
    os.makedirs(path, exist_ok=True)
    return path


# ------------------------------------------------------------------ reading and changing what is saved

def read(path):
    """The entries in a file, or None when there is no file yet. Never changes the file.
    Raises ValueError when it is damaged, and OSError when it cannot be opened right now."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return None
    key = MERGED.get(os.path.basename(path))
    if not isinstance(data, dict) or key and not isinstance(data.get(key), list):
        raise ValueError("it has another form than expected")
    return data


def change(path, edit, saved=()):
    """Change some entries of a file: read it again, let edit(data) change them, write it whole. Everything else in it
    stays, also what another Blender saved meanwhile and what this version cannot read. saved: the entries that are new.
    A damaged file is kept under another name. One that cannot be opened raises OSError, and nothing is written."""
    key = MERGED.get(os.path.basename(path))
    try:
        data = read(path)
    except ValueError as e:
        n = 1
        while os.path.exists(f"{path}.broken{n}"):
            n += 1
        os.replace(path, f"{path}.broken{n}")
        print(f"Material Gen: {path} could not be read ({e}); kept as {path}.broken{n}")
        data = None
    if data is None:
        data = {key: []} if key else {}
    edit(data)
    _write_json(path, data)
    _remember(path, saved)
    return data


def _write_json(path, data):
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1, ensure_ascii=False)
    os.replace(path + ".tmp", path)     # never leaves a half-written file


def free_name(name, taken):
    """name, or 'name 2', 'name 3' ... when it is taken."""
    taken = {str(t).lower() for t in taken}
    out, n = name, 2
    while out.lower() in taken:
        out, n = f"{name} {n}", n + 1
    return out


# ------------------------------------------------------------------ while the chosen folder is away

def away():
    """What to add to the message after saving while the chosen folder cannot be reached, or ''."""
    return (" in Blender's own folder, because your Presets Folder cannot be reached. "
            "It moves over when the folder is back") if problem() else ""


def _remember(path, saved):
    home, mine = os.path.normpath(default_root()), os.path.normpath(custom_root() or default_root())
    if not saved or home == mine or os.path.normpath(path).startswith(mine + os.sep):
        return
    note, name = os.path.join(home, AWAY), os.path.basename(path)
    try:
        data = read(note) or {}
    except (OSError, ValueError):
        data = {}
    data[name] = sorted({*data.get(name, ()), *saved})
    _write_json(note, data)


def bring_home(path):
    """The chosen folder is there again: move in what was saved in the default folder meanwhile. Nothing in it is
    replaced: an entry whose name is taken gets a number."""
    global _again
    home = default_root()
    note = os.path.join(home, AWAY)
    if not os.path.exists(note) or os.path.normpath(home) == os.path.normpath(path) or time.time() < _again:
        return
    _again = time.time() + 30           # if it fails: not again at every redraw
    try:
        todo = read(note) or {}
        for name in list(todo):
            if name in PART_OF:
                _move_in(os.path.join(home, PART_OF[name]), os.path.join(path, PART_OF[name]), name, todo[name])
            del todo[name]
            _write_json(note, todo)
        os.remove(note)
        _again = 0.0
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as e:
        print("Material Gen: could not move what was saved while your folder was away:", e)


def _move_in(src, dst, name, keys):
    here, key, pictures = read(os.path.join(src, name)), MERGED[name], []
    if here is None:
        return

    def look(preset):
        return {k: v for k, v in preset.items() if k != "id"}

    def edit(data):
        if key is None:
            for k in keys:
                if k in here and data.get(k) != here[k]:
                    data[free_name(k, data)] = here[k]
            return
        there = [p for p in data[key] if isinstance(p, dict)]
        for p in here[key]:
            if not isinstance(p, dict) or p.get("id") not in keys or look(p) in map(look, there):
                continue
            ids, pid, n = {q.get("id") for q in there}, p["id"], 2
            while pid in ids:
                pid, n = f"{p['id'][:58]}_{n}", n + 1
            new = {**p, "id": pid, "name": free_name(p["name"], [q.get("name") for q in there])}
            pictures.append((p["id"], pid))
            there.append(new)
            data[key].append(new)
        data["format"] = max(data.get("format", 1), here.get("format", 1))
    os.makedirs(dst, exist_ok=True)
    change(os.path.join(dst, name), edit)
    for old, new in pictures:
        a, b = (os.path.join(d, "thumbnails", pid + ".png") for d, pid in ((src, old), (dst, new)))
        if os.path.isfile(a):
            os.makedirs(os.path.dirname(b), exist_ok=True)
            shutil.copy2(a, b)


# ------------------------------------------------------------------ copying

def _read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _merge(src, dst, key):
    """Add the entries of src that dst lacks. Returns False when either file is unreadable."""
    a, b = _read_json(src), _read_json(dst)
    if key is None:
        if not isinstance(a, dict) or not isinstance(b, dict):
            return False
        new = {k: v for k, v in a.items() if k not in b}
        if new:
            _write_json(dst, {**b, **new})
        return True
    if not isinstance(a, dict) or not isinstance(b, dict) or not isinstance(b.get(key), list):
        return False
    have = {p.get("id") for p in b[key] if isinstance(p, dict)}
    new = [p for p in a.get(key, []) if isinstance(p, dict) and p.get("id") not in have]
    if new:
        b[key] = b[key] + new
        b["format"] = max(b.get("format", 1), a.get("format", 1))
        _write_json(dst, b)
    return True


def copy_missing(src_root, dst_root):
    """Copy our parts from one root to another. Nothing in dst_root is ever overwritten."""
    copied = 0
    for part in PARTS:
        base = os.path.join(src_root, part)
        for here, _dirs, files in os.walk(base):
            out = os.path.join(dst_root, part, os.path.relpath(here, base))
            for name in files:
                if name.startswith("._") or name.endswith((".tmp", ".DS_Store")):
                    continue
                src, dst = os.path.join(here, name), os.path.join(out, name)
                os.makedirs(out, exist_ok=True)
                if not os.path.exists(dst):
                    shutil.copy2(src, dst)
                    copied += 1
                elif name in MERGED and not os.path.samefile(src, dst):
                    copied += _merge(src, dst, MERGED[name])
    return copied


def old_roots():
    """Extension user folders of earlier versions, from any repository."""
    roots = []
    try:
        roots.append(bpy.utils.extension_path_user(PACKAGE, create=False))
    except (ValueError, OSError):
        pass
    name = PACKAGE.rpartition(".")[2]
    top = bpy.utils.user_resource('EXTENSIONS', path=".user")
    roots += sorted(glob.glob(os.path.join(glob.escape(top), "*", name)))
    seen, out = set(), []
    for r in roots:
        r = os.path.normpath(r)
        if r not in seen and os.path.isdir(r):
            seen.add(r)
            out.append(r)
    return out


def migrate():
    """Once: bring presets and palettes over from the old extension folders."""
    dst = default_root()
    marker = os.path.join(dst, MARKER)
    if os.path.exists(marker):
        return 0
    copied = sum(copy_missing(src, dst) for src in old_roots())
    with open(marker, "w") as f:
        f.write("Presets and palettes were copied here once from the extension's old folders.\n")
    if copied:
        print(f"Material Gen: moved {copied} preset/palette file(s) to {dst}")
    return copied


def adopt_custom():
    """When a folder of your own is set, start it with what the default folder has."""
    path = custom_root()
    if path and _usable(path) and os.path.normpath(path) != os.path.normpath(default_root()):
        migrate()
        return copy_missing(default_root(), path)
    return 0


# ------------------------------------------------------------------ preferences

def _folder_changed(self, context):
    from . import brands, library, ops
    adopt_custom()
    library.load()
    brands.reload(ops.state(context))


class MATGEN_AP_preferences(bpy.types.AddonPreferences):
    bl_idname = PACKAGE

    folder: bpy.props.StringProperty(
        name="Presets Folder", subtype='DIR_PATH', update=_folder_changed,
        description="Where your presets and palettes are saved, for example a synced or shared folder. "
                    "Empty uses Blender's config folder, which survives updates and reinstalls")

    def draw(self, context):
        layout = self.layout
        layout.prop(self, "folder")
        bad = problem()
        if bad:
            layout.label(text=bad, icon='ERROR')
        row = layout.row()
        row.enabled = False
        row.label(text="In use: " + root(), icon='FILE_FOLDER')
        gt_updates.draw_preferences(layout)
        links.guide_button(layout)
        links.help_button(layout)


def register():
    bpy.utils.register_class(MATGEN_AP_preferences)
    try:
        migrate()
    except OSError as e:
        print("Material Gen: could not move old presets:", e)


def unregister():
    bpy.utils.unregister_class(MATGEN_AP_preferences)
