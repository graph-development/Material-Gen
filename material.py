"""Turns presets into materials and reads them back.

A material is a chain of group nodes:
    base generator -> mix 1 (+ layer 1) -> mix 2 (+ layer 2) ... -> weathering (-> effects) -> Principled BSDF
The effects node (film, caustics) is only there when it is used, so other materials do not pay for it.
Layer nodes are found by custom properties (role and order), never by name, so users can
rename and move them freely.
"""

import math
import time

import bpy

from . import generators as gen
from .generators import DIRECTION_ATTRIBUTE, EDGE_ATTRIBUTE, NORMAL_ATTRIBUTE
from .nodekit import set_group

GEN_NODE, WEATHER_NODE = "MG Generator", "MG Weathering"
ROLE, ORDER = "mg_role", "mg_order"                 # on layer, mix and mask nodes
FROM_PRESET, FROM_INDEX = "mg_preset", "mg_index"   # where a generator's values came from
DELETED = "materials_gen_deleted"          # hidden, and gone in a moment: see remove()
_wait = []
last_build = 0.0
SOLO = "mg_solo"                                    # on the generator node of a layer that is shown alone
DECAL = "materials_gen_decal"              # marks the objects of decals.py: no material goes on them
HELPER = "materials_gen_helper"            # marks materials that belong to a tool, such as the toon outline
CHAIN = [n for n, _ in gen.SURFACE] + ["Height", "Relief"]
PRINCIPLED = {"Transmission": "Transmission Weight", "Coat": "Coat Weight",
              "Glow Color": "Emission Color", "Glow": "Emission Strength", "Film": "Thin Film Thickness",
              "Film IOR": "Thin Film IOR"}
VOLUME = {"Density": "Density", "Volume Color": "Color", "Anisotropy": "Anisotropy", "Light": "Emission Strength"}


def listen(handlers, function):
    """Add a handler once. Some add-ons empty Blender's whole list, so this is called again where it matters."""
    if function not in handlers:
        handlers.append(function)


def unlisten(handlers, function):
    if function in handlers:
        handlers.remove(function)


def remove(mat):
    """Delete a material. Blender 4.2 crashes when a material goes while its small picture is still being drawn or
    waits to be drawn (it waits up to two seconds), so with a window it is hidden now and deleted a moment later."""
    if bpy.app.background:
        bpy.data.materials.remove(mat)
        return
    for ob in bpy.data.objects if mat.users else ():
        for s in ob.material_slots:
            if s.material == mat and ob.is_editable and (s.link == 'OBJECT' or ob.data.is_editable):
                s.material = None
    mat.use_fake_user = False
    mat[DELETED] = True
    _wait.append(time.time() + 3)
    if not bpy.app.timers.is_registered(sweep):
        bpy.app.timers.register(sweep, first_interval=1, persistent=True)      # also when a file is opened


def sweep():
    """Delete what remove() has hidden, as soon as that is safe."""
    if _wait and (time.time() < _wait[-1] or bpy.app.is_job_running('RENDER_PREVIEW')):
        return .1
    _wait.clear()
    for mat in [m for m in bpy.data.materials if m.library is None and m.get(DELETED)]:
        bpy.data.materials.remove(mat)
    return None


def waiting():
    """True while a deleted material waits: no new picture may start once it is time."""
    return bool(_wait) and time.time() >= _wait[-1]


def slot_of(ob, materials, index):
    """The slot of the object that a face with this material number shows, or None when the face gets its material
    from elsewhere. Modifiers can number the materials of the finished mesh (materials) in another way."""
    slots, there = [s.material for s in ob.material_slots], None
    if len(materials):
        there = materials[min(index, len(materials) - 1)]
        there = there and there.original
    if there is None:
        return min(index, max(0, len(slots) - 1))
    own = ob.data.materials
    if index < len(slots) and there in (slots[index], own[index] if index < len(own) else None):
        return index
    return slots.index(there) if there in slots else None


def nodes_of(mat):
    """(generator node, weathering node) of one of our materials, else (None, None)."""
    tree = mat.node_tree if mat else None
    if tree is None:
        return None, None
    g, w = tree.nodes.get(GEN_NODE), tree.nodes.get(WEATHER_NODE)
    if not all(n and n.type == 'GROUP' and n.node_tree for n in (g, w)):
        return None, None
    return g, w


def generator_of(mat):
    g, _ = nodes_of(mat)
    return g.node_tree.get(gen.TAG) if g else None


def hex_to_linear(text):
    t = text.lstrip('#')
    if len(t) != 6:
        raise ValueError(f"not a hex colour: {text!r}")
    c = [int(t[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    return [x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in c] + [1.0]


def set_values(node, values):
    """Type preset values into a group node. Unknown or unusable entries are ignored."""
    for name, value in values.items():
        s = node.inputs.get(name)
        if s is None or s.is_linked:
            continue
        if s.type == 'RGBA':
            s.default_value = hex_to_linear(value) if isinstance(value, str) else (list(value) + [1.0])[:4]
        elif s.type == 'VALUE':
            s.default_value = float(value)


def get_values(node):
    out = {}
    for s in node.inputs:
        if s.is_linked:
            continue
        if s.type == 'RGBA':
            out[s.name] = [round(x, 5) for x in s.default_value]
        elif s.type == 'VALUE' and math.isfinite(s.default_value):
            out[s.name] = round(s.default_value, 5)
    return out


def weathering_of(preset):
    """Weathering values; without an Edge Color of its own, a preset wears to a paler version of itself."""
    values = dict(preset.get("weathering", {}))
    a = preset.get("inputs", {}).get("Color A")
    if "Edge Color" not in values and a is not None:
        rgb = hex_to_linear(a) if isinstance(a, str) else a
        values["Edge Color"] = [c * 0.7 + 0.3 * (0.25 + 0.75 * c) for c in rgb[:3]] + [1.0]
    return values


# ------------------------------------------------------------------ layers

def _with_role(mat, role):
    return {n[ORDER]: n for n in mat.node_tree.nodes if n.get(ROLE) == role}


def layers_of(mat):
    """[(generator node, mix node)] from bottom to top, without the base."""
    tops, mixes = _with_role(mat, "layer"), _with_role(mat, "mix")
    return [(tops[k], mixes[k]) for k in sorted(tops) if k in mixes
            and tops[k].type == mixes[k].type == 'GROUP' and tops[k].node_tree and mixes[k].node_tree]


def generators_in(mat):
    """Every generator node, base first."""
    return [nodes_of(mat)[0]] + [g for g, _ in layers_of(mat)]


def effects_of(mat):
    """The effects node, or None."""
    n = _with_role(mat, "effects").get(0)
    return n if n and n.type == 'GROUP' and n.node_tree else None


def _shader_sockets(out_node):
    """{surface name: [sockets it feeds]} for the last node before the shader."""
    return {s.name: [l.to_socket for l in s.links] for s in out_node.outputs}


def add_effects(mat, values=None):
    """Put the effects node between weathering and the shader, or return the one that is there."""
    fx = effects_of(mat)
    if fx is None:
        tree, w = mat.node_tree, nodes_of(mat)[1]
        after = _shader_sockets(w)
        fx = _group(tree, 'EFFECTS', "MG Effects", (-150, 0))
        fx[ROLE], fx[ORDER] = "effects", 0
        w.location.x -= 120
        for name, _ in gen.SURFACE:
            tree.links.new(w.outputs[name], fx.inputs[name])
            for s in after[name]:
                tree.links.new(fx.outputs[name], s)
        for s in after["Base Color"]:
            if s.node.type == 'BSDF_PRINCIPLED':
                tree.links.new(fx.outputs["Film IOR"], s.node.inputs[PRINCIPLED["Film IOR"]])
        tree.links.new(nodes_of(mat)[0].outputs["Seed"], fx.inputs["Seed"])
    set_values(fx, values or {})
    return fx


def remove_effects(mat):
    fx, w = effects_of(mat), nodes_of(mat)[1]
    if fx is None:
        return
    tree = mat.node_tree
    after = _shader_sockets(fx)
    before = {s.name: s.links[0].from_socket for s in fx.inputs if s.is_linked}
    for name, _ in gen.SURFACE:
        for s in after[name]:
            if name in before:
                tree.links.new(before[name], s)
    ior = [s for s in after["Film IOR"]]
    tree.nodes.remove(fx)
    for s in ior:
        s.default_value = 1.33
    w.location.x += 120


def is_volume(mat):
    return generator_of(mat) in gen.VOLUMES


def signature(mat):
    return [g.node_tree.get(gen.TAG) for g in generators_in(mat)]


def mask_node(mat, mix):
    """The image node that holds this layer's painted mask, if any."""
    return _with_role(mat, "mask").get(mix[ORDER])


def solo_of(mat):
    """The generator node that is shown alone, or None."""
    return next((g for g in generators_in(mat) if g.get(SOLO)), None)


def solo(mat, node):
    """Show only this layer, or with None all of them again."""
    if node is None and solo_of(mat) is None:
        return
    for g in generators_in(mat):
        if g == node:
            g[SOLO] = True
        elif SOLO in g:
            del g[SOLO]
    rewire(mat)


def top_of(mat):
    """The node whose outputs describe the finished stack, before weathering."""
    layers = layers_of(mat)
    return layers[-1][1] if layers else nodes_of(mat)[0]


def _group(tree, key, label, loc):
    n = tree.nodes.new('ShaderNodeGroup')
    set_group(n, gen.get_group(key))
    n.label, n.location, n.width = label, loc, 220
    return n


def see_through(mat):
    """False for glass or water that is set to be solid. EEVEE hides every see-through material behind another
    see-through one, so a solid backdrop must not count as one."""
    for node in generators_in(mat):
        key = node.node_tree.get(gen.TAG)
        solid = {'MOTION': "Milky", 'WATER': "Depth"}.get(key)
        if key in gen.CLEAR and not (solid and node.inputs[solid].default_value >= 1.0):
            return True
    return False


def _sync_transmission(mat):
    """Toon reads the scene's lamps. In EEVEE 4.2 that reading is wrong as soon as anything is plugged into
    Transmission, so the link is left out where nothing in the stack is clear."""
    kinds = set(signature(mat))
    solid = 'TOON' in kinds and not gen.CLEAR.intersection(kinds)
    last = effects_of(mat) or nodes_of(mat)[1]
    for bsdf in [n for n in mat.node_tree.nodes if n.type == 'BSDF_PRINCIPLED']:
        s = bsdf.inputs["Transmission Weight"]
        if solid and s.is_linked and s.links[0].from_node == last:
            mat.node_tree.links.remove(s.links[0])
            s.default_value = 0.0
            bsdf["materials_gen_solid"] = True
        elif not solid and bsdf.get("materials_gen_solid"):
            if not s.is_linked:
                mat.node_tree.links.new(last.outputs["Transmission"], s)
            del bsdf["materials_gen_solid"]


def rewire(mat):
    """Connect the whole chain. Links a user made from other nodes into it are left alone."""
    tree = mat.node_tree
    g, w = nodes_of(mat)
    layers = layers_of(mat)
    ours = {g} | {n for pair in layers for n in pair}

    def join(a, b):
        if not b.is_linked or b.links[0].from_node in ours:
            tree.links.new(a, b)
    below = g
    for n, (top, mix) in enumerate(layers):
        for name in CHAIN:
            join(below.outputs[name], mix.inputs[name])
            join(top.outputs[name], mix.inputs["Layer " + name])
        join(top.outputs["Seed"], mix.inputs["Seed"])
        # one Displacement slider, on the base, drives the whole stack
        join(g.outputs["Amount"], top.inputs["Displacement"])
        join(g.outputs["Amount"], mix.inputs["Amount"])
        top.location, mix.location = (-620 - 300 * (len(layers) - n), -560), (-620 - 300 * (len(layers) - n - 1), 0)
        mask = mask_node(mat, mix)
        if mask:
            tree.links.new(mask.outputs[0], mix.inputs["Paint Mask"])
            mask.location = (top.location.x, -1200)
        below = mix
    below = solo_of(mat) or below
    g.location = (-620 - 300 * len(layers), 0)
    for name, _ in gen.SURFACE:
        join(below.outputs[name], w.inputs[name])
    join(g.outputs["Seed"], w.inputs["Seed"])

    targets = [l.to_socket for n in ours for l in n.outputs["Displacement"].links] if g.outputs.get("Displacement") else []
    out = tree.get_output_node('ALL')
    if not targets and out and not out.inputs['Displacement'].is_linked and not is_volume(mat):
        d = tree.nodes.new('ShaderNodeDisplacement')
        d.location = (-20, -520)
        d.inputs['Midlevel'].default_value = 0.0
        d.inputs['Scale'].default_value = 1.0
        tree.links.new(d.outputs[0], out.inputs['Displacement'])
        targets = [d.inputs['Height']]
    for t in targets:
        tree.links.new(below.outputs["Displacement"], t)
        d = t.node
        if d.bl_idname == 'ShaderNodeDisplacement' and not d.inputs['Normal'].is_linked:
            way = _group(tree, 'DIRECTION', "MG Push Direction", (d.location.x - 200, d.location.y - 160))
            tree.links.new(way.outputs[0], d.inputs['Normal'])
    _sync_transmission(mat)
    mat.use_raytrace_refraction = see_through(mat)      # EEVEE; also off again when the glass is gone


def add_layer(mat, entry, preset_id="", index=0):
    """Put a material on top of the stack. entry: {name, generator, inputs, mix}."""
    tree = mat.node_tree
    solo(mat, None)
    order = max([m[ORDER] for _, m in layers_of(mat)], default=0) + 1
    top = _group(tree, entry["generator"], entry["name"], (0, 0))
    mix = _group(tree, 'MIX', "Mix: " + entry["name"], (0, 0))
    top[ROLE], mix[ROLE] = "layer", "mix"
    top[ORDER] = mix[ORDER] = order
    top[FROM_PRESET], top[FROM_INDEX] = preset_id, index
    set_values(top, entry.get("inputs", {}))
    set_values(mix, entry.get("mix", {}))
    rewire(mat)
    return top, mix


def remove_layer(mat, index):
    solo(mat, None)
    top, mix = layers_of(mat)[index]
    mask = mask_node(mat, mix)
    below = layers_of(mat)[index - 1][1] if index else nodes_of(mat)[0]
    # keep displacement plugged in while the old end of the chain disappears
    for l in list(mix.outputs["Displacement"].links):
        mat.node_tree.links.new(below.outputs["Displacement"], l.to_socket)
    image = None
    if mask:
        image = mask.image
        for l in list(mask.inputs[0].links):
            mat.node_tree.nodes.remove(l.from_node)
        mat.node_tree.nodes.remove(mask)
    mat.node_tree.nodes.remove(top)
    mat.node_tree.nodes.remove(mix)
    rewire(mat)
    if image and image.users == 0:
        bpy.data.images.remove(image)


def move_layer(mat, index, other):
    layers = layers_of(mat)
    a, b = layers[index], layers[other]
    ma, mb = mask_node(mat, a[1]), mask_node(mat, b[1])
    oa, ob = a[1][ORDER], b[1][ORDER]
    for n in (*a, ma):
        if n:
            n[ORDER] = ob
    for n in (*b, mb):
        if n:
            n[ORDER] = oa
    rewire(mat)


def replace_generator(mat, index, preset):
    """Swap the material of one layer (0 is the base) and keep its mask and place in the stack."""
    node = generators_in(mat)[index]
    amount = node.inputs["Displacement"].default_value
    uv = node.inputs["Use UV"].default_value
    for s in node.inputs:
        for l in list(s.links):
            mat.node_tree.links.remove(l)
    _swap(node, preset["generator"], {**preset["inputs"], "Displacement": amount, "Use UV": uv})
    node.label = preset["name"]
    node[FROM_PRESET], node[FROM_INDEX] = preset["id"], 0
    if index:
        layers_of(mat)[index - 1][1].label = "Mix: " + preset["name"]
    rewire(mat)


# ------------------------------------------------------------------ versions

def _swap(node, key, values):
    """Give a group node another tree; links follow by socket name."""
    tree = node.id_data
    ins = [(l.from_socket, l.to_socket.name) for s in node.inputs for l in s.links]
    outs = [(s.name, l.to_socket) for s in node.outputs for l in s.links]
    node.node_tree = gen.get_group(key)
    for s in list(node.inputs) + list(node.outputs):
        for l in list(s.links):
            tree.links.remove(l)
    set_values(node, {**defaults(node), **values})
    for a, name in ins:
        if name in node.inputs:
            tree.links.new(a, node.inputs[name])
    for name, b in outs:
        if name in node.outputs:
            tree.links.new(node.outputs[name], b)


def _groups_in(mat):
    fx = effects_of(mat)
    return [*nodes_of(mat), *(n for pair in layers_of(mat) for n in pair), *([fx] if fx else [])]


def is_current(mat):
    """Works with this version as it is."""
    return all(gen.WORKS_SINCE <= n.node_tree.get(gen.TAG_VERSION, 0) <= gen.VERSION for n in _groups_in(mat))


def is_latest(mat):
    """Has the newest node groups, with clean displaced edges."""
    return all(n.node_tree.get(gen.TAG_VERSION) == gen.VERSION for n in _groups_in(mat))


def update(mat):
    """Move a material made by an older version to the current node groups, keeping values and links."""
    for node in _groups_in(mat):
        _swap(node, node.node_tree[gen.TAG], get_values(node))
    rewire(mat)
    # glow and film did not exist before version 6
    w = effects_of(mat) or nodes_of(mat)[1]
    for bsdf in {l.to_node for l in w.outputs["Base Color"].links if l.to_node.type == 'BSDF_PRINCIPLED'}:
        for name in ("Glow Color", "Glow", "Film"):
            if not bsdf.inputs[PRINCIPLED[name]].is_linked:
                mat.node_tree.links.new(w.outputs[name], bsdf.inputs[PRINCIPLED[name]])
    sync_displacement(mat)


def sync_displacement(mat):
    """Only materials that use displacement pay for it."""
    s = nodes_of(mat)[0].inputs.get("Displacement")
    if s is not None:
        mat.displacement_method = 'DISPLACEMENT' if s.is_linked or s.default_value > 0 else 'BUMP'
    for ob in bpy.data.objects:
        if ob.type == 'MESH' and any(slot.material == mat for slot in ob.material_slots):
            sync_normals(ob)


NORMALS = "materials_gen_normals"       # these mark the node trees of the modifiers below
EDGES = "materials_gen_edges"


def _normals_tree():
    for t in bpy.data.node_groups:
        if t.get(NORMALS) and t.library is None:
            return t
    t = bpy.data.node_groups.new("MG Keep Pattern", 'GeometryNodeTree')
    t[NORMALS] = True
    t.is_modifier = True
    for way in ('INPUT', 'OUTPUT'):
        t.interface.new_socket("Geometry", in_out=way, socket_type='NodeSocketGeometry')
    a, b = t.nodes.new('NodeGroupInput'), t.nodes.new('NodeGroupOutput')
    store, normal = t.nodes.new('GeometryNodeStoreNamedAttribute'), t.nodes.new('GeometryNodeInputNormal')
    store.data_type, store.domain = 'FLOAT_VECTOR', 'CORNER'
    store.inputs['Name'].default_value = NORMAL_ATTRIBUTE
    if hasattr(normal, "legacy_corner_normals"):
        normal.legacy_corner_normals = False
    t.links.new(a.outputs[0], store.inputs['Geometry'])
    t.links.new(normal.outputs[0], next(s for s in store.inputs if s.name == 'Value' and s.enabled))
    t.links.new(store.outputs[0], b.inputs[0])
    for n, x in ((a, -400), (normal, -400), (store, -150), (b, 100)):
        n.location = (x, -150 if n == normal else 0)
    return t


def _edges_tree():
    """Two things on every point, for displacement near sharp edges:
    how far the relief may go there (1 / distance, 0: no limit), and which way, turning smoothly around the edge."""
    for t in bpy.data.node_groups:
        if t.get(EDGES) and t.library is None:
            return t
    t = bpy.data.node_groups.new("MG Clean Edges", 'GeometryNodeTree')
    t[EDGES] = True
    t.is_modifier = True
    for way in ('INPUT', 'OUTPUT'):
        t.interface.new_socket("Geometry", in_out=way, socket_type='NodeSocketGeometry')
    where = [-2400, 0]

    def node(kind, *values, **attrs):
        n = t.nodes.new(kind)
        where[0] += 170
        n.location = (where[0], where[1])
        for k, v in attrs.items():
            setattr(n, k, v)
        for name, v in values:
            s = next(s for s in n.inputs if s.name == name and s.enabled)
            if isinstance(v, bpy.types.NodeSocket):
                t.links.new(v, s)
            else:
                s.default_value = v
        return n

    def out(n, name):
        return next(s for s in n.outputs if s.name == name and s.enabled)

    def math(operation, x, y=None, kind='ShaderNodeMath'):
        n = node(kind, operation=operation)
        for s, v in zip(n.inputs, (x, y)):
            if isinstance(v, bpy.types.NodeSocket):
                t.links.new(v, s)
            elif v is not None:
                s.default_value = v
        return next(s for s in n.outputs if s.enabled)

    def vector(operation, x, y=None):
        return math(operation, x, y, 'ShaderNodeVectorMath')

    def turn(low, high, x, near, far):
        """near where x is low, far where it is high, smooth in between."""
        part = node('ShaderNodeMapRange', ("Value", x), ("From Min", low), ("From Max", high), interpolation_type='SMOOTHSTEP')
        n = node('ShaderNodeMix', data_type='VECTOR')
        t.links.new(out(part, "Result"), n.inputs[0])
        a, b = (s for s in n.inputs if s.enabled and s.name in "AB")
        t.links.new(near, a)
        t.links.new(far, b)
        return next(s for s in n.outputs if s.enabled)

    start = node('NodeGroupInput').outputs[0]
    normal = node('GeometryNodeInputNormal')
    if hasattr(normal, "legacy_corner_normals"):
        normal.legacy_corner_normals = False
    mean = node('GeometryNodeStoreNamedAttribute', ("Geometry", start), ("Name", DIRECTION_ATTRIBUTE), ("Value", normal.outputs[0]),
                data_type='FLOAT_VECTOR', domain='POINT').outputs[0]        # on an edge: the middle of its faces
    kept = out(node('GeometryNodeInputNamedAttribute', ("Name", DIRECTION_ATTRIBUTE), data_type='FLOAT_VECTOR'), "Attribute")
    where[:] = [-2000, -400]
    sharp = math('GREATER_THAN', node('GeometryNodeInputMeshEdgeAngle').outputs['Unsigned Angle'], .52)      # 30 degrees
    edges = out(node('GeometryNodeSeparateGeometry', ("Geometry", mean), ("Selection", sharp), domain='EDGE'), "Selection")
    count = node('GeometryNodeInputMeshVertexNeighbors').outputs['Vertex Count']
    corners = out(node('GeometryNodeSeparateGeometry', ("Geometry", edges), ("Selection", math('GREATER_THAN', count, 2.5)), domain='POINT'), "Selection")

    def nearest(geometry, target):
        n = node('GeometryNodeProximity', target_element=target)
        t.links.new(geometry, next(s for s in n.inputs if s.type == 'GEOMETRY'))
        index = node('GeometryNodeSampleNearest', ("Geometry", geometry), domain='POINT').outputs[0]
        way = node('GeometryNodeSampleIndex', ("Geometry", geometry), ("Value", kept), ("Index", index), data_type='FLOAT_VECTOR', domain='POINT')
        some = math('GREATER_THAN', node('GeometryNodeAttributeDomainSize', ("Geometry", geometry), component='MESH').outputs['Point Count'], 0)
        # nothing there: very far away
        away = math('ADD', out(n, "Distance"), math('MULTIPLY', math('SUBTRACT', 1.0, some), 1e6))
        return away, out(way, "Value")
    where[:] = [-1500, -800]
    to_edge, edge_way = nearest(edges, 'EDGES')
    where[:] = [-1500, -1200]
    to_corner, corner_way = nearest(corners, 'POINTS')
    # these numbers belong together: with them no point overtakes its neighbour, however deep the relief
    where[:] = [-300, -400]
    box = node('GeometryNodeBoundBox', ("Geometry", start))
    room = math('MULTIPLY', math('DISTANCE', out(box, "Min"), out(box, "Max"), 'ShaderNodeVectorMath'), .0075)    # an edge itself may move this much
    wide = math('MULTIPLY', room, 4.0)
    way = turn(0.0, math('MULTIPLY', wide, 2.0), to_corner, corner_way, turn(0.0, wide, to_edge, edge_way, kept))
    way = vector('NORMALIZE', way)
    # a mesh with most points on its edges is not divided yet: storing something there would flatten it later
    where[:] = [-300, -900]
    few = node('GeometryNodeAttributeStatistic', ("Geometry", start), ("Attribute", math('LESS_THAN', to_edge, 1e-5)), data_type='FLOAT', domain='POINT')
    use = math('LESS_THAN', out(few, "Mean"), .3)
    limit = math('MULTIPLY', math('DIVIDE', 1.0, math('ADD', math('MULTIPLY', to_edge, .5), room)), use)
    where[:] = [1300, 0]
    n = node('GeometryNodeStoreNamedAttribute', ("Geometry", mean), ("Name", EDGE_ATTRIBUTE), ("Value", limit), data_type='FLOAT', domain='POINT')
    n = node('GeometryNodeStoreNamedAttribute', ("Geometry", n.outputs[0]), ("Name", DIRECTION_ATTRIBUTE),
             ("Value", math('SCALE', way, None, 'ShaderNodeVectorMath')), data_type='FLOAT_VECTOR', domain='POINT')
    scale = next(l.from_node for l in t.links if l.to_node == n and l.to_socket.name == "Value")
    t.links.new(use, scale.inputs['Scale'])
    t.links.new(n.outputs[0], node('NodeGroupOutput').inputs[0])
    return t


def _normals_modifiers(ob, mark=NORMALS):
    return [m for m in ob.modifiers if m.type == 'NODES' and m.node_group and m.node_group.get(mark)]


def _displaced(ob):
    return ob.type == 'MESH' and any(s.material and generator_of(s.material) and s.material.displacement_method != 'BUMP'
                                     for s in ob.material_slots)


def _adaptive(ob):
    """Cycles divides the mesh itself, and only when that is the last modifier."""
    last = next((m for m in reversed(ob.modifiers) if not _is_ours(m)), None)
    return bool(last and last.type == 'SUBSURF' and (getattr(last, "use_adaptive_subdivision", False)
                or getattr(getattr(ob, "cycles", None), "use_adaptive_subdivision", False)))


def _is_ours(m):
    return m.type == 'NODES' and m.node_group and (m.node_group.get(NORMALS) or m.node_group.get(EDGES))


def _sync_edges(ob):
    old = _normals_modifiers(ob, EDGES)
    if not _displaced(ob) or _adaptive(ob):
        for m in old:
            ob.modifiers.remove(m)
        return
    if not old:
        m = ob.modifiers.new("MG Clean Edges", 'NODES')
        m.node_group = _edges_tree()
        m.show_expanded = False
        old = [m]
    # after everything that makes points
    ob.modifiers.move(list(ob.modifiers).index(old[0]), len(ob.modifiers) - 1)


def _needs_normals(ob):
    return ob.type == 'MESH' and any(
        s.material and generator_of(s.material) and s.material.displacement_method != 'BUMP'
        and gen.PATTERNED.intersection(signature(s.material)) for s in ob.material_slots)


def lacks_normals(ob):
    return (_needs_normals(ob) and not _normals_modifiers(ob)
            or _displaced(ob) and not _adaptive(ob) and (not _normals_modifiers(ob, EDGES) or any(
                s.material and generator_of(s.material) and s.material.displacement_method != 'BUMP' and not is_latest(s.material)
                for s in ob.material_slots)))


def sync_normals(ob):
    """Give displaced meshes the modifiers they need: one keeps sharp edges whole; for tiles and fabrics,
    one remembers where each face pointed."""
    if not ob.is_editable:
        return
    _sync_edges(ob)
    old = _normals_modifiers(ob)
    if not _needs_normals(ob):
        for m in old:
            ob.modifiers.remove(m)
    elif not old:
        last = next((m for m in reversed(ob.modifiers) if not _is_ours(m)), None)
        m = ob.modifiers.new("MG Keep Pattern", 'NODES')
        m.node_group = _normals_tree()
        m.show_expanded = False
        if last and last.type == 'SUBSURF':
            # adaptive subdivision only works as the last modifier
            ob.modifiers.move(len(ob.modifiers) - 1, list(ob.modifiers).index(last))
        for m in _normals_modifiers(ob, EDGES):
            ob.modifiers.move(list(ob.modifiers).index(m), len(ob.modifiers) - 1)


# ------------------------------------------------------------------ presets

def build(preset):
    """A new material for a preset dict."""
    global last_build
    last_build = time.time()
    mat = bpy.data.materials.new(preset["name"])
    if mat.node_tree is None:
        mat.use_nodes = True
    tree = mat.node_tree
    tree.nodes.clear()
    g = _group(tree, preset["generator"], preset["name"], (-620, 0))
    w = _group(tree, 'WEATHER', "MG Weathering", (-330, 0))
    g.name, w.name = GEN_NODE, WEATHER_NODE
    g[FROM_PRESET], g[FROM_INDEX] = preset["id"], 0
    out = tree.nodes.new('ShaderNodeOutputMaterial')
    out.location = (300, 0)
    if preset["generator"] in gen.VOLUMES:
        fog = tree.nodes.new('ShaderNodeVolumePrincipled')
        fog.location = (-20, 300)
        fog.inputs['Density Attribute'].default_value = ""      # the group decides the density
        for name, target in VOLUME.items():
            tree.links.new(g.outputs[name], fog.inputs[target])
        tree.links.new(g.outputs["Volume Color"], fog.inputs['Emission Color'])
        tree.links.new(fog.outputs[0], out.inputs['Volume'])
    else:
        bsdf = tree.nodes.new('ShaderNodeBsdfPrincipled')
        bsdf.location = (-20, 0)
        for name, _ in gen.SURFACE:
            tree.links.new(w.outputs[name], bsdf.inputs[PRINCIPLED.get(name, name)])
        tree.links.new(bsdf.outputs[0], out.inputs['Surface'])
    set_values(g, preset.get("inputs", {}))
    set_values(w, weathering_of(preset))
    rewire(mat)
    for n, entry in enumerate(preset.get("layers", ())):
        add_layer(mat, entry, preset["id"], n + 1)
    if preset.get("effects") and not is_volume(mat):
        add_effects(mat, preset["effects"])
    sync_displacement(mat)
    mat.diffuse_color = g.inputs["Color A"].default_value       # Solid view
    mat.metallic = .35 if preset["generator"] == 'METAL' else 0.0        # Solid view: full metal looks black there
    mat.roughness = 1.0 if preset["generator"] == 'TOON' else g.inputs["Roughness"].default_value
    mat["materials_gen_preset"] = preset["id"]
    return mat


def to_preset(mat, name, preset_id):
    g, w = nodes_of(mat)
    out = {"id": preset_id, "name": name, "generator": g.node_tree[gen.TAG],
           "inputs": get_values(g), "weathering": get_values(w)}
    layers = [{"name": top.label or top.node_tree.name, "generator": top.node_tree[gen.TAG],
               "inputs": get_values(top), "mix": get_values(mix)} for top, mix in layers_of(mat)]
    if layers:
        out["layers"] = layers
    fx = effects_of(mat)
    if fx:
        out["effects"] = {k: v for k, v in get_values(fx).items() if k in gen.EFFECT_MAIN + gen.EFFECT_LIGHT}
    return out


def defaults(node):
    """The group's own default for every value socket."""
    return {s.name: (list(s.default_value) if s.socket_type == gen.C else s.default_value)
            for s in node.node_tree.interface.items_tree
            if s.item_type == 'SOCKET' and s.in_out == 'INPUT' and s.socket_type in (gen.F, gen.C)}
