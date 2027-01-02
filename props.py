import bpy
from bpy.props import BoolProperty, CollectionProperty, EnumProperty, FloatProperty, FloatVectorProperty, IntProperty, PointerProperty, StringProperty

from . import bake, brands, library
from .generators import CATEGORIES

CATEGORY_NAMES = {'ALL': "All", **CATEGORIES, 'MINE': "My Presets"}

NONE = 'NONE'


def manager():          # it needs this module first
    from . import manager as module
    return module


_items = []         # Blender needs Python to keep hold of dynamic enum strings
_quiet = False


def visible(state):
    """Presets that pass the category and search filters."""
    words = state.search.lower().split()
    out = []
    for p in library.presets.values():
        if state.category == 'MINE':
            if not p.get("user"):
                continue
        elif state.category not in ('ALL', library.category(p)):
            continue
        text = f"{p['name']} {CATEGORIES[library.category(p)]}".lower()
        if all(w in text for w in words):
            out.append(p)
    return out


def _preset_items(self, context):
    global _items
    new = [(p["id"], p["name"], CATEGORIES[library.category(p)], library.icon(p["id"]), n)
           for n, p in enumerate(visible(self))]
    new = new or [(NONE, "No presets found", "", 0, 0)]
    if new != _items:
        _items = new
    return _items


def select(state, pid=None):
    """Point the browser at pid, or at the first visible preset, without applying it."""
    global _quiet
    ids = [p["id"] for p in visible(state)]
    _quiet = True
    try:
        state.preset = pid if pid in ids else (ids[0] if ids else NONE)
    finally:
        _quiet = False


class MATGEN_PG_color(bpy.types.PropertyGroup):
    value: FloatVectorProperty(name="Color", subtype='COLOR', size=3, min=0.0, max=1.0, default=(.5, .5, .5),
                               description="Click to change. Saved right away", update=lambda self, context: brands.edited(self, context))


def refresh(state):
    """Read My Presets again, because another Blender may have changed them, and keep the same preset chosen."""
    pid = state.preset
    ok = library.refresh()
    select(state, pid)
    return ok


def _filtered(self, context):
    if library.trouble and self.category == 'MINE':
        library.refresh()           # perhaps the file can be opened again
    select(self, self.current)


def _picked(self, context):
    if self.preset != NONE:
        self.current = self.preset
    if _quiet or not self.apply_on_click or self.preset == NONE:
        return
    if bpy.ops.materials_gen.apply.poll():
        try:
            bpy.ops.materials_gen.apply()
        except RuntimeError as e:       # already reported to the user by the operator
            print("Material Gen:", e)


class MATGEN_PG_state(bpy.types.PropertyGroup):
    category: EnumProperty(name="Category", items=[
        ('ALL', "All", "Every preset"),
        *[(k, v, f"Show {v.lower()}") for k, v in CATEGORIES.items()],
        ('MINE', "My Presets", "Presets you saved or imported"),
    ], update=_filtered)
    search: StringProperty(name="Search", description="Filter presets by name", options={'TEXTEDIT_UPDATE'},
                           update=_filtered)
    preset: EnumProperty(name="Preset", items=_preset_items, update=_picked)
    current: StringProperty()
    tab: EnumProperty(name="Show", items=[
        ('SCENE', "In This Scene", "Materials of this project"),
        ('LIBRARY', "Library", "Ready-made materials"),
    ], default='LIBRARY')
    brand: EnumProperty(name="Brand", items=lambda self, context: brands.items(self, context),
                        update=lambda self, context: brands.show(self), description="Client whose colors are shown")
    brand_colors: CollectionProperty(type=MATGEN_PG_color)
    brand_shown: StringProperty()       # the brand these boxes were filled from
    brand_turn: IntProperty()
    material_index: IntProperty(min=0, options={'SKIP_SAVE'}, update=lambda self, context: manager().remember(self))
    material_uid: IntProperty(options={'SKIP_SAVE'})
    material_pick: EnumProperty(name="Material", description="Every material in this project",
                                items=lambda self, context: manager().pick_items(self, context),
                                get=lambda self: manager().pick_get(self), set=lambda self, value: manager().pick_set(self, value))
    layer: IntProperty(min=0, description="Layer whose settings are shown; 0 is the base")
    apply_on_click: BoolProperty(name="Apply on Click", default=False,
                                 description="Put a preset on the selected objects as soon as you pick it")
    target: EnumProperty(name="Slot", items=[
        ('ACTIVE', "Active Slot", "Replace the material in each object's active slot"),
        ('ALL', "All Slots", "Replace the material in every slot"),
        ('NEW', "New Slot", "Add a slot and keep the existing materials"),
    ])
    unique: BoolProperty(name="Unique per Object", default=False,
                         description="Give each object its own material with a random seed, "
                                     "instead of one shared material")


# the folder may not exist yet and may start with //: neither is an error
_OUTPUT = {'OUTPUT_PATH', 'PATH_SUPPORTS_BLEND_RELATIVE'} if bpy.app.version >= (5, 0, 0) else set()


class MATGEN_PG_bake(bpy.types.PropertyGroup):
    """Saved with the .blend, so a project keeps its export settings."""
    folder: StringProperty(name="Folder", subtype='DIR_PATH', default="//textures/", options=_OUTPUT,
                           description="Where the maps are saved. // means next to the .blend file")
    size: EnumProperty(name="Size", items=[(str(n), label, f"{n} x {n} pixels") for n, label in
                                           ((512, "512"), (1024, "1K"), (2048, "2K"), (4096, "4K"))], default='2048')
    format: EnumProperty(name="Format", items=[
        ('png', "PNG", "8-bit; Normal and Height are 16-bit"),
        ('exr', "EXR", "Float data for film and VFX; larger files"),
    ])
    normal: EnumProperty(name="Normal", items=[
        ('GL', "OpenGL", "Blender, Unity, Cinema 4D, Maya"),
        ('DX', "DirectX", "Unreal Engine, 3ds Max"),
    ])
    orm: BoolProperty(name="Packed ORM Map", default=False,
                      description="Also save AO, Roughness and Metallic together in one image, as Unreal uses them")
    uv: EnumProperty(name="UV Map", items=[
        ('ACTIVE', "Active", "Use the object's active UV map. One is made if there is none"),
        ('NEW', "New", "Add a clean, non-overlapping UV map called 'MG Bake' and use that"),
    ])
    samples: IntProperty(name="Samples", min=1, max=1024, default=8,
                         description="Higher gives cleaner worn edges, grime and AO, but takes longer")
    repeat: FloatProperty(name="Repeat Size", subtype='DISTANCE', min=.01, soft_max=20, max=1000, default=2.0,
                          description="How much of the material one seamless picture shows. Tiles and fabrics use the nearest whole number of repeats")
    use_result: BoolProperty(name="Apply Baked Material", default=False,
                             description="Replace the live material on the object with one that uses the baked images")
    map_COLOR: BoolProperty(name="Base Color", default=True)
    map_METAL: BoolProperty(name="Metallic", default=True)
    map_ROUGH: BoolProperty(name="Roughness", default=True)
    map_NORMAL: BoolProperty(name="Normal", default=True)
    map_HEIGHT: BoolProperty(name="Height", default=True)
    map_AO: BoolProperty(name="Ambient Occlusion", default=True)
    map_TRANS: BoolProperty(name="Transmission", default=False)
    map_COAT: BoolProperty(name="Coat", default=False)
    map_GLOW: BoolProperty(name="Glow", default=False)

    def maps(self):
        return {k for k in bake.MAPS if getattr(self, "map_" + k)}


def register():
    bpy.utils.register_class(MATGEN_PG_color)
    bpy.utils.register_class(MATGEN_PG_state)
    bpy.utils.register_class(MATGEN_PG_bake)
    bpy.types.Scene.materials_gen_bake = PointerProperty(type=MATGEN_PG_bake)
    bpy.types.WindowManager.materials_gen = PointerProperty(type=MATGEN_PG_state)
    brands.show(bpy.context.window_manager.materials_gen)


def unregister():
    del bpy.types.Scene.materials_gen_bake
    bpy.utils.unregister_class(MATGEN_PG_bake)
    del bpy.types.WindowManager.materials_gen
    bpy.utils.unregister_class(MATGEN_PG_state)
    bpy.utils.unregister_class(MATGEN_PG_color)
