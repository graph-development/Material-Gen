import bpy
from bpy.props import (BoolProperty, CollectionProperty, EnumProperty, FloatProperty,
                       FloatVectorProperty, IntProperty, PointerProperty, StringProperty)

from . import core, palettes, preview

OUTPUT_SIZES = {
    'SQUARE': ("Square", 1080, 1080),
    'PORTRAIT': ("Portrait", 1080, 1920),
    'LANDSCAPE': ("Landscape", 1920, 1080),
    'UHD': ("4K", 3840, 2160),
    'A4': ("A4", 2480, 3508),
    'TEX1K': ("1K Texture", 1024, 1024),
    'TEX2K': ("2K Texture", 2048, 2048),
    'TEX4K': ("4K Texture", 4096, 4096),
    'OBJECT': ("Object", 0, 0),
    'CUSTOM': ("Custom", 0, 0),
}


def _changed(self, context):
    preview.request(context)


# ------------------------------------------------------------------ colours

def _get_hex(self):
    return core.rgb_to_hex(self.color)


def _set_hex(self, value):
    try:
        self.color = core.hex_to_rgb(value)
    except ValueError:
        pass


class CAMOLAB_PG_color(bpy.types.PropertyGroup):
    color: FloatVectorProperty(name="Color", subtype='COLOR_GAMMA', size=3, min=0, max=1,
                               default=(0.8, 0.77, 0.6), update=_changed)
    hex: StringProperty(name="Hex", description="Colour as a hex code", get=_get_hex, set=_set_hex)
    weight: IntProperty(name="Weight", description="How much of the pattern this colour covers (relative)",
                        min=0, max=100, default=20, subtype='PERCENTAGE', update=_changed)
    transparent: BoolProperty(name="Transparent", description="Leave this colour's cells see-through",
                              default=False, update=_changed)


# ------------------------------------------------------------------ holes

class CAMOLAB_PG_hole(bpy.types.PropertyGroup):
    enabled: BoolProperty(name="Enabled", default=True, update=_changed)
    expanded: BoolProperty(name="Show", default=True)
    width: FloatProperty(name="Width", min=0, max=2, default=0.4, subtype='FACTOR', update=_changed)
    height: FloatProperty(name="Height", min=0, max=2, default=0.4, subtype='FACTOR', update=_changed)
    feather: FloatProperty(name="Feather", min=0, max=1, default=0.3, subtype='FACTOR', update=_changed)
    jagged: FloatProperty(name="Jagged", min=0, max=1, default=0.0, subtype='FACTOR', update=_changed)
    offset_x: FloatProperty(name="Offset X", min=-1, max=1, default=0.0, subtype='FACTOR', update=_changed)
    offset_y: FloatProperty(name="Offset Y", min=-1, max=1, default=0.0, subtype='FACTOR', update=_changed)
    invert: BoolProperty(name="Invert (Edges)",
                         description="Keep the middle and cut away the edges, like a vignette",
                         default=False, update=_changed)


# ------------------------------------------------------------------ palette menu

_palette_items = []


def _palette_enum(self, context):
    global _palette_items
    user = palettes.load_user()
    items = [(n, n, "Built-in palette") for n in palettes.BUILTIN]
    items += [(n, n, "Your saved palette", 'USER', 0) for n in user]
    _palette_items = [(it[0], it[1], it[2], 'NONE' if len(it) == 3 else it[3], i)
                      for i, it in enumerate(items)]
    return _palette_items


def _palette_pick(self, context):
    name = self.palette
    pal = palettes.all_palettes().get(name)
    if pal:
        apply_palette(self, pal)
    preview.request(context)


def apply_palette(props, colors):
    props.colors.clear()
    for h, w, t in colors:
        c = props.colors.add()
        try:
            c.color = core.hex_to_rgb(h)
        except ValueError:
            continue
        c.weight = int(w)
        c.transparent = bool(t)
    props.colors_index = 0


# ------------------------------------------------------------------ main settings

class CAMOLAB_PG_settings(bpy.types.PropertyGroup):
    seed: IntProperty(name="Seed", min=0, max=999999, default=787214, update=_changed)
    pixel_size: IntProperty(name="Pixel Size", description="Size of one camo pixel in the output image",
                            min=1, soft_max=128, max=1024, default=13, subtype='PIXEL', update=_changed)
    spot_size: IntProperty(name="Spot Size", description="Size of the colour blobs, in camo pixels",
                           min=1, soft_max=32, max=256, default=4, update=_changed)
    solidity: IntProperty(name="Solidity", description="Islands smaller than this many pixels are absorbed by their neighbours",
                          min=0, soft_max=40, max=500, default=12, update=_changed)
    merge: FloatProperty(name="Merge Aggr.", description="How readily stray pixels join the colour around them",
                         min=0, max=1, default=0.72, subtype='FACTOR', update=_changed)
    edge_passes: IntProperty(name="Edge Passes", description="Smoothing passes over blob edges",
                             min=0, max=12, default=4, update=_changed)
    noise: FloatProperty(name="Noise Intens.", description="Pixel speckle along blob edges",
                         min=0, max=1, default=0.38, subtype='FACTOR', update=_changed)
    tileable: BoolProperty(name="Seamless Tiling", description="Make the texture repeat without seams",
                           default=True, update=_changed)

    symmetry: EnumProperty(name="Symmetry", items=[
        ('NONE', "None", "No symmetry"),
        ('X', "X", "Mirror left to right"),
        ('Y', "Y", "Mirror top to bottom"),
        ('QUAD', "Quad", "Mirror both ways"),
    ], default='NONE', update=_changed)
    flip_h: BoolProperty(name="Flip H", default=False, update=_changed)
    flip_v: BoolProperty(name="Flip V", default=False, update=_changed)

    palette: EnumProperty(name="Palette", items=_palette_enum, update=_palette_pick)
    colors: CollectionProperty(type=CAMOLAB_PG_color)
    colors_index: IntProperty(default=0)

    holes: CollectionProperty(type=CAMOLAB_PG_hole)

    output: EnumProperty(name="Output Size",
                         items=[(k, v[0], f"{v[1]}×{v[2]}" if v[1] else v[0]) for k, v in OUTPUT_SIZES.items()],
                         default='TEX2K', update=_changed)
    custom_width: IntProperty(name="Width", min=8, max=16384, default=720, subtype='PIXEL', update=_changed)
    custom_height: IntProperty(name="Height", min=8, max=16384, default=360, subtype='PIXEL', update=_changed)
    object_long_side: IntProperty(name="Long Side", description="Pixels along the object's longest side",
                                  min=64, max=16384, default=2048, subtype='PIXEL', update=_changed)

    image_name: StringProperty(name="Image", default="Camo")
    apply_material: BoolProperty(name="Apply to Selected", default=True,
                                 description="Put the texture in a material on the selected objects")
    projection: EnumProperty(name="Mapping", items=[
        ('UV', "UV", "Use the object's UV map"),
        ('BOX', "Box", "Project from six sides; no UVs needed"),
    ], default='UV')
    tex_scale: FloatProperty(name="Scale", description="How many times the texture repeats", min=0.01,
                             soft_max=20, default=1.0)
    live_preview: BoolProperty(name="Preview", description="Update the preview as you change settings",
                               default=True, update=_changed)

    def output_size(self, context=None):
        if self.output == 'CUSTOM':
            return self.custom_width, self.custom_height
        if self.output == 'OBJECT':
            obj = context.active_object if context else None
            dims = sorted((d for d in (obj.dimensions if obj else ()) if d > 1e-6), reverse=True)
            if len(dims) >= 2:
                long_ = self.object_long_side
                return long_, max(8, int(round(long_ * dims[1] / dims[0])))
            return self.object_long_side, self.object_long_side
        _, w, h = OUTPUT_SIZES[self.output]
        return w, h

    def to_settings(self, context=None):
        w, h = self.output_size(context)
        cx, cy = core.cell_grid(w, h, self.pixel_size)
        holes = [core.Hole(enabled=x.enabled, width=x.width, height=x.height, feather=x.feather,
                           jagged=x.jagged, offset_x=x.offset_x, offset_y=x.offset_y, invert=x.invert)
                 for x in self.holes]
        return core.Settings(cells_x=cx, cells_y=cy, seed=self.seed, spot_size=self.spot_size,
                             solidity=self.solidity, merge=self.merge, edge_passes=self.edge_passes,
                             noise=self.noise, weights=[c.weight for c in self.colors],
                             symmetry=self.symmetry, flip_h=self.flip_h, flip_v=self.flip_v,
                             tileable=self.tileable, holes=holes)

    def palette_data(self):
        return [(c.hex, c.weight, c.transparent) for c in self.colors]


classes = (CAMOLAB_PG_color, CAMOLAB_PG_hole, CAMOLAB_PG_settings)


def register():
    for c in classes:
        bpy.utils.register_class(c)
    bpy.types.Scene.camo_lab = PointerProperty(type=CAMOLAB_PG_settings)


def unregister():
    del bpy.types.Scene.camo_lab
    for c in reversed(classes):
        bpy.utils.unregister_class(c)
