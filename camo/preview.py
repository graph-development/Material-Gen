"""Panel preview: renders the cell grid into a bpy.utils.previews icon."""

import bpy
import numpy as np

from . import core

SIZE = 256
_pcoll = None
_pending = False
info = {"text": "", "cells": 0}


def icon_id():
    if _pcoll is None:
        return 0
    p = _pcoll.get("camo")
    return p.icon_id if p else 0


def _scene_props(context):
    scene = getattr(context, "scene", None) or bpy.context.scene
    return getattr(scene, "camo_lab", None) if scene else None


def render(props, context=None):
    """Draw the current settings into the preview icon. Returns the label grid."""
    w, h = props.output_size(context)
    s = props.to_settings(context)
    info["text"] = f"{w}×{h}px · {s.cells_x}×{s.cells_y} cells"
    info["cells"] = s.cells_x * s.cells_y
    if _pcoll is None:
        return None
    if not props.colors:
        return None

    labels = core.generate_labels(s)
    keep = core.hole_mask(s)
    cols = [tuple(c.color) for c in props.colors]
    transp = [c.transparent for c in props.colors]

    scale = SIZE / max(w, h)
    pw, ph = max(1, int(round(w * scale))), max(1, int(round(h * scale)))
    rgba = core.render_rgba(labels, cols, keep, pw, ph, transp)

    canvas = np.empty((SIZE, SIZE, 4), dtype=np.float32)
    yy, xx = np.mgrid[0:SIZE, 0:SIZE]
    check = (((yy // 8) + (xx // 8)) % 2).astype(np.float32)
    canvas[..., :3] = (0.09 + 0.03 * check)[..., None]
    canvas[..., 3] = 1.0
    oy, ox = (SIZE - ph) // 2, (SIZE - pw) // 2
    region = canvas[oy:oy + ph, ox:ox + pw]
    a = rgba[..., 3:4]
    region[..., :3] = rgba[..., :3] * a + region[..., :3] * (1 - a)
    # sRGB values straight in; the icon is drawn as-is
    img = np.flipud(canvas)

    p = _pcoll.get("camo") or _pcoll.new("camo")
    p.image_size = (SIZE, SIZE)
    p.image_pixels_float.foreach_set(np.ascontiguousarray(img).ravel())
    small = img[::8, ::8]
    p.icon_size = (small.shape[1], small.shape[0])
    p.icon_pixels_float.foreach_set(np.ascontiguousarray(small).ravel())
    return labels


def _redraw():
    wm = bpy.context.window_manager
    if not wm:
        return
    for win in wm.windows:
        for area in win.screen.areas:
            if area.type in {'VIEW_3D', 'IMAGE_EDITOR'}:
                area.tag_redraw()


def _run():
    global _pending
    _pending = False
    props = _scene_props(bpy.context)
    if props is None:
        return None
    try:
        render(props, bpy.context)
    except Exception as e:  # never break the UI over a preview
        print("Material Gen camo preview:", e)
    _redraw()
    return None


def request(context=None, force=False):
    """Schedule a preview refresh (debounced so slider drags stay smooth)."""
    global _pending
    props = _scene_props(context) if context else None
    if props is not None and not props.live_preview and not force:
        return
    if _pending:
        return
    _pending = True
    bpy.app.timers.register(_run, first_interval=0.05, persistent=True)     # also when a file is opened


def register():
    global _pcoll
    import bpy.utils.previews
    _pcoll = bpy.utils.previews.new()


def unregister():
    global _pcoll
    if bpy.app.timers.is_registered(_run):
        bpy.app.timers.unregister(_run)
    if _pcoll is not None:
        bpy.utils.previews.remove(_pcoll)
    _pcoll = None
