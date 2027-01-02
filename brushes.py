"""Brushes for painted masks that leave scratches, chips, splashes and dirt instead of a round dot."""

import math

import bpy
import numpy as np
from bpy.props import EnumProperty

KIND = "materials_gen_brush"
ROUND = ('ESSENTIALS', "", "brushes/essentials_brushes-mesh_texture.blend/Brush/Paint Soft")
SIDE = 256
KINDS = {
    'ROUND': ("Round", "The normal round brush"),
    'SCRATCHES': ("Scratches", "Thin lines that follow your stroke"),
    'CHIPS': ("Chips", "Broken-off flakes, like old paint"),
    'SPLASHES': ("Splashes", "Drops and spots of paint or mud"),
    'DIRT': ("Dirt", "Fine, uneven grains"),
}
# spacing in % of the size, how far the dabs jump, whether they turn at random or with the stroke
HAND = {'SCRATCHES': (70, .35, False), 'CHIPS': (75, .45, True), 'SPLASHES': (110, .6, True), 'DIRT': (28, .3, True)}
_user = {}          # what was used before ours: the brush (4.2), or where it is stored (5.x)


def _paint(context):
    return context.scene.tool_settings.image_paint


def unified(context):
    return getattr(_paint(context), "unified_paint_settings", None) or context.scene.tool_settings.unified_paint_settings


def active(context):
    brush = _paint(context).brush
    return brush.get(KIND, 'ROUND') if brush else 'ROUND'


def size(context):
    """(owner, property) of the brush size in use."""
    u, brush = unified(context), _paint(context).brush
    return (u if u.use_unified_size or brush is None else brush), "size"


# ------------------------------------------------------------------ what a dab looks like

def _noise(rng, cells, side=SIDE):
    """Smooth random values, 0 to 1."""
    grid = rng.random((cells + 2, cells + 2))
    t = np.linspace(0, cells, side, endpoint=False)
    i, f = t.astype(int), t % 1
    f = f * f * (3 - 2 * f)
    rows = grid[i] * (1 - f[:, None]) + grid[i + 1] * f[:, None]
    return rows[:, i] * (1 - f) + rows[:, i + 1] * f


def _rough(rng, cells):
    return sum(_noise(rng, cells * 2 ** n) / 2 ** n for n in range(4)) / 1.875


def stamp(kind):
    """(SIDE, SIDE) grey picture of one dab, black at its border."""
    rng = np.random.default_rng({'SCRATCHES': 11, 'CHIPS': 5, 'SPLASHES': 3, 'DIRT': 8}[kind])
    y, x = (np.mgrid[0:SIDE, 0:SIDE] + .5) / SIDE * 2 - 1
    r = np.hypot(x, y)
    px = 2 / SIDE
    out = np.zeros((SIDE, SIDE))
    if kind == 'SCRATCHES':
        for _ in range(16):
            cx, cy, half = rng.uniform(-.35, .35), rng.uniform(-.75, .75), rng.uniform(.2, .6)
            tilt, bend, thick = rng.normal(0, .09), rng.normal(0, .12), rng.uniform(1, 2.4) * px
            t = (x - cx) / half
            line = np.abs(y - cy - tilt * (x - cx) - bend * (x - cx) ** 2)
            width = thick * np.sqrt(np.clip(1 - t * t, 0, 1))
            out = np.maximum(out, np.clip((width - line) / px + .5, 0, 1) * (np.abs(t) < 1) * rng.uniform(.75, 1))
        out *= .7 + .3 * (_noise(rng, 60) > .3)
        out = out.T                     # upright: a brush that follows the stroke turns its picture that way
    elif kind == 'CHIPS':
        shape = _rough(rng, 7)
        for _ in range(16):
            a, far = rng.uniform(0, math.tau), .68 * math.sqrt(rng.random())
            cx, cy, big = far * math.cos(a), far * math.sin(a), rng.choice((.07, .1, .15, .24))
            sides, turn = rng.integers(5, 8), rng.uniform(0, math.tau)
            d = np.max([(x - cx) * math.cos(turn + k * math.tau / sides) + (y - cy) * math.sin(turn + k * math.tau / sides)
                        - big * rng.uniform(.6, 1.1) for k in range(sides)], axis=0)
            out = np.maximum(out, np.clip((-d + (shape - .5) * .16) / (2 * px) + .5, 0, 1))
    elif kind == 'SPLASHES':
        edge = _rough(rng, 5) - .5
        out = np.clip((.2 + edge * .3 - np.hypot(x + .08, y - .05)) / (2 * px) + .5, 0, 1)
        for _ in range(42):
            a, far = rng.uniform(0, math.tau), rng.uniform(.25, .88)
            big = .012 + .075 * rng.random() ** 3
            u = (x - far * math.cos(a)) * math.cos(a) + (y - far * math.sin(a)) * math.sin(a)       # drops fly outwards
            v = -(x - far * math.cos(a)) * math.sin(a) + (y - far * math.sin(a)) * math.cos(a)
            out = np.maximum(out, np.clip((big - np.hypot(u / rng.uniform(1, 1.9), v)) / (1.5 * px) + .5, 0, 1))
    else:
        grain, cloud = rng.random((SIDE + 2, SIDE + 2)), _rough(rng, 4)
        grain = sum(grain[a:SIDE + a, b:SIDE + b] for a in range(3) for b in range(3)) / 9       # soft grains
        grain = (grain - .5) * 2.2 + _noise(rng, 45) * .5 + .25
        out = np.clip((grain * .6 + cloud * .8 - .68) * 6, 0, 1) * np.clip((1 - r) * 1.6, 0, 1)
    return out * np.clip((1 - r) * 12, 0, 1)


# ------------------------------------------------------------------ the brushes

def _brush(kind):
    for b in bpy.data.brushes:
        if b.get(KIND) == kind and b.library is None and b.mask_texture:
            return b
    label = f"MG {KINDS[kind][0]}"
    image = bpy.data.images.new(label, SIDE, SIDE, alpha=False, is_data=True)
    px = np.ones((SIDE, SIDE, 4), np.float32)
    px[..., :3] = stamp(kind)[..., None]
    image.pixels.foreach_set(px.ravel())
    image.update()
    image.pack()
    tex = bpy.data.textures.new(label, 'IMAGE')
    tex.image, tex.extension, tex.use_alpha = image, 'CLIP', False
    b = bpy.data.brushes.new(label, mode='TEXTURE_PAINT')
    b[KIND] = kind
    b.mask_texture = tex
    spacing, jump, turn = HAND[kind]
    b.spacing, b.jitter, b.strength = spacing, jump, 1.0
    b.use_pressure_strength = False
    slot = b.mask_texture_slot
    slot.mask_map_mode = 'VIEW_PLANE'
    slot.use_random, slot.use_rake, slot.random_angle = True, not turn, math.tau if turn else .35
    for name in ("curve_preset", "curve_distance_falloff_preset"):
        if hasattr(b, name):
            setattr(b, name, 'CONSTANT')            # the picture has its own border
    if hasattr(b, "use_space_attenuation"):
        b.use_space_attenuation = False
    if hasattr(b, "secondary_color"):
        b.secondary_color = (0, 0, 0)
    b.use_fake_user = tex.use_fake_user = True
    if not _swappable(b):
        b.asset_mark()                              # Blender 5 only takes brushes that are assets
    return b


def _swappable(_=None):
    return not bpy.types.ImagePaint.bl_rna.properties['brush'].is_readonly


def _where(paint):
    ref = paint.brush_asset_reference
    return ref.asset_library_type, ref.asset_library_identifier, ref.relative_asset_identifier


def _take(kind_library, library, path):
    try:
        return bpy.ops.brush.asset_activate(asset_library_type=kind_library, asset_library_identifier=library,
                                            relative_asset_identifier=path) == {'FINISHED'}
    except (RuntimeError, TypeError):
        return False


def prepare():
    """Make all brushes, before the undo step that painting starts from: an undo would take away newer ones.
    True when there is something new."""
    n = len(bpy.data.brushes)
    for kind in HAND:
        _brush(kind)
    return len(bpy.data.brushes) > n


def again(context):
    """After an undo Blender 4.2 has the brush from before: take the chosen one."""
    if _swappable() and context.mode == 'PAINT_TEXTURE' and _user.get("kind", 'ROUND') != active(context):
        use(context, _user["kind"])


def begin(context):
    """Remember the user's own brush."""
    paint = _paint(context)
    if active(context) == 'ROUND':
        _user["brush"] = (paint.brush.name if paint.brush else "") if _swappable() else _where(paint)


def use(context, kind):
    paint = _paint(context)
    if kind == active(context):
        _user["kind"] = kind
        return True
    begin(context)
    old, u = paint.brush, unified(context)
    color = (1, 1, 1) if old is None or not hasattr(old, "secondary_color") else tuple((u if getattr(u, "use_unified_color", False) else old).color)
    big = getattr(*size(context))
    if kind == 'ROUND':
        mine = _user.get("brush")
        if _swappable():
            paint.brush = bpy.data.brushes.get(mine or "") or next((b for b in bpy.data.brushes if b.use_paint_image and not b.get(KIND)), None)
        elif not (mine and mine[2] and _take(*mine)) and not _take(*ROUND):
            return False
    elif _swappable():
        paint.brush = _brush(kind)
    elif not _take('LOCAL', "", f"Brush/{_brush(kind).name}"):
        return False
    if paint.brush is None:
        return False
    for target in (u, paint.brush):
        if hasattr(target, "secondary_color"):
            target.color, target.secondary_color = color, tuple(1 - c for c in color)
    if paint.brush.get(KIND):
        setattr(*size(context), big)
    _user["kind"] = kind
    return True


def finish(context):
    """Give the user's own brush back."""
    _user["kind"] = 'ROUND'
    if active(context) != 'ROUND':
        use(context, 'ROUND')


class MATGEN_OT_mask_brush(bpy.types.Operator):
    bl_idname = "materials_gen.mask_brush"
    bl_label = "Brush"
    bl_options = {'INTERNAL'}
    kind: EnumProperty(items=[(k, *v) for k, v in KINDS.items()])

    @classmethod
    def poll(cls, context):
        return context.mode == 'PAINT_TEXTURE'

    @classmethod
    def description(cls, context, p):
        return KINDS[p.kind][1]

    def execute(self, context):
        if not use(context, self.kind):
            self.report({'ERROR'}, "Blender could not take this brush")
            return {'CANCELLED'}
        return {'FINISHED'}


register, unregister = bpy.utils.register_classes_factory((MATGEN_OT_mask_brush,))
