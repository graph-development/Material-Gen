"""Logos, stickers and signs on top of a model.

A decal is an object of its own: a fine grid whose modifier drops it onto the model below. So it can be moved, turned
and resized at any time, and the model and its material stay as they are."""

import math
import os

import bpy
import numpy as np
from bpy.props import BoolProperty, EnumProperty, StringProperty
from bpy_extras import view3d_utils
from mathutils import Matrix, Vector

from . import balls, effects, generators as gen, material

TREE = "materials_gen_decal_tree"           # marks the modifier's node tree
PICTURE = "materials_gen_decal_picture"     # marks our own pictures, with their kind
NORMAL = "materials_gen_decal_normal"       # stored on the grid: the way the model's surface faces
CELLS = 64                                  # of the grid, across its width
UP, DOWN = .3, .6                           # how far above and below the grid the model is looked for, in widths

KINDS = {
    'WARNING': ("Warning", "Yellow triangle with an exclamation mark"),
    'NO_ENTRY': ("No Entry", "Red circle with a white bar"),
    'STRIPES': ("Stripes", "Black and yellow warning stripes"),
    'ARROW': ("Arrow", "White arrow"),
    'BARCODE': ("Barcode", "White sticker with bars"),
    'LABEL': ("Label", "Sticker with a colored head and lines"),
}


def is_decal(ob):
    return bool(ob and ob.get(material.DECAL))


def modifier(ob):
    return next((m for m in ob.modifiers if m.type == 'NODES' and m.node_group and m.node_group.get(TREE)), None)


def shader(ob):
    """The node with this decal's sliders, or None."""
    mat = ob.active_material
    return next((n for n in mat.node_tree.nodes if n.type == 'GROUP' and n.node_tree and n.node_tree.get(gen.TAG) == 'DECAL'), None) \
        if mat and mat.node_tree else None


# ------------------------------------------------------------------ our own pictures

def _cover(distance, soft=1.5 / 512):
    """1 inside a shape (distance below 0), 0 outside, smooth over about one pixel."""
    return np.clip(.5 - distance / soft, 0, 1)


def _box(x, y, cx, cy, w, h, r=0.0):
    dx, dy = np.abs(x - cx) - w / 2 + r, np.abs(y - cy) - h / 2 + r
    return np.hypot(np.maximum(dx, 0), np.maximum(dy, 0)) + np.minimum(np.maximum(dx, dy), 0) - r


def _triangle(x, y, cx, cy, size, r):
    """Pointing up, with round corners."""
    d = np.full_like(x, -9.0)
    for a in (90, 210, 330):
        n = math.radians(a + 180)
        d = np.maximum(d, (x - cx) * math.cos(n) + (y - cy) * math.sin(n) - size)
    corner = np.full_like(x, 9.0)
    for a in (90, 210, 330):
        p = math.radians(a)
        corner = np.minimum(corner, np.hypot(x - cx - math.cos(p) * (2 * size - 2 * r), y - cy - math.sin(p) * (2 * size - 2 * r)) - r)
    inner = np.full_like(x, -9.0)       # the straight sides end where the round corners begin
    for a in (90, 210, 330):
        p = math.radians(a)
        inner = np.maximum(inner, (x - cx) * math.cos(p) + (y - cy) * math.sin(p) - (2 * size - 1.5 * r))
    return np.minimum(np.maximum(d, inner), np.maximum(corner, d))


def draw(kind, high=512):
    """(height, width, 4) colors of one of our pictures, as they look on screen; the first row is the bottom."""
    wide = {'STRIPES': 4.0, 'ARROW': 2.0, 'BARCODE': 1.6, 'LABEL': 1.6}.get(kind, 1.0)
    w = int(high * wide)
    y, x = np.mgrid[0:high, 0:w].astype(np.float32)
    x, y = (x + .5) / high, (y + .5) / high
    out = np.zeros((high, w, 4), np.float32)

    def paint(distance, color):
        a = _cover(distance)[..., None]
        out[..., :3] = np.where(out[..., 3:] > 0, out[..., :3] * (1 - a) + np.array(color, np.float32) * a, color)
        out[..., 3:] = np.maximum(out[..., 3:], a)
    black, white, yellow = (.04, .04, .045), (.93, .93, .91), (.98, .76, .06)
    if kind == 'WARNING':
        paint(_triangle(x, y, .5, .36, .3, .07), black)
        paint(_triangle(x, y, .5, .36, .255, .045), yellow)
        paint(_box(x, y, .5, .44, .075 - (.56 - y) * .12, .27, .02), black)
        paint(np.hypot(x - .5, y - .225) - .045, black)
    elif kind == 'NO_ENTRY':
        paint(np.hypot(x - .5, y - .5) - .48, white)
        paint(np.hypot(x - .5, y - .5) - .45, (.78, .05, .07))
        paint(_box(x, y, .5, .5, .62, .15, .015), white)
    elif kind == 'STRIPES':
        paint(_box(x, y, 2, .5, 3.97, .97, .02), yellow)
        slant = np.abs((x + y) % 1.0 - .5) - .25
        paint(np.maximum(slant * .7071, _box(x, y, 2, .5, 3.97, .97, .02)), black)
    elif kind == 'ARROW':
        head = np.maximum((x - 1.94) * .7071 + np.abs(y - .5) * .7071, 1.44 - x)
        paint(np.minimum(_box(x, y, .77, .5, 1.42, .34, .01), head), white)
    elif kind == 'BARCODE':
        paint(_box(x, y, .8, .5, 1.57, .97, .05), white)
        rng, at = np.random.default_rng(7), .14
        while at < 1.44:
            bar = float(rng.choice((.012, .012, .024, .036)))
            paint(_box(x, y, at + bar / 2, .57, bar, .62), black)
            at += bar + float(rng.choice((.012, .018, .03)))
        for n in range(12):
            paint(_box(x, y, .2 + n * .109, .155, .05, .075, .012), black)
    else:
        paint(_box(x, y, .8, .5, 1.57, .97, .06), white)
        paint(np.maximum(_box(x, y, .8, .5, 1.49, .89, .04), .68 - y), (.05, .22, .5))
        paint(_box(x, y, .5, .81, .66, .09, .015), white)
        for n, long in enumerate((1.28, 1.28, .8)):
            paint(_box(x, y, .16 + long / 2, .55 - n * .15, long, .045, .01), (.25, .25, .27))
    return out


def picture(kind):
    """Our picture as an image that lives inside the .blend."""
    for i in bpy.data.images:
        if i.get(PICTURE) == kind and i.library is None:
            return i
    px = draw(kind)
    image = bpy.data.images.new(f"Decal {KINDS[kind][0]}", px.shape[1], px.shape[0], alpha=True)
    image.alpha_mode = 'CHANNEL_PACKED'
    image.pixels.foreach_set(px.ravel())
    image.update()
    image.pack()
    image[PICTURE] = kind
    return image


# ------------------------------------------------------------------ the material

LOOK = ("Wear", "Fading", "Roughness", "Metallic", "Opacity", "Hide White", "Tint", "Tint Color")


def build_shader(k):
    F, C, V = gen.F, gen.C, gen.V
    i, o = gen._io(k, [
        ("Picture", C, (1, 1, 1, 1)), ("Alpha", F, 1.0, 0.0, 1.0), ("Width", F, 1.0, 0.01, 100.0),
        ("Wear", F, 0.15, 0.0, 1.0, "Scratched and chipped, like an old print"),
        ("Fading", F, 0.0, 0.0, 1.0, "Pale from sun and age"),
        ("Roughness", F, 0.45, 0.0, 1.0, "0 is glossy, 1 is dull"),
        ("Metallic", F, 0.0, 0.0, 1.0, "1 looks like metal foil"),
        ("Opacity", F, 1.0, 0.0, 1.0, "How much it covers"),
        ("Hide White", F, 0.0, 0.0, 1.0, "Cuts away a white background, for pictures without transparency"),
        ("Tint", F, 0.0, 0.0, 1.0, "Prints the whole decal in the color below"),
        ("Tint Color", C, (1, 1, 1, 1)),
        ("Seed", F, 0.0, 0.0, 10000.0),
    ], [("Color", C), ("Alpha", F), ("Roughness", F), ("Metallic", F), ("Normal", V)])
    uv = k.stretch(k.node("TexCoord").outputs['UV'], k.combine(i["Width"], 1.0, 1.0), "Even in both directions")
    at = k.vmath('ADD', uv, k.combine(k.mul(i["Seed"], .37), k.mul(i["Seed"], .73), 0.0))
    chips = k.remap(k.noise(at, 5.0, 8.0, .68, label="Chips"), .28, .72, smooth=False)
    lines = k.noise(k.stretch(at, (1.6, 26.0, 1.0)), 2.2, 3.0, .6, .25, label="Scratches")
    lines = k.remap(k.math('ABSOLUTE', k.sub(lines, .5)), 0.0, .05, .3, 0.0, label="Thin lines")
    left = k.sub(chips, lines)
    cut = k.mix(i["Wear"], -.35, .85, "How much is gone")
    stays = k.remap(left, cut, k.add(cut, .07), label="Print that is left")
    r, g, b = k.separate(i["Picture"])
    pale = k.math('MINIMUM', k.math('MINIMUM', r, g), b)
    paper = k.mul(k.remap(pale, .75, .92), i["Hide White"], label="White background")
    alpha = k.mul(k.mul(k.mul(i["Alpha"], k.invert(paper)), stays), i["Opacity"], label="Alpha")
    color = k.mix_col(i["Tint"], i["Picture"], i["Tint Color"], label="Tint")
    grey = k.node("RGBToBW")
    k.put(grey.inputs[0], color)
    light = k.add(k.mul(grey.outputs[0], .55), .3)
    old = k.mix_col(.35, k.combine(light, light, light), color, label="Bleached")
    color = k.mix_col(k.mul(i["Fading"], k.add(.7, k.mul(chips, .3))), color, old, label="Fading")
    kept = k.node("Attribute", "The model's surface", attribute_name=NORMAL).outputs['Vector']
    has = k.math('GREATER_THAN', k.vmath('DOT_PRODUCT', kept, kept), .01)
    world = k.node("VectorTransform", "To the world", vector_type='NORMAL', convert_from='OBJECT', convert_to='WORLD')
    k.put(world.inputs[0], k.mix_vec(has, (0.0, 0.0, 1.0), kept, "Never zero"))
    k.put(o["Color"], color)
    k.put(o["Alpha"], alpha)
    k.put(o["Roughness"], k.math('MINIMUM', k.add(i["Roughness"], k.mul(k.mul(i["Fading"], .25), chips)), 1.0))
    k.put(o["Metallic"], i["Metallic"])
    k.put(o["Normal"], k.vmath('NORMALIZE', k.mix_vec(has, k.node("NewGeometry").outputs['Normal'], world.outputs[0])))


gen.GROUPS['DECAL'] = ("Decal", build_shader)


def build_material(image, name):
    mat = bpy.data.materials.new(name)
    mat[material.HELPER] = True             # no ball of its own, and materials are dropped on what is below it
    if mat.node_tree is None:
        mat.use_nodes = True
    t = mat.node_tree
    t.nodes.clear()
    new = lambda kind, x: (lambda n: (setattr(n, "location", (x, 0)), n)[1])(t.nodes.new(kind))
    tex, out, bsdf = new('ShaderNodeTexImage', -700), new('ShaderNodeOutputMaterial', 300), new('ShaderNodeBsdfPrincipled', 0)
    tex.image, tex.extension = image, 'CLIP'
    look = material._group(t, 'DECAL', "MG Decal", (-350, 0))
    look.inputs["Width"].default_value = image.size[0] / max(1, image.size[1])
    look.inputs["Seed"].default_value = float(np.random.randint(1, 999))
    t.links.new(tex.outputs['Color'], look.inputs["Picture"])
    t.links.new(tex.outputs['Alpha'], look.inputs["Alpha"])
    for a, b in (("Color", 'Base Color'), ("Alpha", 'Alpha'), ("Roughness", 'Roughness'), ("Metallic", 'Metallic'), ("Normal", 'Normal')):
        t.links.new(look.outputs[a], bsdf.inputs[b])
    t.links.new(bsdf.outputs[0], out.inputs['Surface'])
    return mat


# ------------------------------------------------------------------ the shape

def _tree():
    for t in bpy.data.node_groups:
        if t.get(TREE) and t.library is None:
            return t
    t = bpy.data.node_groups.new("MG Decal", 'GeometryNodeTree')
    t[TREE] = True
    t.is_modifier = True

    def socket(name, kind, way='INPUT', value=None, low=None, high=None, subtype=None, text=""):
        s = t.interface.new_socket(name, in_out=way, socket_type="NodeSocket" + kind, description=text)
        if subtype:
            s.subtype = subtype
        if value is not None:
            s.default_value, s.min_value, s.max_value = value, low, high
    socket("Geometry", 'Geometry')
    socket("Model", 'Object')
    socket("Size", 'Float', value=1.0, low=.0001, high=10000.0, subtype='DISTANCE', text="Width of the decal")
    socket("Turn", 'Float', value=0.0, low=-math.tau, high=math.tau, subtype='ANGLE', text="Turn it on the surface")
    socket("Lift", 'Float', value=.002, low=0.0, high=.2, text="Distance to the surface. Raise it when displacement hides the decal")
    socket("Geometry", 'Geometry', 'OUTPUT')
    where = [-2200]

    def node(kind, *values, **attrs):
        n = t.nodes.new(kind)
        where[0] += 130
        n.location = (where[0], -260 * (len(t.nodes) % 4))
        for k, v in attrs.items():
            setattr(n, k, v)
        for name, v in values:
            s = n.inputs[name] if isinstance(name, int) else next(s for s in n.inputs if s.name == name and s.enabled)
            if isinstance(v, bpy.types.NodeSocket):
                t.links.new(v, s)
            else:
                s.default_value = v
        return n

    def out(n, name=None):
        return next(s for s in n.outputs if s.enabled and name in (None, s.name))

    def calc(op, a, b=None):
        return out(node('ShaderNodeMath', *[(n, v) for n, v in enumerate((a, b)) if v is not None], operation=op))

    def vec(op, a, b=None):
        if op == 'SCALE':
            return out(node('ShaderNodeVectorMath', (0, a), ("Scale", b), operation=op))
        return out(node('ShaderNodeVectorMath', *[(n, v) for n, v in enumerate((a, b)) if v is not None], operation=op))

    def switch(what, no, yes):
        return out(node('GeometryNodeSwitch', ("Switch", what), ("False", no), ("True", yes), input_type='VECTOR'))
    start = node('NodeGroupInput').outputs
    size = start["Size"]
    # the model, seen from the decal
    model = node('GeometryNodeRealizeInstances', ("Geometry", out(node('GeometryNodeObjectInfo', ("Object", start["Model"]), transform_space='RELATIVE'), "Geometry")))
    ink = node('GeometryNodeMaterialSelection')
    no_ink = node('GeometryNodeDeleteGeometry', ("Geometry", out(model)), ("Selection", out(ink)), domain='FACE')
    ink.name, no_ink.name = "Ink", "No Outline"
    normal = node('GeometryNodeInputNormal')
    if hasattr(normal, "legacy_corner_normals"):
        normal.legacy_corner_normals = False
    model = out(node('GeometryNodeStoreNamedAttribute', ("Geometry", out(no_ink)), ("Name", NORMAL), ("Value", normal.outputs[0]),
                     data_type='FLOAT_VECTOR', domain='CORNER'))
    way = out(node('GeometryNodeInputNamedAttribute', ("Name", NORMAL), data_type='FLOAT_VECTOR'), "Attribute")
    there = calc('GREATER_THAN', out(node('GeometryNodeAttributeDomainSize', ("Geometry", model), component='MESH'), "Face Count"), 0)
    # the grid, in its size and turn
    turn = out(node('ShaderNodeCombineXYZ', ("Z", start["Turn"])))
    scale = out(node('ShaderNodeCombineXYZ', ("X", size), ("Y", size), ("Z", size)))
    grid = out(node('GeometryNodeTransform', ("Geometry", start["Geometry"]), ("Rotation", turn), ("Scale", scale)))
    here = out(node('GeometryNodeInputPosition'))
    # straight down onto the model
    above = vec('ADD', here, out(node('ShaderNodeCombineXYZ', ("Z", calc('MULTIPLY', size, UP)))))
    ray = node('GeometryNodeRaycast', ("Target Geometry", model), ("Attribute", way), ("Source Position", above),
               ("Ray Direction", (0.0, 0.0, -1.0)), ("Ray Length", calc('MULTIPLY', size, UP + DOWN)), data_type='FLOAT_VECTOR')
    faces = out(ray, "Attribute")
    front = lambda n: calc('GREATER_THAN', out(node('ShaderNodeSeparateXYZ', (0, n)), "Z"), .12)
    hit = calc('MULTIPLY', out(ray, "Is Hit"), front(faces))
    # where the model ends, the last points move to its edge, so that the cut is clean
    def nearest(value):
        n = node('GeometryNodeSampleNearestSurface', (0, model), ("Value", value), data_type='FLOAT_VECTOR')
        return out(n, "Value")
    edge, edge_way = nearest(here), nearest(way)
    gap = out(node('ShaderNodeVectorMath', (0, edge), (1, here), operation='DISTANCE'), "Value")
    close = calc('LESS_THAN', gap, calc('MULTIPLY', size, 1.5 / CELLS))
    edge_way = switch(front(edge_way), (0.0, 0.0, 1.0), edge_way)
    keep = calc('MAXIMUM', hit, close)
    faces = vec('NORMALIZE', switch(there, (0.0, 0.0, 1.0), switch(hit, edge_way, faces)))
    place = switch(there, here, switch(hit, edge, out(ray, "Hit Position")))
    place = vec('ADD', place, vec('SCALE', faces, calc('MULTIPLY', start["Lift"], size)))
    grid = out(node('GeometryNodeDeleteGeometry', ("Geometry", grid), ("Selection", calc('MULTIPLY', there, calc('SUBTRACT', 1.0, keep))), domain='POINT'))
    grid = out(node('GeometryNodeStoreNamedAttribute', ("Geometry", grid), ("Name", NORMAL), ("Value", faces), data_type='FLOAT_VECTOR', domain='POINT'))
    grid = out(node('GeometryNodeSetPosition', ("Geometry", grid), ("Position", place)))
    node('NodeGroupOutput', ("Geometry", grid))
    skip_ink(t)
    return t


def skip_ink(tree=None):
    """Decals sit on the model, not on its toon outline. Called again when the first outline is made."""
    ink = next((m for m in bpy.data.materials if m.get(effects.OUTLINE) and m.library is None), None)
    for t in [tree] if tree else [t for t in bpy.data.node_groups if t.get(TREE) and t.library is None]:
        a, b = t.nodes.get("Ink"), t.nodes.get("No Outline")
        if a and b:
            if ink:
                a.inputs["Material"].default_value = ink
            b.mute = ink is None


def _grid(name, high):
    """A flat grid, 1 wide, around its middle."""
    rows = max(2, min(CELLS * 4, round(CELLS * high)))
    u, v = np.meshgrid(np.linspace(0, 1, CELLS + 1), np.linspace(0, 1, rows + 1))
    co = np.stack([u - .5, (v - .5) * high, np.zeros_like(u)], 2).reshape(-1, 3)
    n = np.arange(CELLS * rows).reshape(rows, CELLS)
    a = (n + np.arange(rows)[:, None]).ravel()
    faces = np.stack([a, a + 1, a + CELLS + 2, a + CELLS + 1], 1)
    me = bpy.data.meshes.new(name)
    me.from_pydata(co.tolist(), [], faces.tolist())
    uv = me.uv_layers.new(name="UVMap")
    uv.data.foreach_set("uv", np.stack([u.ravel(), v.ravel()], 1)[faces.ravel()].astype(np.float32).ravel())
    me.shade_smooth()
    return me


# ------------------------------------------------------------------ placing

def set_value(ob, name, value):
    effects.set_input(modifier(ob), name, value)
    ob.update_tag()


def get_value(ob, name):
    return effects.get_input(modifier(ob), name)


def put(ob, target, at, normal, up):
    """Lay the decal on a point of a model. It then follows that model."""
    z = normal.normalized()
    x = up.cross(z)
    x = x.normalized() if x.length > 1e-3 else z.orthogonal().normalized()
    turn = Matrix((x, z.cross(x), z)).transposed().to_4x4()
    scale = ob.scale.copy()
    if ob.parent != target:
        ob.parent = target
    ob.matrix_parent_inverse = target.matrix_world.inverted_safe()
    ob.matrix_basis = Matrix.Translation(at) @ turn @ Matrix.Diagonal((*scale, 1))
    if get_value(ob, "Model") != target:
        set_value(ob, "Model", target)


def upwards(normal, view=None):
    """Which way is up on this surface: the sky, or on a floor what is up in the view."""
    if abs(normal.normalized().z) < .8:
        return Vector((0, 0, 1))
    return view.view_rotation @ Vector((0, 1, 0)) if view else Vector((0, 1, 0))


def inside(ob, dg, at, out):
    """Is this point on the inner side of a model, seen through a hole? Then there are walls all around it. `out` is the
    way from the surface to the viewer. A single sheet, or a model whose faces point inwards, has free space there."""
    seen, back = ob.evaluated_get(dg), ob.matrix_world.inverted_safe()
    out = out.normalized()
    a = out.orthogonal().normalized()
    b = out.cross(a)
    start = back @ (at + out * max(ob.dimensions) * 1e-4)
    walls = 0
    for side in (Vector(), a, -a, b, -b):
        way = back.to_3x3() @ (out + side * 1.5)
        walls += way.length > 0 and seen.ray_cast(start, way.normalized())[0]
    return walls >= 3


def sight_of(context, at):
    """The way you look at a point in the 3D View of this context, or None."""
    space = context.space_data
    if space is None or space.type != 'VIEW_3D' or space.region_3d is None:
        return None
    view = space.region_3d
    if view.is_perspective:
        way = at - view.view_matrix.inverted_safe().translation
        if way.length > 1e-6:
            return way.normalized()
    return view.view_matrix.inverted_safe().to_3x3() @ Vector((0, 0, -1))


def first_spot(target, dg, context=None):
    """Somewhere on the model, before the mouse has chosen: the middle of the side you look at, or of its front."""
    seen = target.evaluated_get(dg)
    m = target.matrix_world
    back = m.inverted_safe()
    box = [m @ Vector(c) for c in target.bound_box]
    middle = sum(box, Vector()) / 8
    far = max((c - middle).length for c in box) * 2 + 1
    ways = [Vector(w) for w in ((0, 1, 0), (0, 0, -1), (-1, 0, 0), (0, -1, 0), (1, 0, 0), (0, 0, 1))]
    sight = sight_of(context, middle) if context else None
    if sight:
        ways.sort(key=lambda w: -round(w.dot(sight), 3))
    for way in ways:
        a, b = back @ (middle - way * far), back @ middle
        hit, at, normal, _ = seen.ray_cast(a, (b - a).normalized())
        if hit:
            normal = (m.to_3x3().inverted_safe().transposed() @ normal).normalized()
            return m @ at, normal if normal.dot(way) < 0 else -normal
    return middle, Vector((0, -1, 0))


def can_carry(ob):
    return ob.type == 'MESH' and not is_decal(ob) and len(ob.data.polygons) > 0


def model_for(context):
    """The model a new decal starts on: the active one, or for an active decal the one it is on."""
    ob = context.object
    if is_decal(ob):
        ob = get_value(ob, "Model") if modifier(ob) else None
    if ob and can_carry(ob) and ob.visible_get():
        return ob
    return next((o for o in context.visible_objects if can_carry(o)), None)


def add(context, target, image, name):
    me = _grid(name, image.size[1] / max(1, image.size[0]))
    ob = bpy.data.objects.new(name, me)
    me.materials.append(build_material(image, name))
    ob[material.DECAL] = True
    ob.visible_shadow = False               # it is as thin as paint
    home = next((c for c in target.users_collection if c.library is None and context.scene in c.users_scene), None) \
        if hasattr(bpy.types.Collection, "users_scene") else None
    if home is None:
        home = next((c for c in target.users_collection if c.library is None and c in [context.scene.collection, *context.scene.collection.children_recursive]),
                    context.scene.collection)
    home.objects.link(ob)
    m = ob.modifiers.new("MG Decal", 'NODES')
    m.node_group = _tree()
    m.show_expanded = False
    set_value(ob, "Size", max(1e-3, max(target.dimensions) * .3))
    context.view_layer.update()
    at, normal = first_spot(target, context.evaluated_depsgraph_get(), context)
    put(ob, target, at, normal, upwards(normal))
    for o in context.selected_objects:
        o.select_set(False)
    ob.select_set(True)
    context.view_layer.objects.active = ob
    return ob


def delete(ob):
    me, mat = ob.data, ob.active_material
    bpy.data.objects.remove(ob)
    if me.users == 0:
        bpy.data.meshes.remove(me)
    if mat and mat.users == 0 and mat.get(material.HELPER):
        material.remove(mat)


class _ObjectMode:
    @classmethod
    def poll(cls, context):
        if context.mode != 'OBJECT':
            cls.poll_message_set("Go to Object Mode")
            return False
        return True


class _OnDecal(_ObjectMode):
    @classmethod
    def poll(cls, context):
        if not super().poll(context):
            return False
        if not is_decal(context.object) or modifier(context.object) is None or not context.object.is_editable:
            cls.poll_message_set("Choose a decal")
            return False
        return True


class MATGEN_OT_decal_add(_ObjectMode, bpy.types.Operator):
    bl_idname = "materials_gen.decal_add"
    bl_label = "Add Decal"
    bl_options = {'UNDO'}
    kind: EnumProperty(items=[('IMAGE', "Your Image", ""), *[(k, *v) for k, v in KINDS.items()]], options={'SKIP_SAVE'})
    filepath: StringProperty(subtype='FILE_PATH', options={'SKIP_SAVE'})
    filter_image: BoolProperty(default=True, options={'HIDDEN', 'SKIP_SAVE'})
    filter_folder: BoolProperty(default=True, options={'HIDDEN', 'SKIP_SAVE'})
    follow: BoolProperty(options={'HIDDEN', 'SKIP_SAVE'})

    @classmethod
    def description(cls, context, p):
        if p.kind == 'IMAGE':
            return "Put your own logo or sticker on a model. A PNG with a transparent background is best"
        return KINDS[p.kind][1] + ". Then click on the model where it should be"

    def invoke(self, context, event):
        self.follow = True
        if self.kind == 'IMAGE':
            context.window_manager.fileselect_add(self)
            return {'RUNNING_MODAL'}
        return self.execute(context)

    def execute(self, context):
        target = model_for(context)
        if target is None:
            self.report({'ERROR'}, "Add a model first. A decal needs something to stick to")
            return {'CANCELLED'}
        if self.kind == 'IMAGE':
            try:
                image = bpy.data.images.load(self.filepath, check_existing=True)
            except RuntimeError:
                image = None
            if image is None or not image.size[0] or not image.size[1]:
                if image and not image.users:
                    bpy.data.images.remove(image)
                self.report({'ERROR'}, "Blender cannot read this picture. Use a PNG or JPG")
                return {'CANCELLED'}
            from . import imageio
            imageio.make_relative(image)
            name = os.path.splitext(os.path.basename(self.filepath))[0]
        else:
            image, name = picture(self.kind), KINDS[self.kind][0]
        add(context, target, image, f"Decal {name}")
        if self.follow and not bpy.app.background:
            bpy.ops.materials_gen.decal_move('INVOKE_DEFAULT', fresh=True)
        return {'FINISHED'}


class MATGEN_OT_decal_move(_OnDecal, bpy.types.Operator):
    bl_idname = "materials_gen.decal_move"
    bl_label = "Move Decal"
    bl_description = "The decal follows the mouse over your models. Click to put it down"
    bl_options = {'UNDO'}
    fresh: BoolProperty(options={'HIDDEN', 'SKIP_SAVE'})

    def invoke(self, context, event):
        ob = self.ob = context.object
        self.before = (ob.parent, ob.matrix_parent_inverse.copy(), ob.matrix_basis.copy(), get_value(ob, "Model"),
                       get_value(ob, "Size"), get_value(ob, "Turn"))
        context.window_manager.modal_handler_add(self)
        context.workspace.status_text_set("Click: put down     Up / Down or wheel: size     Left / Right: turn     Esc: cancel")
        context.window.cursor_modal_set('CROSSHAIR')
        return {'RUNNING_MODAL'}

    def execute(self, context):         # only the mouse can say where
        return {'CANCELLED'}

    def follow(self, context, event):
        area, region = balls.find_view(context.window, event.mouse_x, event.mouse_y)
        if region is None:
            return
        view = region.data or area.spaces.active.region_3d
        for ob, at, normal, _, _ in balls.hits(context, area, region, (event.mouse_x - region.x, event.mouse_y - region.y)):
            if can_carry(ob):
                sight = view3d_utils.region_2d_to_vector_3d(region, view, (event.mouse_x - region.x, event.mouse_y - region.y))
                if normal.dot(sight) > 0:           # only the outside, never the inner side of the far wall
                    normal = -normal
                    if inside(ob, context.evaluated_depsgraph_get(), at, normal):
                        return
                put(self.ob, ob, at, normal, upwards(normal, view))
                area.tag_redraw()
                return

    def done(self, context):
        context.workspace.status_text_set(None)
        context.window.cursor_modal_restore()

    def cancel(self, context):
        self.done(context)

    def modal(self, context, event):
        try:
            ob = self.ob
            ob.name
        except ReferenceError:
            self.done(context)
            return {'CANCELLED'}
        size = {'WHEELUPMOUSE': 1.08, 'UP_ARROW': 1.08, 'WHEELDOWNMOUSE': 1 / 1.08, 'DOWN_ARROW': 1 / 1.08}.get(event.type)
        turn = {'LEFT_ARROW': 1, 'RIGHT_ARROW': -1}.get(event.type)
        if event.type in {'MOUSEMOVE', 'INBETWEEN_MOUSEMOVE'}:
            self.follow(context, event)
        elif event.type in {'ESC', 'RIGHTMOUSE'} and event.value == 'PRESS':
            self.done(context)
            if self.fresh:
                delete(ob)
                return {'FINISHED'}         # an undo step, because adding it was one
            ob.parent, ob.matrix_parent_inverse, ob.matrix_basis = self.before[:3]
            for name, value in zip(("Model", "Size", "Turn"), self.before[3:]):
                set_value(ob, name, value)
            return {'CANCELLED'}
        elif event.type in {'LEFTMOUSE', 'RET', 'NUMPAD_ENTER'} and event.value == 'PRESS':
            self.done(context)
            return {'FINISHED'}
        elif size and event.value == 'PRESS':
            set_value(ob, "Size", get_value(ob, "Size") * size)
        elif turn and event.value == 'PRESS':
            angle = get_value(ob, "Turn") + turn * math.radians(1 if event.shift else 15)
            set_value(ob, "Turn", (angle + math.pi) % math.tau - math.pi)
        elif event.type in {'MIDDLEMOUSE', 'TRACKPADPAN', 'TRACKPADZOOM', 'MOUSEROTATE', 'NDOF_MOTION'} or event.type.startswith('TIMER'):
            return {'PASS_THROUGH'}         # turning the view goes on
        for a in context.window.screen.areas:
            if a.type == 'VIEW_3D':
                a.tag_redraw()
        return {'RUNNING_MODAL'}


class MATGEN_OT_decal_delete(_OnDecal, bpy.types.Operator):
    bl_idname = "materials_gen.decal_delete"
    bl_label = "Delete Decal"
    bl_description = "Remove this decal. The model stays as it is"
    bl_options = {'UNDO'}

    def execute(self, context):
        ob = context.object
        model = get_value(ob, "Model")
        delete(ob)
        if model and model.visible_get():
            model.select_set(True)
            context.view_layer.objects.active = model
        return {'FINISHED'}


classes = (MATGEN_OT_decal_add, MATGEN_OT_decal_move, MATGEN_OT_decal_delete)
register, unregister = bpy.utils.register_classes_factory(classes)
