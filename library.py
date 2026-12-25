"""Preset storage. Built-ins are read from the extension; everything the user
saves or imports goes to Blender's per-extension user folder, never the install."""

import json
import math
import os
import re
import struct
import zipfile

import bpy

from . import storage
from .generators import EFFECTS, GENERATORS, LAYERED, MAX_LAYERS, VOLUMES

ASSETS = os.path.join(os.path.dirname(__file__), "assets")
FORMAT = 2          # 1: single materials, 2: may contain layers
MAX_JSON, MAX_THUMB, MAX_PRESETS = 4 * 2 ** 20, 4 * 2 ** 20, 2000
_ID = re.compile(r"[a-z0-9_]{1,64}")

presets = {}        # id -> preset; user presets have preset["user"] = True
trouble = ""        # why the user's presets cannot be shown, for the panel
_ids = set()        # every id in the user's file, also of presets this version cannot use
_icons = None


class PackError(Exception):
    pass


# ------------------------------------------------------------------ checking

def _number(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) and abs(x) < 1e6


def _value_ok(name, v):
    if "Color" in name:
        if isinstance(v, str):
            return re.fullmatch(r"#[0-9a-fA-F]{6}", v) is not None
        return isinstance(v, list) and len(v) in (3, 4) and all(map(_number, v))
    return _number(v)


def _values(raw, part):
    values = raw.get(part, {})
    if not isinstance(values, dict):
        raise ValueError(part)
    return {k: v for k, v in values.items() if len(k) <= 64 and _value_ok(k, v)}


def _clean_layer(raw):
    if (not isinstance(raw, dict) or raw.get("generator") not in GENERATORS or raw["generator"] in VOLUMES
            or not isinstance(raw.get("name"), str)):
        raise ValueError("layer")
    return {"name": raw["name"].strip()[:60] or "Layer", "generator": raw["generator"],
            "inputs": _values(raw, "inputs"), "mix": _values(raw, "mix")}


def category(preset):
    return LAYERED if preset.get("layers") else EFFECTS if preset.get("effects") else preset["generator"]


def same_look(a, b):
    return all(a.get(k) == b.get(k) for k in ("name", "generator", "inputs", "weathering", "layers", "effects"))


def clean(raw):
    """A safe copy of a preset read from disk, or None if it is not usable."""
    if not isinstance(raw, dict) or raw.get("generator") not in GENERATORS:
        return None
    pid, name = raw.get("id"), raw.get("name")
    if not isinstance(pid, str) or not _ID.fullmatch(pid) or not isinstance(name, str) or not name.strip():
        return None
    out = {"id": pid, "name": name.strip()[:60], "generator": raw["generator"]}
    try:
        out["inputs"], out["weathering"] = _values(raw, "inputs"), _values(raw, "weathering")
        layers = raw.get("layers", [])
        if not isinstance(layers, list) or len(layers) > MAX_LAYERS or (layers and raw["generator"] in VOLUMES):
            return None
        if layers:
            out["layers"] = [_clean_layer(x) for x in layers]
        effects = _values(raw, "effects")
        if effects and raw["generator"] not in VOLUMES:
            out["effects"] = effects
    except ValueError:
        return None
    return out


def _parse(text):
    data = json.loads(text)
    items = data.get("presets") if isinstance(data, dict) else None
    if not isinstance(items, list):
        raise ValueError("no preset list")
    if data.get("format", 1) > FORMAT:
        raise ValueError("made by a newer version of Material Gen")
    return [p for p in map(clean, items[:MAX_PRESETS]) if p]


# ------------------------------------------------------------------ files

def user_dir():
    return storage.folder("presets")


def _user_json():
    return os.path.join(user_dir(), "presets.json")


def thumb_path(preset):
    base = user_dir() if preset.get("user") else ASSETS
    return os.path.join(base, "thumbnails", preset["id"] + ".png")


def user_presets():
    return [p for p in presets.values() if p.get("user")]


def _format(items):
    # files without layers still open in the first version
    return 2 if any(isinstance(p, dict) and p.get("layers") for p in items) else 1


def _dump(items):
    items = [{k: v for k, v in p.items() if k != "user"} for p in items]
    return json.dumps({"format": _format(items), "presets": items}, indent=1, ensure_ascii=False)


def load():
    presets.clear()
    with open(os.path.join(ASSETS, "presets.json"), encoding="utf-8") as f:
        for p in _parse(f.read()):
            presets[p["id"]] = p
    refresh()


def _show(items):
    """Put the presets of the user's file into the list, in place of those that were there."""
    for p in user_presets():
        del presets[p["id"]]
    _ids.clear()
    _ids.update(str(p.get("id")) for p in items if isinstance(p, dict))
    for p in filter(None, map(clean, items[:MAX_PRESETS])):
        if p["id"] not in presets:
            presets[p["id"]] = dict(p, user=True)
    _load_icons()


def refresh():
    """Read My Presets again: another Blender may have changed them, or the folder is back. Changes no file.
    Returns False when the file is there but cannot be opened right now."""
    global trouble
    trouble = ""
    path = _user_json()
    try:
        _show((storage.read(path) or {"presets": []})["presets"])
    except OSError as e:
        trouble = "Your presets cannot be opened right now"
        print(f"Material Gen: {path} cannot be opened:", e)
        _load_icons()
        return False
    except ValueError as e:         # saving keeps a copy of it: see storage.change
        trouble = "Your presets file is damaged"
        print(f"Material Gen: {path} is damaged:", e)
        _show([])
    return True


def _change(edit, saved=()):
    """Let edit(items) change the user's file, and show what is in it then. Raises OSError."""
    global trouble

    def whole(data):
        items = data["presets"]
        edit(items)
        old = data.get("format", 1)
        data["format"] = old if isinstance(old, int) and old > FORMAT else _format(items)
    data = storage.change(_user_json(), whole, saved)
    trouble = ""
    _show(data["presets"])


def new_id(name, taken=()):
    base = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")[:48] or "preset"
    pid, n = "my_" + base, 2
    while pid in presets or pid in _ids or pid in taken:
        pid, n = f"my_{base}_{n}", n + 1
    return pid


def find_user(name):
    return next((p for p in user_presets() if p["name"].lower() == name.strip().lower()), None)


def thumb_target(pid):
    folder = os.path.join(user_dir(), "thumbnails")
    os.makedirs(folder, exist_ok=True)
    return os.path.join(folder, pid + ".png")


def _has_id(raw, pid):
    return isinstance(raw, dict) and raw.get("id") == pid


def add_user(preset):
    """Save a preset. One with the same id is replaced. Raises OSError."""
    preset = clean(preset)

    def edit(items):
        for n, p in enumerate(items):
            if _has_id(p, preset["id"]):
                items[n] = preset
                return
        items.append(preset)
    _change(edit, [preset["id"]])


def remove_user(pid):
    """Delete a preset. Returns False when another Blender has put something else in its place. Raises OSError."""
    shown = presets.get(pid)
    if not shown or not shown.get("user"):
        return False
    refresh()
    now = presets.get(pid)
    if now is None:
        return True
    if not same_look(now, shown):
        return False
    path = thumb_path(now)

    def edit(items):
        items[:] = [p for p in items if not _has_id(p, pid)]
    _change(edit)
    if os.path.isfile(path):
        os.remove(path)
    return True


# ------------------------------------------------------------------ packs

def export_pack(filepath, items):
    with zipfile.ZipFile(filepath, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("presets.json", _dump(items))
        for p in items:
            if os.path.isfile(thumb_path(p)):
                z.write(thumb_path(p), f"thumbnails/{p['id']}.png")


def _read(z, name, limit):
    """Read one member without trusting the size written in the archive."""
    with z.open(name) as f:
        data = f.read(limit + 1)
    if len(data) > limit:
        raise PackError(f"{name} is too large")
    return data


def _png_ok(data):
    if data[:8] != b"\x89PNG\r\n\x1a\n" or len(data) < 33:
        return False
    w, h = struct.unpack(">II", data[16:24])
    return 0 < w <= 1024 and 0 < h <= 1024


def import_pack(filepath):
    """Returns (added, already there). Nothing in the zip chooses where a file is written."""
    refresh()
    new, skipped, pictures = [], 0, []
    try:
        with zipfile.ZipFile(filepath) as z:
            names = set(z.namelist())
            if "presets.json" not in names:
                raise PackError("not a Material Gen pack (no presets.json)")
            items = _parse(_read(z, "presets.json", MAX_JSON).decode("utf-8"))
            if not items:
                raise PackError("no usable presets in this pack")

            for p in items:
                if any(same_look(p, q) for q in [*presets.values(), *new]):
                    skipped += 1
                    continue
                member = f"thumbnails/{p['id']}.png"
                p = dict(p, id=new_id(p["name"], [q["id"] for q in new]))
                if member in names:
                    data = _read(z, member, MAX_THUMB)
                    if _png_ok(data):
                        pictures.append(thumb_target(p["id"]))
                        with open(pictures[-1], "wb") as f:
                            f.write(data)
                new.append(p)
        if new:
            _change(lambda saved: saved.extend(new), [p["id"] for p in new])
    except (zipfile.BadZipFile, ValueError, OSError, RuntimeError, NotImplementedError, PackError) as e:
        for path in pictures:       # nothing was added, so these belong to no preset
            if os.path.isfile(path):
                os.remove(path)
        raise e if isinstance(e, PackError) else PackError(str(e)) from e
    return len(new), skipped


# ------------------------------------------------------------------ icons

def _load_icons():
    if _icons is None:
        return
    _icons.clear()
    from . import balls
    balls.forget('L')
    for p in presets.values():
        path = thumb_path(p)
        if os.path.isfile(path):
            _icons.load(p["id"], path, 'IMAGE')


def picture(pid):
    """The preview of a preset, to draw it outside a panel."""
    return _icons[pid] if _icons is not None and pid in _icons else None


def icon(pid):
    return _icons[pid].icon_id if _icons is not None and pid in _icons else 0


def register():
    global _icons
    import bpy.utils.previews
    _icons = bpy.utils.previews.new()
    load()


def unregister():
    global _icons
    bpy.utils.previews.remove(_icons)
    _icons = None
    presets.clear()
