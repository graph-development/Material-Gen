"""Camo Texture: makes flat camo images in the Image Editor. The camo material is in generators.py.

Once a separate add-on called Camo Lab.

Operator and property names still say camo_lab, so settings in older .blend files keep working.
"""

import bpy
from bpy.app.handlers import persistent

from . import palettes, preview, props, ops, ui

_modules = (preview, props, ops, ui)


def init_scene(scene):
    s = getattr(scene, "camo_lab", None)
    if s is not None and not s.colors:
        props.apply_palette(s, palettes.all_palettes()[palettes.DEFAULT])


def _init_all():
    for scene in bpy.data.scenes:
        try:
            init_scene(scene)
        except Exception as e:
            print("Material Gen camo init:", e)
    preview.request(force=True)
    return None


@persistent
def _on_load(_):
    bpy.app.timers.register(_init_all, first_interval=0.1)


def register():
    for m in _modules:
        m.register()
    bpy.app.handlers.load_post.append(_on_load)
    bpy.app.timers.register(_init_all, first_interval=0.1)


def unregister():
    if _on_load in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(_on_load)
    if bpy.app.timers.is_registered(_init_all):
        bpy.app.timers.unregister(_init_all)
    for m in reversed(_modules):
        m.unregister()
