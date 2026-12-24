"""Material Gen: a browser of procedural materials with live controls."""

from . import storage, library, brands, props, ops, layers, manager, effects, textures, balls, ui, camo
from . import gt_updates

_modules = (storage, library, brands, props, ops, layers, manager, effects, textures, balls, ui, camo)


def register():
    for m in _modules:
        m.register()
    gt_updates.register(__package__)


def unregister():
    gt_updates.unregister()
    for m in reversed(_modules):
        m.unregister()
