"""Recognize a texture set and wire a new, editable Principled material."""

import os
import re

import bpy
from bpy.props import BoolProperty, CollectionProperty, EnumProperty, StringProperty
from bpy_extras.io_utils import ImportHelper

from . import imageio, material, ops
from .nodekit import Kit

MAPS = {
    "Base Color": r"base[ _.-]*colou?r|albedo|diffuse|diff|colou?r|col|bc",
    "ORM": r"orm|arm|(?:(?:ambient[ _.-]*)?occlusion|ao)[ _.-]*rough(?:ness)?[ _.-]*metal(?:lic|ness)?",
    "AO": r"ao|ambient[ _.-]*occlusion|occlusion",
    "Metallic": r"metal(?:lic|ness)?|mtl",
    "Roughness": r"rough(?:ness)?|rgh",
    "Opacity": r"opacity|alpha|transparency",
    "Normal": r"(?:normal(?:[ _.-]*map)?|nor|nrm)(?:[ _.-]*(?:dx|gl|direct[ _.-]*x|open[ _.-]*gl))?",
    "Height": r"height|disp(?:lacement)?|bump",
    "Emission": r"emission|emissive|emit|glow",
}
_PATTERN = re.compile(r"(?:^|[._ -])(" + "|".join(MAPS.values()) + r")(?=$|[._ -])", re.I)


def recognize(filename):
    stem = os.path.splitext(os.path.basename(filename))[0]
    # Prefer the last role, so e.g. Metal_Plate_BaseColor is a colour map.
    matches = list(_PATTERN.finditer(re.sub(r"(?<=[a-z])(?=[A-Z])", "_", stem)))
    if not matches:
        return None
    match = matches[-1]
    role = next(k for k, pattern in MAPS.items() if re.fullmatch(pattern, match[1], re.I))
    if match.start() == 0 and match.end() < len(match.string) and match[1].lower() in {"metal", "arm"}:
        return None
    dx = role == "Normal" and re.sub(r"[ _.-]", "", match[1]).lower().endswith(("dx", "directx"))
    name = match.string[:match.start()].strip(" ._-").replace("_", " ")
    return role, dx, name


def collect(paths):
    found, directx, ignored, name = {}, False, [], ""
    for path in sorted(paths):
        if os.path.basename(path).startswith("._"):
            continue
        info = recognize(path)
        if not info:
            ignored.append(os.path.basename(path))
            continue
        key, dx, stem = info
        if stem and (not name or key == "Base Color"):
            name = stem
        if key in found:
            if key != "Normal" or dx == directx:
                raise ValueError(f"Choose only one {key} map")
            if dx:                         # prefer Blender's native OpenGL convention
                continue
        found[key] = path
        if key == "Normal":
            directx = dx
    if not found:
        raise ValueError("No maps recognized. Try names like Stone_BaseColor or Stone_NormalGL")
    if all(k in found for k in ("AO", "Metallic", "Roughness")):
        found.pop("ORM", None)
    return name or "Texture Set", found, directx, ignored


def _load(key, path, created):
    # An existing image may already be used with another colour space.
    image = bpy.data.images.load(path, check_existing=False)
    created.append(image)
    if min(image.size) < 1:
        raise ValueError(f"Could not read {os.path.basename(path)}")
    imageio.make_relative(image)
    settings = image.colorspace_settings
    settings.is_data = key not in ("Base Color", "Emission")
    if not settings.is_data:
        settings.name = 'Linear Rec.709' if path.lower().endswith(('.exr', '.hdr')) else 'sRGB'
    return image


def _planes(k, vec, box):
    if not box:
        return [vec]
    x, y, z = k.separate(vec)
    return [k.combine(y, z), k.combine(z, x), k.combine(x, y)]


def _weights(k, normal):
    # Fourth powers give soft transitions without washing out the face centres.
    square = k.stretch(normal, normal)
    fourth = k.stretch(square, square)
    total = k.vmath('DOT_PRODUCT', fourth, (1, 1, 1))
    return k.separate(k.vmath('SCALE', fourth, k.math('DIVIDE', 1, total), "Box weights"))


def _blend(k, values, weights):
    if not weights:
        return values[0]
    a, b, c = [k.vmath('SCALE', v, w) for v, w in zip(values, weights)]
    return k.vmath('ADD', k.vmath('ADD', a, b), c, "Blend faces")


def _normal(k, colors, dx, weights, normal):
    if dx:
        colors = [k.vmath('ADD', k.stretch(c, (1, -1, 1)), (0, 1, 0), "DirectX to OpenGL") for c in colors]
    if not weights:
        node = k.node("NormalMap", "Tangent normal")
        k.put(node.inputs["Color"], colors[0])
        return node.outputs[0]

    # Each plane has its own U and V axes. Project its detail onto the actual
    # tangent plane. A neutral map must leave even a curved surface unchanged.
    details = []
    for axis, color in enumerate(colors):
        u, v, z = k.separate(k.vmath('SUBTRACT', k.vmath('SCALE', color, 2), (1, 1, 1)))
        tangent = [0, 0, 0]
        tangent[(axis + 1) % 3], tangent[(axis + 2) % 3] = u, v
        details.append(k.vmath('SCALE', k.combine(*tangent), k.math('DIVIDE', 1, k.max(z, .05))))
    detail = _blend(k, details, weights)
    along = k.vmath('DOT_PRODUCT', normal, detail)
    result = k.vmath('ADD', detail, k.vmath('SCALE', normal, k.invert(along)))
    world = k.node("VectorTransform", "Box normal", vector_type='NORMAL', convert_from='OBJECT', convert_to='WORLD')
    k.put(world.inputs[0], result)
    return k.vmath('NORMALIZE', world.outputs[0])


CONTROL = "mg_texture_control"


def controls(context):
    ob = context.object
    mat = ob.active_material if ob else None
    if not mat or mat.library or not mat.is_editable or not mat.node_tree:
        return None
    nodes = {n.get(CONTROL): n for n in mat.node_tree.nodes if n.get(CONTROL)}
    scale, switch, strength = (nodes.get(key) for key in ("scale", "switch", "strength"))
    if (scale and switch and strength and scale.type == switch.type == 'VALUE'
            and strength.type == 'MIX' and strength.data_type == 'FLOAT'):
        return scale.outputs[0], switch.outputs[0], Kit.by_id(strength.inputs, "Factor_Float")


def _variation(k, vec, box):
    # All channels share these masks. Translate only, never mirror or rotate
    # the tangent basis. Narrow smooth transitions preserve high frequencies.
    switch = k.node("Value", "Anti-Tile")
    switch[CONTROL] = "switch"
    switch.outputs[0].default_value = 0
    amount = k.mix(1.0, 0, switch.outputs[0], "Anti-Tile Strength")
    amount.node[CONTROL] = "strength"
    noise = k.noise(vec, 1.35, 2, .52, label="Tile variation")
    low = k.mul(amount, k.remap(noise, .41, .50, 1, 0))
    high = k.mul(amount, k.remap(noise, .50, .59))
    samples = [(None, _planes(k, vec, box))]
    for mask, offset in ((low, (.38, .59, .23)), (high, (.73, .26, .68))):
        samples.append((mask, _planes(k, k.vmath('ADD', vec, offset, "Tile offset"), box)))
    return samples


def _sample(k, key, image, samples):
    colors = []
    for i in range(len(samples[0][1])):
        label = key if len(samples[0][1]) == 1 else f"{key} · {'XYZ'[i]}"
        for j, (mask, planes) in enumerate(samples):
            tex = k.node("TexImage", label if j == 0 else f"{label} · {j}", image=image)
            k.put(tex.inputs[0], planes[i])
            if j == 0:
                color = tex.outputs[0]
            else:
                color = k.mix_col(mask, color, tex.outputs[0], label=label)
        # Encoded RGB blends linearly. Normalize after decoding, before the
        # tangent transform or the per-face slope calculation.
        if key == "Normal":
            signed = k.vmath('SUBTRACT', color, (.5, .5, .5))
            unit = k.vmath('NORMALIZE', signed)
            color = k.vmath('ADD', k.vmath('SCALE', unit, .5), (.5, .5, .5), "Unit normal")
        colors.append(color)
    return colors


def _layout(k, bsdf, out, lanes):
    """Keep each channel on its own row. Shared coordinates sit at the left."""
    k.arrange()
    channels = {n for lane in lanes.values() for n in lane}
    shared = []
    for n in k.tree.nodes:
        n.select = False
        if n not in (bsdf, out) and n not in channels:
            shared.append(n)

    def place(nodes, top):
        levels = {}
        for n in nodes:
            col = round(n.location.x / 230)
            y = levels.get(col, top)
            n.location = ((col + 1) * 280, y)
            n.width = 215
            n.hide = n.type not in {'TEX_COORD', 'NORMAL_MAP', 'BUMP', 'VALUE'} and not n.get(CONTROL)
            levels[col] = y - (80 if n.hide else 310)
        return min(levels.values(), default=top)

    # Some shared inputs (e.g. box weights) feed the end of a long branch.
    # Pull them back next to the other controls.
    boundary = min(n.location.x for n in channels) - 230
    for n in shared:
        n.location.x = min(boundary, n.location.x)
    top = 170 * len(lanes)
    for lane in lanes.values():
        top = place(lane, top) - 70
    place(shared, 500)
    bsdf.location, out.location = (0, 300), (320, 300)
    k.tree.nodes.active = bsdf


def build(mat, images, directx, box):
    if mat.node_tree is None:
        mat.use_nodes = True
    mat.node_tree.nodes.clear()
    k = Kit(mat.node_tree)
    tc = k.node("TexCoord")
    scale = k.node("Value", "Texture Scale")
    scale[CONTROL] = "scale"
    scale.outputs[0].default_value = 1
    vec = k.vmath('SCALE', tc.outputs["Object" if box else "UV"], scale.outputs[0])
    samples = _variation(k, vec, box)
    normal = tc.outputs["Normal"]
    weights = _weights(k, normal) if box else None
    maps, lanes = {}, {}
    for key in MAPS:
        if key not in images:
            continue
        before = set(k.tree.nodes)
        colors = _sample(k, key, images[key], samples)
        if key == "Normal":
            maps[key] = _normal(k, colors, directx, weights, normal)
        else:
            maps[key] = _blend(k, colors, weights)
        lanes[key] = [n for n in k.tree.nodes if n not in before]

    if "ORM" in maps:
        rgb = k.node("SeparateColor", "ORM · AO / Rough / Metal", mode='RGB')
        lanes["ORM"].append(rgb)
        k.put(rgb.inputs[0], maps["ORM"])
        for i, key in enumerate(("AO", "Roughness", "Metallic")):
            maps.setdefault(key, rgb.outputs[i])
    if "AO" in maps:
        maps["Base Color"] = k.mix_col(1, maps.get("Base Color", (1, 1, 1, 1)), maps["AO"],
                                       blend='MULTIPLY', label="Ambient occlusion")
        lanes.get("Base Color", lanes.get("AO", lanes.get("ORM"))).append(maps["Base Color"].node)
    if "Height" in maps:
        maps["Normal"] = k.bump(maps["Height"], .35, .05, maps.get("Normal"))
        lanes["Height"].append(maps["Normal"].node)
    bsdf = k.node("BsdfPrincipled")
    for key in ("Base Color", "Metallic", "Roughness", "Normal"):
        k.put(bsdf.inputs[key], maps.get(key))
    k.put(bsdf.inputs["Alpha"], maps.get("Opacity"))
    if "Emission" in maps:
        k.put(bsdf.inputs["Emission Color"], maps["Emission"])
        bsdf.inputs["Emission Strength"].default_value = 1
    out = k.node("OutputMaterial")
    k.put(out.inputs["Surface"], bsdf.outputs[0])
    _layout(k, bsdf, out, lanes)


class MATGEN_OT_textures(bpy.types.Operator, ImportHelper):
    bl_idname = "materials_gen.textures"
    bl_label = "Quick Texture Setup"
    bl_description = "Choose maps from one texture set for the active mesh. Separate maps override packed ORM channels"
    bl_options = {'UNDO'}

    files: CollectionProperty(type=bpy.types.OperatorFileListElement, options={'HIDDEN', 'SKIP_SAVE'})
    directory: StringProperty(subtype='DIR_PATH', options={'HIDDEN', 'SKIP_SAVE'})
    filter_image: BoolProperty(default=True, options={'HIDDEN'})
    projection: EnumProperty(name="Projection", items=[
        ('AUTO', "Auto", "Use UVs if available, otherwise project onto the sides of a box"),
        ('UV', "UV", "Use the mesh's render UV map"),
        ('BOX', "Box", "Blend three projections in object space, without UVs"),
    ])

    @classmethod
    def poll(cls, context):
        ob = context.object
        if (context.mode == 'OBJECT' and ob and ob.type == 'MESH' and ob.is_editable
                and ob.data.is_editable and not ob.library and not ob.data.library):
            return True
        cls.poll_message_set("Choose an editable mesh in Object Mode")
        return False

    def execute(self, context):
        ob = context.object
        box = self.projection == 'BOX' or (self.projection == 'AUTO' and not ob.data.uv_layers)
        if not box and not ob.data.uv_layers:
            self.report({'ERROR'}, "This mesh has no UV map. Choose Box or Auto")
            return {'CANCELLED'}
        paths = [os.path.join(self.directory, f.name) for f in self.files if f.name] or [self.filepath]
        mat, created = None, []
        try:
            name, found, dx, ignored = collect(paths)
            images = {key: _load(key, bpy.path.abspath(path), created) for key, path in found.items()}
            mat = bpy.data.materials.new(name)
            build(mat, images, dx, box)
            if ob.data.users > 1:
                if ob.material_slots:
                    ob.material_slots[ob.active_material_index].link = 'OBJECT'
                else:
                    ob.data = ob.data.copy()
            ops.put_on_object(ob, mat, 'ACTIVE')
        except (RuntimeError, OSError, TypeError, ValueError, KeyError, AttributeError) as exc:
            if mat and not mat.users:
                bpy.data.materials.remove(mat)
            for image in created:
                if not image.users:
                    bpy.data.images.remove(image)
            self.report({'ERROR'}, f"Could not set up textures. {exc}")
            return {'CANCELLED'}
        material.sync_normals(ob)
        note = f" · Skipped {len(ignored)} unknown files" if ignored else ""
        self.report({'INFO'}, f"{mat.name} · {len(images)} maps · {'Box' if box else 'UV'}{note}")
        return {'FINISHED'}


class MATGEN_OT_anti_tile(bpy.types.Operator):
    bl_idname = "materials_gen.anti_tile"
    bl_label = "Anti-Tile"
    bl_description = "Hide repeated patterns by blending offset copies of every map together"
    bl_options = {'UNDO'}

    @classmethod
    def poll(cls, context):
        return controls(context) is not None

    def execute(self, context):
        switch = controls(context)[1]
        switch.default_value = 0 if switch.default_value > .5 else 1
        return {'FINISHED'}


register, unregister = bpy.utils.register_classes_factory((MATGEN_OT_textures, MATGEN_OT_anti_tile))
