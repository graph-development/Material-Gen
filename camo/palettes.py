"""Built-in palettes plus user palettes saved as JSON in the extension's user folder."""

import os

from . import core
from .. import storage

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
    return os.path.join(storage.folder("camo"), "palettes.json")


def _saved():
    """Everything in the user's file, also what cannot be used. The file is never changed here."""
    try:
        return storage.read(_user_file()) or {}
    except (OSError, ValueError):       # cannot be opened now, or damaged: saving deals with it, see storage.change
        return {}


def _colors(raw):
    """The usable colors of one saved palette."""
    out = []
    for c in raw if isinstance(raw, list) else ():
        try:
            core.hex_to_rgb(c["hex"])
            out.append((c["hex"], int(c.get("weight", 20)), bool(c.get("transparent", False))))
        except (TypeError, KeyError, ValueError, AttributeError, OverflowError):
            continue
    return out


def load_user():
    found = {name: _colors(raw) for name, raw in _saved().items()}
    return {name: colors for name, colors in found.items() if colors}


def save_user(new, gone=()):
    """Write these palettes and take out the names in gone. Everything else in the file stays. Raises OSError."""
    def edit(data):
        for name in gone:
            data.pop(name, None)
        for name, colors in new.items():
            data[name] = [{"hex": h, "weight": w, "transparent": bool(t)} for h, w, t in colors]
    storage.change(_user_file(), edit, list(new))


def taken():
    """Every name that is in use."""
    return [*BUILTIN, *_saved()]


def free_name(name):
    return storage.free_name(name, taken())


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
