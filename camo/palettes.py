"""Built-in palettes plus user palettes saved as JSON in the extension's user folder."""

import json
import os

import bpy

# name -> list of (hex, weight)
BUILTIN = {
    "Forest Pixel (Standard)": [("CEC498", 30), ("A4A57A", 22), ("6F7B4C", 20), ("4A5631", 18), ("262B1C", 10)],
    "Woodland Digital": [("8A9466", 28), ("5E6B3D", 27), ("6E5638", 20), ("3B4428", 15), ("1D1E17", 10)],
    "Desert Digital": [("D9C59D", 40), ("C2A77A", 30), ("9E8461", 20), ("6E5B44", 10)],
    "Arid Scrub": [("C8B98F", 35), ("9C9468", 25), ("7A7552", 20), ("8B6E4E", 12), ("3F3A2C", 8)],
    "Urban Grey": [("C9CBCC", 30), ("9A9C9E", 28), ("6B6E71", 22), ("3E4144", 14), ("1F2123", 6)],
    "Arctic": [("F2F4F5", 45), ("D5DADD", 28), ("A7AFB4", 17), ("737C83", 10)],
    "Night Navy": [("5D6E8C", 25), ("3B4A66", 30), ("2A3650", 28), ("161C2A", 17)],
    "Acid": [("E2F04A", 22), ("2B2B2B", 30), ("4A4A4A", 28), ("1A1A1A", 20)],
}
DEFAULT = "Forest Pixel (Standard)"


def _user_file():
    from .. import storage
    return os.path.join(storage.folder("camo"), "palettes.json")


def load_user():
    path = _user_file()
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return {k: [(c["hex"], c.get("weight", 20), c.get("transparent", False)) for c in v]
                for k, v in data.items()}
    except Exception:
        return {}


def save_user(palettes):
    path = _user_file()
    data = {k: [{"hex": h, "weight": w, "transparent": bool(t)} for h, w, t in v]
            for k, v in palettes.items()}
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)


def all_palettes():
    out = {k: [(h, w, False) for h, w in v] for k, v in BUILTIN.items()}
    out.update(load_user())
    return out


def palette_to_json(name, colors):
    return {"name": name, "colors": [{"hex": h, "weight": w, "transparent": bool(t)} for h, w, t in colors]}


def palette_from_json(data):
    """Accepts {"name", "colors": [...]}, {name: [...]}, or a bare list of colours."""
    def conv(lst):
        out = []
        for c in lst:
            if isinstance(c, str):
                out.append((c.lstrip('#'), 20, False))
            else:
                out.append((str(c["hex"]).lstrip('#'), int(c.get("weight", 20)), bool(c.get("transparent", False))))
        return out
    if isinstance(data, list):
        return [("Imported", conv(data))]
    if "colors" in data:
        return [(data.get("name", "Imported"), conv(data["colors"]))]
    return [(k, conv(v)) for k, v in data.items()]
