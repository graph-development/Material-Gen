"""Buttons for thin film, caustics and the toon outline."""

import bpy
from bpy.props import EnumProperty

from . import material, ops
from .generators import CLEAR

START = {'FILM': {"Thin Film": 1.0}, 'CAUSTICS': {"Caustics": 1.0}}
MAIN = {'FILM': "Thin Film", 'CAUSTICS': "Caustics"}
OURS = "materials_gen_caustics"         # marks what the button switched on, so only that is switched off
OUTLINE = "materials_gen_outline"


def is_on(mat, kind):
    fx = material.effects_of(mat)
    if fx is None:
        return False
    s = fx.inputs[MAIN[kind]]
    return s.is_linked or s.default_value > 0


class MATGEN_OT_effect(ops._NeedsMaterial, bpy.types.Operator):
    bl_idname = "materials_gen.effect"
    bl_label = "Effect"
    kind: EnumProperty(items=[('FILM', "Thin Film", ""), ('CAUSTICS', "Caustic Light", "")])

    @classmethod
    def poll(cls, context):
        if not super().poll(context):
            return False
        if material.is_volume(ops.active_material(context)):
            cls.poll_message_set("Fog has no surface")
            return False
        return True

    @classmethod
    def description(cls, context, p):
        return ("Rainbow colors of oil, soap bubbles and heated metal, on this material" if p.kind == 'FILM' else
                "A moving net of light on this material, as if the sun shines through water")

    def execute(self, context):
        mat = ops.active_material(context)
        if is_on(mat, self.kind):
            fx = material.effects_of(mat)
            fx.inputs[MAIN[self.kind]].default_value = 0.0
            if not any(is_on(mat, k) for k in MAIN):
                material.remove_effects(mat)
        else:
            material.add_effects(mat, START[self.kind])
        return {'FINISHED'}


# ------------------------------------------------------------------ real caustics

def clear(ob):
    return any(s.material and material.generator_of(s.material) and CLEAR.intersection(material.signature(s.material))
               for s in ob.material_slots)


def casters(scene):
    return [o for o in scene.objects if hasattr(o, "cycles") and o.cycles.is_caustics_caster]


class MATGEN_OT_real_caustics(bpy.types.Operator):
    bl_idname = "materials_gen.real_caustics"
    bl_label = "Real Caustics"
    bl_description = ("Let light bend through the selected glass, water or ice and shine on what is around it. "
                      "Cycles only. Works best on smooth objects")
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        ob = context.object
        if not ob or not hasattr(ob, "cycles"):
            cls.poll_message_set("Needs the Cycles render engine")
            return False
        if not clear(ob):
            cls.poll_message_set("Choose an object with glass, water or ice")
            return False
        return True

    def execute(self, context):
        sc, on = context.scene, not context.object.cycles.is_caustics_caster
        for ob in {context.object, *context.selected_objects}:
            if clear(ob):
                ob.cycles.is_caustics_caster = on
        if on:
            sc.cycles.caustics_refractive = True
            for ob in sc.objects:
                if ob.type == 'LIGHT':
                    target, name = ob.data.cycles, "is_caustics_light"
                elif ob.type in {'MESH', 'CURVE', 'SURFACE', 'FONT', 'META'} and not ob.cycles.is_caustics_caster:
                    target, name = ob.cycles, "is_caustics_receiver"
                else:
                    continue
                owner = ob.data if ob.type == 'LIGHT' else ob
                if owner.library is None and not getattr(target, name):
                    setattr(target, name, True)
                    owner[OURS] = True
        elif not casters(sc):
            for ob in sc.objects:
                owner = ob.data if ob.type == 'LIGHT' else ob
                if owner and owner.get(OURS):
                    if ob.type == 'LIGHT':
                        owner.cycles.is_caustics_light = False
                    else:
                        owner.cycles.is_caustics_receiver = False
                    del owner[OURS]
        if on and not any(o.type == 'LIGHT' for o in sc.objects):
            self.report({'WARNING'}, "Add a lamp too: caustics need one")
        return {'FINISHED'}


# ------------------------------------------------------------------ outline for toon looks

def outline_material():
    for m in bpy.data.materials:
        if m.get(OUTLINE) and m.library is None:
            return m
    m = bpy.data.materials.new("Toon Outline")
    m[OUTLINE] = m[material.HELPER] = True
    if m.node_tree is None:
        m.use_nodes = True
    t = m.node_tree
    t.nodes.clear()
    new = lambda kind, x, y: (lambda n: (setattr(n, "location", (x, y)), n)[1])(t.nodes.new("ShaderNode" + kind))
    out, mix = new("OutputMaterial", 400, 0), new("MixShader", 200, 0)
    ink, gone = new("Emission", 0, -120), new("BsdfTransparent", 0, 0)
    seen, path, geo = new("Math", 0, 200), new("LightPath", -250, 300), new("NewGeometry", -250, 0)
    ink.name = "Ink"
    ink.inputs[0].default_value = (.008, .008, .01, 1)
    # only the camera sees it, and only from the inside, so it neither hides nor shades the object
    seen.operation = 'SUBTRACT'
    t.links.new(path.outputs["Is Camera Ray"], seen.inputs[0])
    t.links.new(geo.outputs["Backfacing"], seen.inputs[1])
    seen.use_clamp = True
    t.links.new(seen.outputs[0], mix.inputs[0])
    t.links.new(gone.outputs[0], mix.inputs[1])
    t.links.new(ink.outputs[0], mix.inputs[2])
    t.links.new(mix.outputs[0], out.inputs[0])
    m.use_backface_culling = True
    m.diffuse_color = (0, 0, 0, 0)          # invisible in Solid view
    return m


def ink(mat):
    n = mat.node_tree.nodes.get("Ink") if mat and mat.node_tree else None
    return n.inputs[0] if n else None


def _outline_tree():
    for t in bpy.data.node_groups:
        if t.get(OUTLINE) and t.library is None:
            return t
    t = bpy.data.node_groups.new("MG Outline", 'GeometryNodeTree')
    t[OUTLINE] = True
    t.is_modifier = True
    t.interface.new_socket("Geometry", in_out='INPUT', socket_type='NodeSocketGeometry')
    s = t.interface.new_socket("Thickness", in_out='INPUT', socket_type='NodeSocketFloat')
    s.default_value, s.min_value, s.max_value, s.subtype = .02, 0.0, 10.0, 'DISTANCE'
    t.interface.new_socket("Geometry", in_out='OUTPUT', socket_type='NodeSocketGeometry')
    n = {}
    for key, kind, x, y in (("in", 'NodeGroupInput', -700, 0), ("normal", 'GeometryNodeInputNormal', -700, -200), ("scale", 'ShaderNodeVectorMath', -500, -200),
                            ("move", 'GeometryNodeSetPosition', -300, -100), ("flip", 'GeometryNodeFlipFaces', -100, -100),
                            ("mat", 'GeometryNodeSetMaterial', 100, -100), ("join", 'GeometryNodeJoinGeometry', 300, 0), ("out", 'NodeGroupOutput', 500, 0)):
        n[key] = t.nodes.new(kind)
        n[key].location = (x, y)
    n["mat"].name = "Set Material"          # Blender translates the names of new nodes
    n["scale"].operation = 'SCALE'
    n["mat"].inputs["Material"].default_value = outline_material()
    link = t.links.new
    link(n["normal"].outputs[0], n["scale"].inputs[0])
    link(n["in"].outputs["Thickness"], n["scale"].inputs["Scale"])
    link(n["in"].outputs["Geometry"], n["move"].inputs["Geometry"])
    link(n["scale"].outputs[0], n["move"].inputs["Offset"])
    link(n["move"].outputs[0], n["flip"].inputs[0])
    link(n["flip"].outputs[0], n["mat"].inputs["Geometry"])
    link(n["mat"].outputs[0], n["join"].inputs[0])
    link(n["in"].outputs["Geometry"], n["join"].inputs[0])
    link(n["join"].outputs[0], n["out"].inputs[0])
    return t


def outline_of(ob):
    return next((m for m in ob.modifiers if m.type == 'NODES' and m.node_group and m.node_group.get(OUTLINE)), None)


def ink_of(mod):
    """Where the color of this outline is, or None."""
    node = next((n for n in mod.node_group.nodes if n.bl_idname == 'GeometryNodeSetMaterial'), None)
    mat = node.inputs["Material"].default_value if node else None
    return ink(mat) if mat else None


def slider(mod, name):
    """(owner, property name) of a modifier's slider. Blender 5.2 moved these values."""
    key = next(s.identifier for s in mod.node_group.interface.items_tree
               if s.item_type == 'SOCKET' and s.in_out == 'INPUT' and s.name == name)
    new = getattr(mod, "properties", None)
    return (getattr(new.inputs, key), "value") if new else (mod, f'["{key}"]')


def set_input(mod, name, value):
    owner, key = slider(mod, name)
    if key == "value":
        owner.value = value
    else:
        mod[key[2:-2]] = value


def get_input(mod, name):
    owner, key = slider(mod, name)
    return owner.value if key == "value" else mod.get(key[2:-2])


def thickness(mod):
    return slider(mod, "Thickness")


def set_thickness(mod, value):
    set_input(mod, "Thickness", value)


class MATGEN_OT_outline(bpy.types.Operator):
    bl_idname = "materials_gen.outline"
    bl_label = "Outline"
    bl_description = "Draw an ink line around the selected meshes, on or off"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        if context.object and context.object.type == 'MESH' and context.object.is_editable:
            return True
        cls.poll_message_set("Choose a mesh")
        return False

    def execute(self, context):
        from . import decals
        on = outline_of(context.object) is None
        for ob in {context.object, *context.selected_objects}:
            if ob.type != 'MESH' or not ob.is_editable or ob.get(material.DECAL):
                continue
            old = outline_of(ob)
            if old and not on:
                ob.modifiers.remove(old)
            elif on and not old:
                m = ob.modifiers.new("MG Outline", 'NODES')
                m.node_group = _outline_tree()
                m.show_expanded = False
                size = max(ob.dimensions) / max(1e-6, max(abs(s) for s in ob.matrix_world.to_scale()))
                set_thickness(m, max(1e-5, size * .008))
        decals.skip_ink()
        return {'FINISHED'}


class MATGEN_OT_true_colors(bpy.types.Operator):
    bl_idname = "materials_gen.true_colors"
    bl_label = "Show True Colors"
    bl_description = "Switch this scene's View Transform to Standard, so toon colors look as you chose them"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        view = context.scene.view_settings
        view.view_transform = 'Standard'
        view.look = 'None'
        return {'FINISHED'}


classes = (MATGEN_OT_effect, MATGEN_OT_true_colors, MATGEN_OT_real_caustics, MATGEN_OT_outline)
register, unregister = bpy.utils.register_classes_factory(classes)
