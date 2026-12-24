"""Brand colors: a client's palette, kept with your presets and used on any material."""

import json
import os
import re

import bpy
from bpy.props import IntProperty, StringProperty

from . import material, ops, storage

MAX = 10
brands = {}             # name -> ["#rrggbb", ...]
_icons = None
_quiet = False


def _path():
    return os.path.join(storage.folder("brands"), "brands.json")


def to_hex(rgb):
    def byte(c):
        c = min(max(c, 0.0), 1.0)
        return round(255 * (c * 12.92 if c <= 0.0031308 else 1.055 * c ** (1 / 2.4) - 0.055))
    return "#%02X%02X%02X" % tuple(byte(c) for c in rgb[:3])


def read_codes(text):
    """Every hex code in a text, such as '#0A5C36, F5B400 #fff'."""
    out = []
    for code in re.findall(r"#[0-9a-fA-F]{3}(?![0-9a-fA-F])|#?(?<![0-9a-zA-Z])[0-9a-fA-F]{6}(?![0-9a-zA-Z])", text):
        code = code.lstrip("#")
        code = "".join(c * 2 for c in code) if len(code) == 3 else code
        if "#" + code.upper() not in out:
            out.append("#" + code.upper())
    return out[:MAX]


def load():
    brands.clear()
    path = _path()
    if not os.path.isfile(path):
        return
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        for name, colors in data.items():
            good = [c.upper() for c in colors if isinstance(c, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", c)]
            if good and isinstance(name, str) and name.strip():
                brands[name.strip()[:60]] = good[:MAX]
    except (OSError, ValueError, AttributeError, TypeError) as e:
        n = 1
        while os.path.exists(f"{path}.broken{n}"):
            n += 1
        os.replace(path, f"{path}.broken{n}")       # kept, so saving cannot wipe it
        print(f"Material Gen: your brand colors could not be read ({e}); kept as {path}.broken{n}")


def save():
    path = _path()
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(brands, f, indent=1, ensure_ascii=False)
    os.replace(path + ".tmp", path)


def icon(code):
    if _icons is None:
        return 0
    if code not in _icons:
        p = _icons.new(code)
        p.icon_size = (16, 16)
        p.icon_pixels_float = [*(int(code[n:n + 2], 16) / 255 for n in (1, 3, 5)), 1.0] * 256
    return _icons[code].icon_id


# ------------------------------------------------------------------ state shown in the panel

_items = []


def items(self, context):
    global _items
    new = [(n, n, "Use this brand's colors", i) for i, n in enumerate(brands)] or [('NONE', "No brand yet", "", 0)]
    if new != _items:
        _items = new
    return _items


def show(self, context=None):
    """Fill the color boxes from the chosen brand."""
    global _quiet
    _quiet = True
    try:
        self.brand_colors.clear()
        for code in brands.get(self.brand, ()):
            self.brand_colors.add().value = material.hex_to_linear(code)[:3]
        self.brand_turn = 0
    finally:
        _quiet = False


def edited(self, context):
    if _quiet:
        return
    st = ops.state(context)
    if st.brand in brands:
        brands[st.brand] = [to_hex(c.value) for c in st.brand_colors]
        save()


# ------------------------------------------------------------------ where colors go

def sockets(mat, node=None):
    """The color sockets of a material that can take a brand color."""
    if mat is None or mat.library or not mat.is_editable or mat.node_tree is None:
        return []
    g = node or material.nodes_of(mat)[0]
    if g:
        found = [s for s in g.inputs if s.type == 'RGBA' and s.name.startswith("Color ")]
    else:
        out = mat.node_tree.get_output_node('ALL')
        link = out.inputs['Surface'].links[0] if out and out.inputs['Surface'].is_linked else None
        found = [link.from_node.inputs["Base Color"]] if link and link.from_node.type == 'BSDF_PRINCIPLED' else []
    return [s for s in found if not s.is_linked]


def active(context):
    """(material, sockets) shown in the panel: the chosen layer of the active object's material."""
    ob = context.object
    mat = ob.active_material if ob else None
    ours = ops.active_material(context)
    return mat, sockets(mat, ops.chosen(context)[1] if ours else None)


def paint(context, codes):
    """Put the colors on the materials of all selected objects. Returns how many changed."""
    first, own = active(context)
    jobs = {first: own} if own else {}
    for ob in context.selected_objects:
        for slot in ob.material_slots:
            if slot.material and slot.material not in jobs:
                found = sockets(slot.material)
                if found:
                    jobs[slot.material] = found
    for mat, found in jobs.items():
        for s, code in zip(found, codes):
            s.default_value = material.hex_to_linear(code)
        show_solid(mat, found)
    return len(jobs)


def show_solid(mat, found):
    if found and found[0].name in {"Color A", "Base Color"}:
        mat.diffuse_color = found[0].default_value


# ------------------------------------------------------------------ operators

class _Brand:
    bl_options = {'INTERNAL'}

    @classmethod
    def poll(cls, context):
        if ops.state(context).brand in brands:
            return True
        cls.poll_message_set("Make a brand first")
        return False


class MATGEN_OT_brand_new(bpy.types.Operator):
    bl_idname = "materials_gen.brand_new"
    bl_label = "New Brand"
    bl_description = "Save a client's colors under a name. They stay in Blender for every project"
    bl_options = {'INTERNAL'}
    name: StringProperty(name="Name", maxlen=60, options={'SKIP_SAVE'})
    codes: StringProperty(name="Hex Codes", options={'SKIP_SAVE'},
                          description="Paste the colors, such as #0A5C36 #F5B400. Empty takes the colors of the active material")

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self, width=360, confirm_text="Save")

    def draw(self, context):
        self.layout.use_property_split = True
        self.layout.prop(self, "name")
        self.layout.prop(self, "codes")
        self.layout.label(text="Leave the codes empty to take the active material's colors", icon='INFO')

    def execute(self, context):
        name = self.name.strip()
        if not name:
            self.report({'ERROR'}, "Type a name")
            return {'CANCELLED'}
        if name.lower() in {n.lower() for n in brands} or name == 'NONE':
            self.report({'ERROR'}, f"You already have a brand called '{name}'")
            return {'CANCELLED'}
        codes = read_codes(self.codes)
        if self.codes.strip() and not codes:
            self.report({'ERROR'}, "No hex codes found. They look like #0A5C36")
            return {'CANCELLED'}
        if not codes:
            codes = list(dict.fromkeys(to_hex(s.default_value) for s in active(context)[1])) or ["#FFFFFF"]
        brands[name] = codes[:MAX]
        save()
        ops.state(context).brand = name
        show(ops.state(context))
        self.report({'INFO'}, f"Saved '{name}' with {len(brands[name])} colors")
        return {'FINISHED'}


class MATGEN_OT_brand_delete(_Brand, bpy.types.Operator):
    bl_idname = "materials_gen.brand_delete"
    bl_label = "Delete Brand"
    bl_description = "Delete the chosen brand. Materials keep their colors"

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(
            self, event, title="Delete Brand", message=f"Delete '{ops.state(context).brand}'? This cannot be undone.",
            confirm_text="Delete", icon='WARNING')

    def execute(self, context):
        st = ops.state(context)
        del brands[st.brand]
        save()
        items(st, context)
        if brands:
            st.brand = next(iter(brands))
        show(st)
        return {'FINISHED'}


class MATGEN_OT_brand_color_add(_Brand, bpy.types.Operator):
    bl_idname = "materials_gen.brand_color_add"
    bl_label = "Add Color"
    bl_description = "Add a color to this brand, then click it to change it"

    @classmethod
    def poll(cls, context):
        if not super().poll(context):
            return False
        if len(ops.state(context).brand_colors) >= MAX:
            cls.poll_message_set(f"A brand can have {MAX} colors")
            return False
        return True

    def execute(self, context):
        st = ops.state(context)
        st.brand_colors.add().value = (.5, .5, .5)
        return {'FINISHED'}


class MATGEN_OT_brand_color_remove(_Brand, bpy.types.Operator):
    bl_idname = "materials_gen.brand_color_remove"
    bl_label = "Remove Last Color"
    bl_description = "Remove the last color of this brand"

    @classmethod
    def poll(cls, context):
        return super().poll(context) and len(ops.state(context).brand_colors) > 1

    def execute(self, context):
        st = ops.state(context)
        st.brand_colors.remove(len(st.brand_colors) - 1)
        edited(st, context)
        return {'FINISHED'}


class _Paint(_Brand):
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        if not super().poll(context):
            return False
        if not active(context)[1] and not any(sockets(s.material) for ob in context.selected_objects for s in ob.material_slots):
            cls.poll_message_set("Select an object with a material that has a color")
            return False
        return True


class MATGEN_OT_brand_use(_Paint, bpy.types.Operator):
    bl_idname = "materials_gen.brand_use"
    bl_label = "Use Brand Colors"
    bl_description = "Color the materials of the selected objects with this brand"
    step: IntProperty(options={'HIDDEN', 'SKIP_SAVE'})

    @classmethod
    def description(cls, context, p):
        return "Try the same colors in the next order" if p.step else cls.bl_description

    def execute(self, context):
        st = ops.state(context)
        codes = brands[st.brand]
        st.brand_turn = (st.brand_turn + self.step) % len(codes) if self.step else 0
        turn = st.brand_turn
        n = paint(context, codes[turn:] + codes[:turn])
        self.report({'INFO'}, f"{st.brand} on {n} material{'s' * (n != 1)}")
        return {'FINISHED'}


class MATGEN_OT_brand_set(_Paint, bpy.types.Operator):
    bl_idname = "materials_gen.brand_set"
    bl_label = "Use This Color"
    bl_options = {'UNDO', 'INTERNAL'}
    index: IntProperty(options={'HIDDEN', 'SKIP_SAVE'})
    socket: StringProperty(options={'HIDDEN', 'SKIP_SAVE'})

    @classmethod
    def description(cls, context, p):
        codes = brands.get(ops.state(context).brand, ())
        return f"{codes[p.index]} on {p.socket}" if p.index < len(codes) else ""

    def execute(self, context):
        mat, found = active(context)
        s = next((s for s in found if s.name == self.socket), None)
        codes = brands[ops.state(context).brand]
        if s is None or self.index >= len(codes):
            return {'CANCELLED'}
        s.default_value = material.hex_to_linear(codes[self.index])
        show_solid(mat, [s])
        return {'FINISHED'}


classes = (MATGEN_OT_brand_new, MATGEN_OT_brand_delete, MATGEN_OT_brand_color_add, MATGEN_OT_brand_color_remove,
           MATGEN_OT_brand_use, MATGEN_OT_brand_set)
_register, _unregister = bpy.utils.register_classes_factory(classes)


def register():
    global _icons
    import bpy.utils.previews
    _icons = bpy.utils.previews.new()
    _register()
    load()


def unregister():
    global _icons
    _unregister()
    bpy.utils.previews.remove(_icons)
    _icons = None
    brands.clear()
