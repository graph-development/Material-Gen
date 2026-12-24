"""Where your presets and palettes are kept.

Not in the extension's own user folder: Blender deletes that on uninstall, and it depends on
which repository the add-on came from. Blender's config folder survives both, and Blender copies
it to each new version. A folder of your own can be chosen in the add-on's Preferences.
"""

import glob
import json
import os
import shutil

import bpy

from . import gt_updates
from . import links

PACKAGE = __package__
DEFAULT = "graph_team/materials_gen"
PARTS = ("presets", "camo", "brands")                 # sub-folders we own
MARKER = ".migrated_from_extension_folder"
# files that hold several entries: merged entry by entry, never replaced as a whole
MERGED = {"presets.json": "presets", "palettes.json": None, "brands.json": None}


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
        return path
    migrate()
    return default_root()


def folder(part):
    path = os.path.join(root(), part)
    os.makedirs(path, exist_ok=True)
    return path


# ------------------------------------------------------------------ copying

def _read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _write_json(path, data):
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1, ensure_ascii=False)
    os.replace(path + ".tmp", path)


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
    brands.load()
    brands.show(ops.state(context))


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
        links.help_button(layout)


def register():
    bpy.utils.register_class(MATGEN_AP_preferences)
    try:
        migrate()
    except OSError as e:
        print("Material Gen: could not move old presets:", e)


def unregister():
    bpy.utils.unregister_class(MATGEN_AP_preferences)
