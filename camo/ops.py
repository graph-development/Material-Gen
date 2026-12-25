import json
import random

import bpy
import numpy as np
from bpy.props import BoolProperty, EnumProperty, IntProperty, StringProperty
from bpy_extras.io_utils import ExportHelper, ImportHelper

from . import core, palettes, preview
from .. import storage
from .props import apply_palette


def P(context):
    return context.scene.camo_lab


# ------------------------------------------------------------------ texture

LABEL = "camo_lab_name"         # on a camo image: the name typed for it. The image can be called "Camo 2"


def worn(ob, img):
    """The material of this object that shows the image."""
    users = bpy.data.user_map(subset={img})[img]
    return next((s.material for s in ob.material_slots if s.material in users), None)


def image_to_edit(name, context):
    """The camo image that Generate may write over: the one on a selected object, or one that nothing uses."""
    mine = [i for i in bpy.data.images if "camo_lab_seed" in i and i.library is None and i.get(LABEL, i.name) == name]
    for img in mine:
        if any(worn(ob, img) for ob in context.selected_objects):
            return img
    users = bpy.data.user_map(subset=set(mine)) if mine else {}
    for img in mine:
        if not img.use_fake_user and not any(
                u.users if isinstance(u, bpy.types.Material) else not isinstance(u, (bpy.types.Screen, bpy.types.Scene))
                for u in users[img]):
            return img
    return None


def build_image(props, context):
    """Generate the full-size texture into a packed image datablock and return it."""
    w, h = props.output_size(context)
    s = props.to_settings(context)
    labels = core.generate_labels(s)
    keep = core.hole_mask(s)
    rgba = core.render_rgba(labels, [tuple(c.color) for c in props.colors], keep, w, h,
                            [c.transparent for c in props.colors])
    label = props.image_name.strip() or "Camo"
    img = image_to_edit(label, context)
    name = img.name if img else storage.free_name(label, bpy.data.images.keys())
    if img is None or tuple(img.size) != (w, h):
        new = bpy.data.images.new(name + ".tmp", w, h, alpha=True)
        if img is not None:
            img.user_remap(new)          # materials keep pointing at the texture
            bpy.data.images.remove(img)
        new.name = name
        img = new
    img.alpha_mode = 'STRAIGHT'
    img.pixels.foreach_set(np.ascontiguousarray(np.flipud(rgba)).ravel())
    img.update()
    img.pack()
    img["camo_lab_seed"], img[LABEL] = props.seed, label
    return img


def adjust_material(mat, img, projection, scale):
    """Set the mapping of a camo material that is there already. Everything else on it stays."""
    for tex in [n for n in mat.node_tree.nodes if n.type == 'TEX_IMAGE' and n.image == img]:
        tex.projection = 'BOX' if projection == 'BOX' else 'FLAT'
        mapping = tex.inputs['Vector'].links[0].from_node if tex.inputs['Vector'].is_linked else None
        if mapping is None or mapping.type != 'MAPPING':
            continue
        mapping.inputs['Scale'].default_value = (scale, scale, scale)
        link = next(iter(mapping.inputs['Vector'].links), None)
        if link and link.from_node.type == 'TEX_COORD':
            mat.node_tree.links.new(link.from_node.outputs['Object' if projection == 'BOX' else 'UV'],
                                    mapping.inputs['Vector'])


def build_material(img, projection='UV', scale=1.0):
    name = f"Camo · {img.name}"
    mat = bpy.data.materials.get(name)
    if mat is not None and mat in bpy.data.user_map(subset={img})[img]:
        adjust_material(mat, img, projection, scale)
        return mat
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new('ShaderNodeOutputMaterial')
    out.location = (500, 0)
    bsdf = nt.nodes.new('ShaderNodeBsdfPrincipled')
    bsdf.location = (200, 0)
    bsdf.inputs['Roughness'].default_value = 0.8
    tex = nt.nodes.new('ShaderNodeTexImage')
    tex.location = (-200, 0)
    tex.image = img
    tex.interpolation = 'Closest'
    tex.extension = 'REPEAT'
    mapping = nt.nodes.new('ShaderNodeMapping')
    mapping.location = (-400, 0)
    mapping.inputs['Scale'].default_value = (scale, scale, scale)
    coord = nt.nodes.new('ShaderNodeTexCoord')
    coord.location = (-600, 0)
    if projection == 'BOX':
        tex.projection = 'BOX'
        tex.projection_blend = 0.0
        nt.links.new(coord.outputs['Object'], mapping.inputs['Vector'])
    else:
        nt.links.new(coord.outputs['UV'], mapping.inputs['Vector'])
    nt.links.new(mapping.outputs['Vector'], tex.inputs['Vector'])
    nt.links.new(tex.outputs['Color'], bsdf.inputs['Base Color'])
    nt.links.new(tex.outputs['Alpha'], bsdf.inputs['Alpha'])
    nt.links.new(bsdf.outputs['BSDF'], out.inputs['Surface'])
    if hasattr(mat, "surface_render_method"):
        mat.surface_render_method = 'DITHERED'
    elif hasattr(mat, "blend_method"):
        mat.blend_method = 'HASHED'
    return mat


def assign_material(obj, mat):
    if obj.type not in {'MESH', 'CURVE', 'SURFACE', 'META', 'FONT'}:
        return False
    if not obj.material_slots:
        obj.data.materials.append(mat)
    else:
        obj.active_material = mat
    return True


class CAMOLAB_OT_generate(bpy.types.Operator):
    bl_idname = "camo_lab.generate"
    bl_label = "Generate"
    bl_description = "Make the camo texture at the output size (and apply it to the selected objects)"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return context.scene is not None

    def execute(self, context):
        props = P(context)
        if not props.colors:
            self.report({'ERROR'}, "Add at least one colour")
            return {'CANCELLED'}
        img = build_image(props, context)
        applied = 0
        if props.apply_material:
            mat = None
            for obj in context.selected_objects:
                own = worn(obj, img)
                if own:
                    adjust_material(own, img, props.projection, props.tex_scale)
                    applied += 1
                else:
                    mat = mat or build_material(img, props.projection, props.tex_scale)
                    applied += assign_material(obj, mat)
        for area in (context.screen.areas if context.screen else ()):
            if area.type == 'IMAGE_EDITOR':
                area.spaces.active.image = img
        w, h = img.size
        msg = f"Camo texture '{img.name}' {w}×{h}"
        if applied:
            msg += f", applied to {applied} object{'s' if applied > 1 else ''}"
        self.report({'INFO'}, msg)
        preview.request(context, force=True)
        return {'FINISHED'}


class CAMOLAB_OT_save_image(bpy.types.Operator, ExportHelper):
    bl_idname = "camo_lab.save_image"
    bl_label = "Save PNG"
    bl_description = "Generate the texture and save it as a PNG file"
    filename_ext = ".png"
    filter_glob: StringProperty(default="*.png", options={'HIDDEN'})

    def invoke(self, context, event):
        self.filepath = (P(context).image_name or "Camo") + ".png"
        return ExportHelper.invoke(self, context, event)

    def execute(self, context):
        props = P(context)
        if not props.colors:
            self.report({'ERROR'}, "Add at least one colour")
            return {'CANCELLED'}
        img = build_image(props, context)
        img.save(filepath=self.filepath)
        self.report({'INFO'}, f"Saved {self.filepath}")
        return {'FINISHED'}


# ------------------------------------------------------------------ seed / reset

class CAMOLAB_OT_new_seed(bpy.types.Operator):
    bl_idname = "camo_lab.new_seed"
    bl_label = "New Seed"
    bl_description = "Roll a new random pattern"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        P(context).seed = random.randint(0, 999999)
        return {'FINISHED'}


class CAMOLAB_OT_reset(bpy.types.Operator):
    bl_idname = "camo_lab.reset"
    bl_label = "Reset"
    bl_description = "Put the pattern settings back to their defaults (keeps colours and seed)"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        props = P(context)
        for key in ("pixel_size", "spot_size", "solidity", "merge", "edge_passes", "noise",
                    "symmetry", "flip_h", "flip_v", "tileable"):
            props.property_unset(key)
        preview.request(context, force=True)
        return {'FINISHED'}


class CAMOLAB_OT_flip(bpy.types.Operator):
    bl_idname = "camo_lab.flip"
    bl_label = "Flip"
    bl_description = "Flip the generated pattern"
    bl_options = {'REGISTER', 'UNDO'}
    axis: EnumProperty(items=[('H', "Horizontal", ""), ('V', "Vertical", "")])

    def execute(self, context):
        props = P(context)
        if self.axis == 'H':
            props.flip_h = not props.flip_h
        else:
            props.flip_v = not props.flip_v
        return {'FINISHED'}


class CAMOLAB_OT_refresh(bpy.types.Operator):
    bl_idname = "camo_lab.refresh_preview"
    bl_label = "Refresh Preview"
    bl_description = "Redraw the preview"

    def execute(self, context):
        preview.render(P(context), context)
        for area in context.screen.areas:
            area.tag_redraw()
        return {'FINISHED'}


# ------------------------------------------------------------------ colours

class CAMOLAB_OT_color_add(bpy.types.Operator):
    bl_idname = "camo_lab.color_add"
    bl_label = "Add Color"
    bl_description = "Add a colour to the palette"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        props = P(context)
        c = props.colors.add()
        if len(props.colors) > 1:
            prev = props.colors[min(props.colors_index, len(props.colors) - 2)].color
            c.color = tuple(min(1.0, x * 0.75 + 0.05) for x in prev)
        props.colors_index = len(props.colors) - 1
        preview.request(context)
        return {'FINISHED'}


class CAMOLAB_OT_color_remove(bpy.types.Operator):
    bl_idname = "camo_lab.color_remove"
    bl_label = "Remove Color"
    bl_description = "Remove this colour"
    bl_options = {'REGISTER', 'UNDO'}
    index: IntProperty(default=-1)

    def execute(self, context):
        props = P(context)
        i = self.index if self.index >= 0 else props.colors_index
        if 0 <= i < len(props.colors):
            props.colors.remove(i)
            props.colors_index = max(0, min(props.colors_index, len(props.colors) - 1))
        preview.request(context)
        return {'FINISHED'}


class CAMOLAB_OT_color_move(bpy.types.Operator):
    bl_idname = "camo_lab.color_move"
    bl_label = "Move Color"
    bl_description = "Move this colour up or down (later colours win ties)"
    bl_options = {'REGISTER', 'UNDO'}
    index: IntProperty(default=-1)
    direction: EnumProperty(items=[('UP', "Up", ""), ('DOWN', "Down", "")])

    def execute(self, context):
        props = P(context)
        i = self.index if self.index >= 0 else props.colors_index
        j = i - 1 if self.direction == 'UP' else i + 1
        if 0 <= i < len(props.colors) and 0 <= j < len(props.colors):
            props.colors.move(i, j)
            props.colors_index = j
        preview.request(context)
        return {'FINISHED'}


# ------------------------------------------------------------------ palettes

class CAMOLAB_OT_palette_save(bpy.types.Operator):
    bl_idname = "camo_lab.palette_save"
    bl_label = "Save Palette"
    bl_description = "Save these colours as one of your palettes"
    name: StringProperty(name="Name", default="My Palette")
    replace: BoolProperty(name="Replace Same Name", default=False, options={'SKIP_SAVE'},
                          description="Overwrite your palette with this name")

    def invoke(self, context, event):
        self.name = palettes.free_name("My Palette")
        return context.window_manager.invoke_props_dialog(self)

    def execute(self, context):
        name = self.name.strip()
        if not name:
            return {'CANCELLED'}
        if not P(context).colors:
            self.report({'ERROR'}, "Add at least one colour")
            return {'CANCELLED'}
        if name in palettes.BUILTIN:
            name = palettes.free_name(name + " (copy)")
        elif name in palettes.taken() and not self.replace:
            self.report({'ERROR'}, f"You already have a palette called '{name}'. "
                                   "Use another name or tick Replace Same Name")
            return {'CANCELLED'}
        try:
            palettes.save_user({name: P(context).palette_data()})
        except OSError as e:
            self.report({'ERROR'}, f"Could not save the palette: {e}")
            return {'CANCELLED'}
        try:
            P(context).palette = name
        except TypeError:
            pass
        away = storage.away()
        self.report({'WARNING' if away else 'INFO'}, f"Saved palette '{name}'{away}")
        return {'FINISHED'}


class CAMOLAB_OT_palette_delete(bpy.types.Operator):
    bl_idname = "camo_lab.palette_delete"
    bl_label = "Delete Palette"
    bl_description = "Delete the selected palette (only your own palettes)"

    @classmethod
    def poll(cls, context):
        return P(context).palette in palettes.load_user()

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(self, event)

    def execute(self, context):
        name = P(context).palette
        try:
            palettes.save_user({}, [name])
        except OSError as e:
            self.report({'ERROR'}, f"Could not delete the palette: {e}")
            return {'CANCELLED'}
        self.report({'INFO'}, f"Deleted palette '{name}'")
        return {'FINISHED'}


class CAMOLAB_OT_palette_export(bpy.types.Operator, ExportHelper):
    bl_idname = "camo_lab.palette_export"
    bl_label = "Export Palette"
    bl_description = "Write the current colours to a JSON file"
    filename_ext = ".json"
    filter_glob: StringProperty(default="*.json", options={'HIDDEN'})

    def execute(self, context):
        props = P(context)
        data = palettes.palette_to_json(props.palette or "Camo", props.palette_data())
        with open(self.filepath, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        self.report({'INFO'}, f"Exported {self.filepath}")
        return {'FINISHED'}


class CAMOLAB_OT_palette_import(bpy.types.Operator, ImportHelper):
    bl_idname = "camo_lab.palette_import"
    bl_label = "Import Palette"
    bl_description = "Load colours from a JSON file and keep them as one of your palettes"
    filename_ext = ".json"
    filter_glob: StringProperty(default="*.json", options={'HIDDEN'})

    def execute(self, context):
        try:
            with open(self.filepath, "r", encoding="utf-8") as f:
                found = palettes.palette_from_json(json.load(f))
        except Exception as e:
            self.report({'ERROR'}, f"Could not read palette: {e}")
            return {'CANCELLED'}
        if not found:
            self.report({'ERROR'}, "No palette in that file")
            return {'CANCELLED'}
        mine, new = palettes.load_user(), {}
        for name, cols in found:
            if mine.get(name) != cols:      # the very same palette is not added twice
                new[storage.free_name(name, [*palettes.taken(), *new])] = cols
        try:
            if new:
                palettes.save_user(new)
        except OSError as e:
            self.report({'ERROR'}, f"Could not save the palette: {e}")
            return {'CANCELLED'}
        apply_palette(P(context), found[0][1])
        preview.request(context)
        away = storage.away() if new else ""
        self.report({'WARNING' if away else 'INFO'}, f"Imported {', '.join(new) or found[0][0]}{away}")
        return {'FINISHED'}


# ------------------------------------------------------------------ holes

class CAMOLAB_OT_hole_add(bpy.types.Operator):
    bl_idname = "camo_lab.hole_add"
    bl_label = "Add Hole"
    bl_description = "Cut a pixelated hole (or vignette) into the pattern"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        P(context).holes.add()
        preview.request(context)
        return {'FINISHED'}


class CAMOLAB_OT_hole_remove(bpy.types.Operator):
    bl_idname = "camo_lab.hole_remove"
    bl_label = "Remove Hole"
    bl_options = {'REGISTER', 'UNDO'}
    index: IntProperty()

    def execute(self, context):
        holes = P(context).holes
        if 0 <= self.index < len(holes):
            holes.remove(self.index)
        preview.request(context)
        return {'FINISHED'}


classes = (
    CAMOLAB_OT_generate, CAMOLAB_OT_save_image, CAMOLAB_OT_new_seed, CAMOLAB_OT_reset,
    CAMOLAB_OT_flip, CAMOLAB_OT_refresh,
    CAMOLAB_OT_color_add, CAMOLAB_OT_color_remove, CAMOLAB_OT_color_move,
    CAMOLAB_OT_palette_save, CAMOLAB_OT_palette_delete, CAMOLAB_OT_palette_export, CAMOLAB_OT_palette_import,
    CAMOLAB_OT_hole_add, CAMOLAB_OT_hole_remove,
)


def register():
    for c in classes:
        bpy.utils.register_class(c)


def unregister():
    for c in reversed(classes):
        bpy.utils.unregister_class(c)
