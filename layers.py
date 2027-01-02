"""Operators for stacking materials and painting their masks."""

import bpy
import numpy as np
from bpy.app.handlers import persistent
from bpy.props import BoolProperty, EnumProperty, IntProperty

from . import bake, brushes, library, material, ops
from .generators import MASKS, MAX_LAYERS, VOLUMES

IS_MASK = "materials_gen_mask"
_loose = {}         # mask -> True: has strokes that are not stored; False: stored, but maybe in no undo step
_before = {}        # mask -> what it was right before an undo or redo

# id: (label, description, mask values that differ from "everything off")
TYPES = {
    'FULL': ("Everywhere", "Cover the whole surface", {"Coverage": 1.0}),
    'NOISE': ("Noise", "Random patches", {"Noise": 1.0}),
    'EDGES': ("Edges", "Only on outer edges", {"Edges": 1.0}),
    'CHIPPED': ("Chipped", "Everywhere except outer edges, like worn paint",
                {"Edges": 1.0, "Invert": 1.0, "Coverage": 0.45, "Breakup": 0.75}),
    'CREVICES': ("Crevices", "In corners and gaps", {"Crevices": 1.0}),
    'UP': ("Facing Up", "On surfaces that face the sky, like snow or moss", {"Facing Up": 1.0}),
    'LOW': ("Low Spots", "In cracks, joints and dents of the material below", {"Low Spots": 1.0}),
    'PAINTED': ("Painted", "Where you paint it by hand", {"Painted": 1.0, "Breakup": 0.0}),
}


def mask_values(kind):
    return {**dict.fromkeys(MASKS, 0.0), "Invert": 0.0, "Coverage": 0.5, "Breakup": 0.3, **TYPES[kind][2]}


def mask_type(mix):
    """Which button matches the current sources; None for a custom blend."""
    on = {m: round(mix.inputs[m].default_value, 3) for m in MASKS if not mix.inputs[m].is_linked}
    flip = mix.inputs["Invert"].default_value > 0.5
    for key, (_, _, values) in TYPES.items():
        if on == {m: values.get(m, 0.0) for m in on} and flip == (values.get("Invert", 0.0) > 0.5):
            return key
    return None


class _Layers(ops._NeedsMaterial):
    @classmethod
    def poll(cls, context):
        if not super().poll(context):
            return False
        if not material.is_current(ops.active_material(context)):
            cls.poll_message_set("Update the material first")
            return False
        if material.is_volume(ops.active_material(context)):
            cls.poll_message_set("Fog fills the object, so it cannot have layers")
            return False
        return True


class _OnLayer(_Layers):
    """Needs a layer, not the base, to be chosen."""

    @classmethod
    def poll(cls, context):
        if not super().poll(context):
            return False
        if ops.chosen(context)[0] == 0:
            cls.poll_message_set("Choose a layer above the base")
            return False
        return True


class MATGEN_OT_layer_add(_Layers, bpy.types.Operator):
    bl_idname = "materials_gen.layer_add"
    bl_label = "Add as Layer"
    bl_description = "Put the preset shown in the browser on top of the active material"
    mask: EnumProperty(name="Mask", items=[(k, v[0], v[1]) for k, v in TYPES.items()], default='NOISE')

    @classmethod
    def poll(cls, context):
        if not super().poll(context):
            return False
        preset = library.presets.get(ops.state(context).preset)
        if len(material.layers_of(ops.active_material(context))) >= MAX_LAYERS:
            cls.poll_message_set(f"A material can have {MAX_LAYERS} layers on top of its base")
        elif not preset:
            cls.poll_message_set("Pick a preset first")
        elif preset.get("layers"):
            cls.poll_message_set("This preset already has layers. Pick a single material")
        elif preset["generator"] in VOLUMES:
            cls.poll_message_set("Fog cannot be a layer. Apply it to an object of its own")
        else:
            return True
        return False

    def execute(self, context):
        mat, st = ops.active_material(context), ops.state(context)
        preset = library.presets[st.preset]
        uv = material.nodes_of(mat)[0].inputs["Use UV"].default_value
        entry = {**preset, "inputs": {**preset["inputs"], "Use UV": uv}, "mix": mask_values(self.mask)}
        material.add_layer(mat, entry, preset["id"])
        material.sync_displacement(ops.active_material(context))
        st.layer = len(material.layers_of(mat))
        return {'FINISHED'}


class MATGEN_OT_layer_select(_Layers, bpy.types.Operator):
    bl_idname = "materials_gen.layer_select"
    bl_label = "Choose Layer"
    bl_description = "Show this layer's settings in Edit Material"
    bl_options = {'INTERNAL'}
    index: IntProperty()

    def execute(self, context):
        ops.state(context).layer = self.index
        mat = ops.active_material(context)
        if material.solo_of(mat):
            material.solo(mat, ops.chosen(context)[1])
        return {'FINISHED'}


class MATGEN_OT_layer_remove(_OnLayer, bpy.types.Operator):
    bl_idname = "materials_gen.layer_remove"
    bl_label = "Remove Layer"
    bl_description = "Remove the chosen layer, with its mask"

    def execute(self, context):
        index = ops.chosen(context)[0]
        if context.mode == 'PAINT_TEXTURE':
            bpy.ops.object.mode_set(mode='OBJECT')
        keep_strokes()
        material.remove_layer(ops.active_material(context), index - 1)
        material.sync_displacement(ops.active_material(context))
        ops.state(context).layer = index - 1
        return {'FINISHED'}


class MATGEN_OT_layer_move(_OnLayer, bpy.types.Operator):
    bl_idname = "materials_gen.layer_move"
    bl_label = "Move Layer"
    bl_description = "Move the chosen layer up or down in the stack"
    up: BoolProperty()

    def execute(self, context):
        mat, index = ops.active_material(context), ops.chosen(context)[0]
        other = index + (1 if self.up else -1)
        if not 1 <= other <= len(material.layers_of(mat)):
            return {'CANCELLED'}
        material.move_layer(mat, index - 1, other - 1)
        ops.state(context).layer = other
        return {'FINISHED'}


class MATGEN_OT_layer_solo(_Layers, bpy.types.Operator):
    bl_idname = "materials_gen.layer_solo"
    bl_label = "Solo"
    bl_description = "Show only the chosen layer, over the whole object. Click again to see all layers"

    def execute(self, context):
        mat = ops.active_material(context)
        material.solo(mat, None if material.solo_of(mat) else ops.chosen(context)[1])
        return {'FINISHED'}


class MATGEN_OT_layer_replace(_Layers, bpy.types.Operator):
    bl_idname = "materials_gen.layer_replace"
    bl_label = "Replace Chosen"
    bl_description = "Swap the chosen layer for the preset in the browser, and keep its mask and the other layers"

    @classmethod
    def poll(cls, context):
        if not super().poll(context):
            return False
        preset = library.presets.get(ops.state(context).preset)
        if not preset or preset.get("layers") or preset["generator"] in VOLUMES:
            cls.poll_message_set("Pick a preset that is a single material")
            return False
        return True

    def execute(self, context):
        mat = ops.active_material(context)
        material.replace_generator(mat, ops.chosen(context)[0], library.presets[ops.state(context).preset])
        material.sync_displacement(ops.active_material(context))
        return {'FINISHED'}


class MATGEN_OT_mask_type(_OnLayer, bpy.types.Operator):
    bl_idname = "materials_gen.mask_type"
    bl_label = "Mask"
    kind: EnumProperty(items=[(k, v[0], v[1]) for k, v in TYPES.items()])

    @classmethod
    def description(cls, context, p):
        return TYPES[p.kind][1]

    def execute(self, context):
        material.set_values(ops.chosen(context)[2], mask_values(self.kind))
        return {'FINISHED'}


class MATGEN_OT_mask_copy(_OnLayer, bpy.types.Operator):
    bl_idname = "materials_gen.mask_copy"
    bl_label = "Copy Mask"
    bl_description = "Show that layer in the same places as this one"
    target: IntProperty()

    def execute(self, context):
        mat, (index, top, mix) = ops.active_material(context), ops.chosen(context)
        stack = material.layers_of(mat)
        if not 1 <= self.target <= len(stack) or self.target == index:
            return {'CANCELLED'}
        if context.mode == 'PAINT_TEXTURE':
            bpy.ops.object.mode_set(mode='OBJECT')
        keep_strokes()
        other, blend = stack[self.target - 1]
        values = material.get_values(mix)
        material.set_values(blend, {k: values[k] for k in (*MASKS, "Coverage", "Softness", "Breakup", "Mask Scale", "Reach", "Invert") if k in values})
        material.set_values(other, {"Seed": top.inputs["Seed"].default_value})        # the same random patches
        tex, old = material.mask_node(mat, mix), material.mask_node(mat, blend)
        if tex and tex.image:
            image = tex.image.copy()
            image.name = f"{mat.name} Mask"
            if old is None:
                nodes = mat.node_tree.nodes
                old, coord = nodes.new('ShaderNodeTexImage'), nodes.new('ShaderNodeUVMap')
                old.label = "Painted mask"
                old[material.ROLE], old[material.ORDER] = "mask", blend[material.ORDER]
                coord.location = (blend.location.x - 600, -1200)
                mat.node_tree.links.new(coord.outputs[0], old.inputs[0])
            gone, old.image = old.image, image
            if tex.inputs[0].is_linked and old.inputs[0].is_linked:
                a, b = tex.inputs[0].links[0].from_node, old.inputs[0].links[0].from_node
                if a.type == b.type == 'UVMAP':
                    b.uv_map = a.uv_map
            if gone and gone.users == 0:
                bpy.data.images.remove(gone)
            material.rewire(mat)
        ops.state(context).layer = self.target
        return {'FINISHED'}


# ------------------------------------------------------------------ painting

def new_mask(ob, mat, mix):
    """Add an empty mask image to a layer. Makes a UV map when the object has no usable one."""
    try:
        uv = bake.pick_uv(ob, 'ACTIVE')
    except bake.BakeError:
        uv = bake.pick_uv(ob, 'NEW')
    image = bpy.data.images.new(f"{mat.name} Mask", 2048, 2048, alpha=False, is_data=True)
    image.generated_color = (0, 0, 0, 1)
    image[IS_MASK] = True
    image.pack()                # lives inside the .blend
    nodes = mat.node_tree.nodes
    tex, coord = nodes.new('ShaderNodeTexImage'), nodes.new('ShaderNodeUVMap')
    tex.image, tex.label = image, "Painted mask"
    tex[material.ROLE], tex[material.ORDER] = "mask", mix[material.ORDER]
    coord.uv_map = uv
    coord.location = (mix.location.x - 600, -1200)
    mat.node_tree.links.new(coord.outputs[0], tex.inputs[0])
    material.rewire(mat)
    return tex


def mask_uv(ob, name):
    """Choose the UV map a mask reads. The material can be on objects whose maps have other names: then the mesh gets
    a copy of its own map under that name."""
    uvs = ob.data.uv_layers
    if not name:                # the mask reads the map each object is shown with
        name = next((u.name for u in uvs if u.active_render), "")
    if name not in uvs:
        try:
            own = bake.pick_uv(ob, 'ACTIVE')
        except bake.BakeError:
            own = bake.pick_uv(ob, 'NEW')
        if own != name:
            uvs.active = uvs[own]
            if uvs.new(name=name) is None:
                raise bake.BakeError("the mesh already has the maximum of 8 UV maps")
    uvs.active = uvs[name]


class MATGEN_OT_mask_paint(_OnLayer, bpy.types.Operator):
    bl_idname = "materials_gen.mask_paint"
    bl_label = "Paint Mask"
    bl_description = "Paint where this layer shows: white adds it, black removes it, X swaps the two"

    @classmethod
    def poll(cls, context):
        if not super().poll(context):
            return False
        if context.object.type != 'MESH' or not context.object.data.is_editable:
            cls.poll_message_set("Only meshes can be painted")
        elif context.mode not in ('OBJECT', 'PAINT_TEXTURE'):
            cls.poll_message_set("Go to Object Mode")
        else:
            return True
        return False

    def execute(self, context):
        if context.mode == 'PAINT_TEXTURE':
            bpy.ops.object.mode_set(mode='OBJECT')
        _listen()
        ob, mat, mix = context.object, ops.active_material(context), ops.chosen(context)[2]
        tex, new = material.mask_node(mat, mix), False
        if tex is None or tex.image is None:
            if tex is not None:
                mat.node_tree.nodes.remove(tex)
            try:
                tex = new_mask(ob, mat, mix)
            except bake.BakeError as e:
                self.report({'ERROR'}, f"Cannot paint here: {e}")
                return {'CANCELLED'}
            new = True
        if mask_type(mix) != 'PAINTED':
            material.set_values(mix, mask_values('PAINTED'))
        # paint into the UV map the mask reads
        uv = tex.inputs[0].links[0].from_node.uv_map if tex.inputs[0].is_linked else ""
        try:
            mask_uv(ob, uv)
        except bake.BakeError as e:
            self.report({'ERROR'}, f"Cannot paint here: {e}")
            return {'CANCELLED'}
        if brushes.prepare() or new:
            _step()             # without it Blender 4.2 loses the strokes with an undo
        mat.node_tree.nodes.active = tex
        settings = context.scene.tool_settings
        settings.image_paint.mode = 'IMAGE'
        settings.image_paint.canvas = tex.image
        bpy.ops.object.mode_set(mode='TEXTURE_PAINT')
        brushes.begin(context)
        brushes.use(context, brushes.active(context))
        unified = brushes.unified(context)
        for target in (unified, settings.image_paint.brush):
            if target and hasattr(target, "secondary_color"):
                target.color, target.secondary_color = (1, 1, 1), (0, 0, 0)
        return {'FINISHED'}


class MATGEN_OT_mask_done(bpy.types.Operator):
    bl_idname = "materials_gen.mask_done"
    bl_label = "Finish Painting"
    bl_description = "Go back to Object Mode. The mask is stored in the .blend"
    bl_options = {'UNDO'}

    @classmethod
    def poll(cls, context):
        return context.mode == 'PAINT_TEXTURE'

    def execute(self, context):
        brushes.finish(context)
        bpy.ops.object.mode_set(mode='OBJECT')
        pack_masks()
        _loose.clear()          # this operator makes an undo step
        return {'FINISHED'}


class MATGEN_OT_mask_fill(_OnLayer, bpy.types.Operator):
    bl_idname = "materials_gen.mask_fill"
    bl_label = "Fill Mask"
    bl_options = {'REGISTER'}       # makes its own undo step, before it goes back to painting
    value: EnumProperty(items=[('WHITE', "Fill", ""), ('BLACK', "Clear", "")])

    @classmethod
    def description(cls, context, p):
        return "Show the layer everywhere" if p.value == 'WHITE' else "Erase the whole painted mask"

    def execute(self, context):
        tex = material.mask_node(ops.active_material(context), ops.chosen(context)[2])
        if tex is None or tex.image is None:
            return {'CANCELLED'}
        v, image, painting = float(self.value == 'WHITE'), tex.image, context.mode == 'PAINT_TEXTURE'
        if painting:
            bpy.ops.object.mode_set(mode='OBJECT')
        keep_strokes(painting)
        # a new picture: Blender's own undo of a brush stroke would bring back what was here before the Fill or Clear
        old, image = image, image.copy()
        px = np.full(image.size[0] * image.size[1] * 4, v, np.float32)
        px[3::4] = 1.0
        image.pixels.foreach_set(px)
        image.update()
        image.pack()
        old.user_remap(image)
        bpy.data.images.remove(old)
        _step("Fill Mask" if v else "Clear Mask")
        if painting:
            bpy.ops.object.mode_set(mode='TEXTURE_PAINT')
        return {'FINISHED'}


def _step(text="Paint Mask"):
    """An undo step in the middle of an operator."""
    if not bpy.app.background:
        bpy.ops.ed.undo_push(message=text)


def _masks():
    return [i for i in bpy.data.images if i.get(IS_MASK) and i.library is None]


def _picture(image):
    """The picture file stored in the .blend, or None."""
    return image.packed_file.data if image.packed_file else None


def pack_masks():
    """Store painted strokes in the .blend."""
    for image in _masks():
        if image.has_data and (image.is_dirty or _loose.get(image.session_uid)):
            if not image.is_dirty:      # Blender would look for a file then
                image.pixels[0] = image.pixels[0]
            image.pack()
            _loose[image.session_uid] = False


def keep_strokes(always=False):
    """Before something writes over a mask or deletes it: make sure that Undo finds the strokes again. Not in paint
    mode: there Blender 4.2 makes a step that only knows brush strokes."""
    pack_masks()
    if _loose or always:
        _loose.clear()
        _step()


def own_masks(mat):
    """Give a copied material its own copy of every mask picture."""
    for tex in mat.node_tree.nodes if mat.node_tree else ():
        if tex.type == 'TEX_IMAGE' and tex.get(material.ROLE) == "mask" and tex.image:
            tex.image = tex.image.copy()
            tex.image.name = f"{mat.name} Mask"


@persistent
def _before_save(*_):
    pack_masks()                # Blender does not store painted pixels by itself


def _remember(painting):
    _before.clear()
    for image in _masks():
        px, loose = None, image.is_dirty or _loose.get(image.session_uid, False)
        if loose and image.has_data and not painting:
            px = np.empty(len(image.pixels), np.float32)
            image.pixels.foreach_get(px)
        _before[image.session_uid] = (_picture(image), loose, px)


def _compare():
    """After an undo or redo. Blender takes care of brush strokes, but it forgets which of them are not stored yet
    and sometimes loses them."""
    for image in _masks():
        uid = image.session_uid
        picture, loose, px = _before.get(uid, (None, False, None))
        if uid not in _before:          # it came back
            _show_stored(image)
            _loose.pop(uid, None)
        elif image.has_data:
            if loose or _picture(image) != picture:
                _loose[uid] = True
        elif px is not None:
            image.pixels.foreach_set(px)
            image.update()
        elif picture and not loose and _picture(image) != picture:
            image.source = 'FILE'
            image.pack(data=picture, data_len=len(picture))
            _show_stored(image)
            _loose[uid] = False
        else:
            _loose.pop(uid, None)
    _before.clear()


def _show_stored(image):
    image.buffers_free()
    image.pixels[0]             # read it now: after one more undo it may not be stored
    image.update()


@persistent
def _before_undo(*_):
    _remember(bpy.context.mode == 'PAINT_TEXTURE')      # then the step can be a stroke


@persistent
def _after_undo(*_):
    _compare()
    brushes.again(bpy.context)


@persistent
def _before_redo(*_):
    _remember(False)


@persistent
def _after_redo(*_):
    _compare()
    brushes.again(bpy.context)


HANDLERS = (("save_pre", _before_save), ("undo_pre", _before_undo), ("redo_pre", _before_redo),
            ("undo_post", _after_undo), ("redo_post", _after_redo))


def _listen():
    for name, function in HANDLERS:
        material.listen(getattr(bpy.app.handlers, name), function)


classes = (MATGEN_OT_layer_add, MATGEN_OT_layer_select, MATGEN_OT_layer_remove, MATGEN_OT_layer_move,
           MATGEN_OT_layer_solo, MATGEN_OT_layer_replace, MATGEN_OT_mask_copy, MATGEN_OT_mask_type, MATGEN_OT_mask_paint, MATGEN_OT_mask_done, MATGEN_OT_mask_fill)
_register, _unregister = bpy.utils.register_classes_factory(classes)


def register():
    _register()
    _listen()


def unregister():
    for name, function in HANDLERS:
        material.unlisten(getattr(bpy.app.handlers, name), function)
    _unregister()
