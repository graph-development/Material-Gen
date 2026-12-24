"""Procedural node groups. No images: everything is built from Blender's own textures.

Each generator is ONE shared node group whose finishes (brushed, hammered,
digital, ...) are input sockets. A preset is therefore only a set of numbers,
and moving a slider never rebuilds a node tree.

Standard sockets on every generator
    in : Scale, Roughness, Detail, Seed, Use UV, Bump, Displacement, Color A ...
    out: Base Color, Metallic, Roughness, Transmission, Coat, IOR, Glow Color, Glow, Film, Normal, Seed, Height, Displacement, Relief, Amount
Height is the relief in object units, centred on zero; Relief is the same from 0 (low) to 1
(high) whatever the Scale; Amount passes the Displacement slider on to layers.
Weathering takes the surface outputs and returns the same set.
"""

import time

import bpy

from .nodekit import Kit

VERSION = 7          # raise when a group's nodes change; old files keep their old groups
WORKS_SINCE = 6       # materials from here on have every socket and stay usable as they are
TAG, TAG_VERSION = "materials_gen_group", "materials_gen_version"

F, C, V = 'NodeSocketFloat', 'NodeSocketColor', 'NodeSocketVector'

SURFACE = [("Base Color", C), ("Metallic", F), ("Roughness", F), ("Transmission", F),
           ("Coat", F), ("IOR", F), ("Glow Color", C), ("Glow", F), ("Film", F), ("Normal", V)]

# The sliders shown first in the panel, in order
MAIN = ("Scale", "Roughness", "Detail", "Seed")


def _common(rough=0.5, bump=0.5):
    return [
        ("Scale", F, 1.0, 0.01, 50.0, "Pattern size: higher is finer"),
        ("Roughness", F, rough, 0.0, 1.0, "Base surface roughness"),
        ("Detail", F, 0.5, 0.0, 1.0, "Amount of fine detail and variation"),
        ("Seed", F, 0.0, 0.0, 10000.0, "Changes the pattern"),
        ("Use UV", F, 0.0, 0.0, 1.0, "0: object coordinates, 1: UV map"),
        ("Bump", F, bump, 0.0, 1.0, "Strength of the surface relief"),
        ("Displacement", F, 0.0, 0.0, 5.0, "How far the relief really moves the surface. Needs a dense mesh"),
    ]


def _sockets(tree, specs, in_out='INPUT'):
    for spec in specs:
        name, kind = spec[0], spec[1]
        s = tree.interface.new_socket(name=name, in_out=in_out, socket_type=kind)
        if len(spec) < 3:
            continue
        s.default_value = spec[2]
        if kind == F:
            s.min_value, s.max_value = spec[3], spec[4]
            s.description = spec[5] if len(spec) > 5 else ""
            if (spec[3], spec[4]) == (0.0, 1.0):
                s.subtype = 'FACTOR'
        elif len(spec) > 3:
            s.description = spec[3]


def get_group(key):
    """The shared node group for key, built once per file."""
    for t in bpy.data.node_groups:
        if t.library is None and t.get(TAG) == key and t.get(TAG_VERSION) == VERSION:
            return t
    title, build = GROUPS[key]
    for left in reversed(range(40)):
        tree = bpy.data.node_groups.new("MG " + title, 'ShaderNodeTree')
        try:
            kit = Kit(tree)
            build(kit)
            if not all(l.is_valid for l in tree.links):
                raise KeyError("links")
        except (KeyError, IndexError, StopIteration, AttributeError):
            # see nodekit.set_group: never leave a half-built group behind, build it again
            bpy.data.node_groups.remove(tree)
            if not left:
                raise
            time.sleep(.05)
            continue
        kit.arrange()
        tree[TAG], tree[TAG_VERSION] = key, VERSION
        return tree


def _io(kit, inputs, outputs):
    _sockets(kit.tree, inputs)
    _sockets(kit.tree, outputs, 'OUTPUT')
    i = kit.tree.nodes.new('NodeGroupInput')
    o = kit.tree.nodes.new('NodeGroupOutput')
    return i.outputs, o.inputs


def _begin(kit, inputs, extra=()):
    i, o = _io(kit, inputs, SURFACE + [("Seed", F), ("Height", F), ("Displacement", F), ("Relief", F), ("Amount", F), *extra])
    co = kit.group(get_group('COORDS'), Scale=i["Scale"], Seed=i["Seed"], Use_UV=i["Use UV"])
    return i, o, co.outputs["Vector"], co.outputs["Seeded"]


# Stored on the mesh by a modifier (material.py): how far relief may go here near a sharp edge (1 / distance,
# 0: no limit), and the way it goes
EDGE_ATTRIBUTE = "materials_gen_edge"
DIRECTION_ATTRIBUTE = "materials_gen_direction"


def _keep_edges(kit, push):
    """Near a sharp edge two faces sink towards each other. Deeper than the way to the edge they would cross
    and stick out as flaps, so the relief gets shallower there. Everywhere else it stays as it is."""
    near = kit.node("Attribute", "Nearest sharp edge", attribute_name=EDGE_ATTRIBUTE).outputs['Fac']
    part = kit.mul(kit.math('ABSOLUTE', push), near, label="Part of the room it takes")
    return kit.math('DIVIDE', push, kit.math('POWER', kit.add(1.0, kit.math('POWER', part, 4.0)), .25), label="Keep edges whole")


def build_direction(k):
    """Where displacement pushes: away from the surface, and around sharp edges in a smooth turn."""
    _sockets(k.tree, [("Normal", V)], 'OUTPUT')
    kept = k.node("Attribute", "Stored on the mesh", attribute_name=DIRECTION_ATTRIBUTE).outputs['Vector']
    has = k.math('GREATER_THAN', k.vmath('DOT_PRODUCT', kept, kept), 0.01, label="Stored on this mesh?")
    world = k.node("VectorTransform", "To the world", vector_type='NORMAL', convert_from='OBJECT', convert_to='WORLD')
    # turning a zero vector gives not-a-number in Cycles, and that would spoil the whole surface
    k.put(world.inputs[0], k.mix_vec(has, (0.0, 0.0, 1.0), kept, "Never zero"))
    k.put(k.tree.nodes.new('NodeGroupOutput').inputs[0], k.mix_vec(has, k.node("NewGeometry").outputs['Normal'], world.outputs[0]))


def _finish(kit, i, o, color, rough, height, middle, reach, metallic=0.0, transmission=0.0, coat=0.0, ior=1.5,
            glow=0.0, glow_color=(1, 1, 1, 1), film=0.0):
    """height is in pattern units, so relief keeps its proportions when Scale changes.
    middle is its average, so displacing does not inflate the object; reach is how far it
    usually strays from that."""
    distance = kit.math('DIVIDE', 1.0, i["Scale"], label="Relief follows scale")
    relief = kit.mul(kit.sub(height, middle), distance, label="Height in object units")
    # relief that is really there should not be faked a second time at full strength
    bump = kit.mul(i["Bump"], kit.remap(i["Displacement"], 0.0, 1.0, 1.0, 0.4, False))
    values = {
        "Base Color": color, "Metallic": metallic,
        "Roughness": kit.math('MINIMUM', kit.max(rough, 0.0), 1.0),
        "Transmission": transmission, "Coat": coat, "IOR": ior,
        "Glow": glow, "Glow Color": glow_color, "Film": film,
        "Normal": kit.bump(height, bump, distance), "Seed": i["Seed"],
        "Height": relief, "Displacement": _keep_edges(kit, kit.mul(relief, i["Displacement"])),
        "Relief": kit.remap(kit.sub(height, middle), kit.mul(reach, -1.0), reach, smooth=False),
        "Amount": i["Displacement"],
    }
    for k, v in values.items():
        kit.put(o[k], v)


# ------------------------------------------------------------------ shared

def build_coords(k):
    i, o = _io(k, [("Scale", F, 1.0, 0.01, 50.0), ("Seed", F, 0.0, 0.0, 10000.0),
                   ("Use UV", F, 0.0, 0.0, 1.0)], [("Vector", V), ("Seeded", V)])
    tc = k.node("TexCoord")
    uv = k.vmath('SCALE', tc.outputs['UV'], 2.0, "Match object size")
    vec = k.mix_vec(i["Use UV"], tc.outputs['Object'], uv, "Object / UV")
    m = k.node("Mapping")
    # nudged off zero so grid patterns never land exactly on a flat face
    m.inputs['Location'].default_value = (0.0137, 0.0171, 0.0113)
    k.put(m.inputs['Vector'], vec)
    k.put(m.inputs['Scale'], k.combine(i["Scale"], i["Scale"], i["Scale"]))
    wn = k.node("TexWhiteNoise", "Seed offset", noise_dimensions='1D')
    k.put(wn.inputs['W'], i["Seed"])
    k.put(o["Vector"], m.outputs[0])
    k.put(o["Seeded"], k.vmath('ADD', m.outputs[0], k.vmath('SCALE', wn.outputs['Color'], 40.0)))


def build_weathering(k):
    i, o = _io(k, [(n, t) + ((0.0, 0.0, 10.0) if t == F else ()) for n, t in SURFACE] + [
        ("Seed", F, 0.0, 0.0, 10000.0),
        ("Edge Wear", F, 0.0, 0.0, 1.0, "Worn, exposed edges"),
        ("Dust", F, 0.0, 0.0, 1.0, "Dust on upward-facing surfaces"),
        ("Grime", F, 0.0, 0.0, 1.0, "Dirt gathered in corners and crevices"),
        ("Edge Color", C, (0.6, 0.58, 0.55, 1)), ("Dust Color", C, (0.36, 0.3, 0.22, 1)),
        ("Edge Metallic", F, 0.0, 0.0, 1.0, "1 when bare metal shows under the surface"),
        ("Edge Width", F, 0.06, 0.001, 1.0, "Reach of wear and grime, in scene units"),
        ("Curvature", F, 0.0, 0.0, 1.0, "Also wear raised detail on dense or sculpted meshes (Cycles only)"),
        ("Wear Scale", F, 4.0, 0.1, 50.0, "Size of the chips and dust patches"),
    ], SURFACE)
    vec = k.group(get_group('COORDS'), Scale=i["Wear Scale"], Seed=i["Seed"]).outputs["Seeded"]
    chips = k.noise(vec, 3.0, 6.0, 0.65, label="Chips")
    patches = k.noise(vec, 0.8, 5.0, 0.6, label="Dust patches")
    geo = k.node("NewGeometry")

    # Convex edges: rays cast inwards hit the neighbouring face. Works on any mesh, in
    # EEVEE and Cycles. Pointiness is per vertex, so on a plain cube it marks whole faces
    # as edges: it is opt-in (Curvature), for dense or sculpted meshes in Cycles.
    inner = k.node("AmbientOcclusion", "Convex edges", inside=True, only_local=True, samples=8)
    k.put(inner.inputs['Distance'], i["Edge Width"])
    edge = k.max(k.remap(k.invert(inner.outputs['AO']), 0.08, 0.45),
                 k.mul(k.remap(geo.outputs['Pointiness'], 0.52, 0.62), i["Curvature"]), label="Edges")
    wear = k.mul(edge, k.add(i["Edge Wear"], k.mul(k.sub(chips, 0.5), 1.6)))
    wear = k.mul(k.remap(wear, 0.22, 0.34), k.remap(i["Edge Wear"], 0.0, 0.05), label="Edge mask")

    outer = k.node("AmbientOcclusion", "Crevices", samples=8)
    k.put(outer.inputs['Distance'], k.mul(i["Edge Width"], 3.0))
    cavity = k.remap(k.invert(outer.outputs['AO']), 0.05, 0.6)
    grime = k.mul(k.mul(cavity, i["Grime"]), k.remap(patches, 0.25, 0.6, 0.4, 1.0), label="Grime mask")

    _, _, up = k.separate(geo.outputs['Normal'])
    up = k.remap(up, 0.15, 0.95, label="Facing up")
    reach = k.add(k.mul(i["Dust"], 1.1), k.mul(k.sub(patches, 0.5), 1.3))
    dust = k.mul(k.mul(up, k.remap(reach, 0.1, 0.9)), k.remap(i["Dust"], 0.0, 0.05), label="Dust mask")

    col = k.mix_col(wear, i["Base Color"], i["Edge Color"], label="Worn edges")
    col = k.mix_col(grime, col, k.mix_col(0.85, i["Dust Color"], (0.01, 0.008, 0.006, 1)), label="Grime")
    col = k.mix_col(dust, col, i["Dust Color"], label="Dust")
    cover = k.invert(k.max(dust, grime), label="Clean area")
    bare = k.invert(wear)
    rough = k.mix(wear, i["Roughness"], 0.38)
    rough = k.mix(k.max(dust, grime), rough, 0.95)
    k.put(o["Base Color"], col)
    k.put(o["Metallic"], k.mul(k.mix(wear, i["Metallic"], i["Edge Metallic"]), cover))
    k.put(o["Roughness"], rough)
    k.put(o["Transmission"], k.mul(k.mul(i["Transmission"], cover), bare))
    k.put(o["Coat"], k.mul(k.mul(i["Coat"], cover), bare))
    k.put(o["IOR"], i["IOR"])
    k.put(o["Glow Color"], i["Glow Color"])
    k.put(o["Glow"], k.mul(k.mul(i["Glow"], cover), bare))
    k.put(o["Film"], k.mul(i["Film"], cover))
    k.put(o["Normal"], i["Normal"])


# Object-space normal from before displacement, stored on the mesh by a modifier (material.py)
NORMAL_ATTRIBUTE = "materials_gen_normal"


def build_plane(k):
    """Flat 2D coordinates for patterns such as tiles and weaves: each face uses the axis it faces most.

    Shaders only see the normal after displacement. The steep side of a raised brick would
    count as a wall and show mortar, so the stored normal is used when the mesh has one.
    """
    i, o = _io(k, [("Vector", V), ("Use UV", F, 0.0, 0.0, 1.0)], [("X", F), ("Y", F)])
    x, y, z = k.separate(i["Vector"])
    kept = k.node("Attribute", "Before displacement", attribute_name=NORMAL_ATTRIBUTE).outputs['Vector']
    has = k.math('GREATER_THAN', k.vmath('DOT_PRODUCT', kept, kept), 0.01, label="Stored on this mesh?")
    facing = k.mix_vec(has, k.node("TexCoord").outputs['Normal'], kept, "Facing")
    nx, ny, nz = k.separate(k.vmath('ABSOLUTE', facing))
    top = k.max(k.math('GREATER_THAN', nz, k.max(nx, ny)), i["Use UV"], label="Top, or UV")
    side = k.math('GREATER_THAN', nx, ny, label="Faces X")
    k.put(o["X"], k.mix(top, k.mix(side, x, y), x))
    k.put(o["Y"], k.mix(top, z, y))


def _plane(k, i, vec):
    n = k.group(get_group('PLANE'), Vector=vec, Use_UV=i["Use UV"])
    return n.outputs["X"], n.outputs["Y"]


PATTERNED = {'TILES', 'FABRIC'}        # generators that use build_plane
MASKS = ("Noise", "Edges", "Crevices", "Facing Up", "Low Spots", "Painted")


def build_mix(k):
    """Puts one surface over another. The mask is a blend of sources (edges, noise, ...)
    compared with Coverage, so 0 always hides the layer and 1 always covers everything."""
    num = (0.0, -100.0, 100.0)
    def surface(prefix):
        return [(prefix + n, t) + (num if t == F else ()) for n, t in SURFACE + [("Height", F), ("Relief", F)]]
    i, o = _io(k, surface("") + surface("Layer ") + [
        ("Amount", F, 0.0, 0.0, 5.0), ("Seed", F, 0.0, 0.0, 10000.0),
        ("Opacity", F, 1.0, 0.0, 1.0, "Overall strength of this layer"),
        ("Coverage", F, 0.5, 0.0, 1.0, "How much of the surface the layer covers"),
        ("Softness", F, 0.05, 0.0, 1.0, "Hard or gradual border"),
        ("Breakup", F, 0.3, 0.0, 1.0, "Makes the border irregular"),
        ("Mask Scale", F, 1.0, 0.05, 50.0, "Size of the mask's noise: higher is finer"),
        ("Reach", F, 0.1, 0.001, 2.0, "How far edges and crevices extend, in scene units"),
        ("Thickness", F, 0.0, 0.0, 0.1, "Raised border, like a real coat of paint"),
        ("Invert", F, 0.0, 0.0, 1.0, "1 swaps covered and uncovered"),
        ("Noise", F, 1.0, 0.0, 1.0, "Random patches"), ("Edges", F, 0.0, 0.0, 1.0, "Outer edges"),
        ("Crevices", F, 0.0, 0.0, 1.0, "Corners and gaps"), ("Facing Up", F, 0.0, 0.0, 1.0, "Surfaces that face the sky"),
        ("Low Spots", F, 0.0, 0.0, 1.0, "Cracks, joints and dents of the material below"),
        ("Painted", F, 0.0, 0.0, 1.0, "Mask painted by hand"), ("Paint Mask", F, 0.0, 0.0, 1.0),
    ], SURFACE + [("Height", F), ("Displacement", F), ("Relief", F), ("Mask", F)])
    vec = k.group(get_group('COORDS'), Scale=i["Mask Scale"], Seed=i["Seed"]).outputs["Seeded"]
    patches = k.remap(k.noise(vec, 1.5, 6.0, 0.55, label="Patches"), 0.28, 0.72, smooth=False)
    rough_edge = k.remap(k.noise(vec, 5.0, 7.0, 0.65, label="Border noise"), 0.25, 0.75, -0.5, 0.5, False)
    inner = k.node("AmbientOcclusion", "Outer edges", inside=True, only_local=True, samples=8)
    outer = k.node("AmbientOcclusion", "Crevices", samples=8)
    for ao in (inner, outer):
        k.put(ao.inputs['Distance'], i["Reach"])
    _, _, up = k.separate(k.node("NewGeometry").outputs['Normal'])
    sources = {
        "Noise": patches,
        "Edges": k.remap(k.invert(inner.outputs['AO']), 0.04, 0.45),
        "Crevices": k.remap(k.invert(outer.outputs['AO']), 0.04, 0.55),
        "Facing Up": k.remap(up, -0.2, 1.0, smooth=False),
        "Low Spots": k.invert(i["Relief"]),
        "Painted": i["Paint Mask"],
    }
    total = weights = None
    for name in MASKS:
        part = k.mul(sources[name], i[name], label=name)
        total = part if total is None else k.add(total, part)
        weights = i[name] if weights is None else k.add(weights, i[name])
    none = k.math('LESS_THAN', weights, 0.001, label="No source: cover all")
    m = k.max(k.math('DIVIDE', total, k.max(weights, 0.001)), none)
    m = k.mix(i["Invert"], m, k.invert(m), "Invert")
    m = k.add(m, k.mul(rough_edge, i["Breakup"]))
    soft = k.add(k.mul(i["Softness"], 0.5), 0.006)
    margin = k.add(soft, k.mul(i["Breakup"], 0.5), label="Room for border and breakup")
    cut = k.mix(i["Coverage"], k.add(1.0, margin), k.mul(margin, -1.0), "Threshold")
    m = k.mul(k.remap(m, k.sub(cut, soft), k.add(cut, soft)), i["Opacity"], label="Mask")

    for name, kind in SURFACE[:-1]:
        mix = k.mix_col if kind == C else k.mix
        k.put(o[name], mix(m, i[name], i["Layer " + name], label=name))
    height = k.add(k.mix(m, i["Height"], i["Layer Height"]), k.mul(m, i["Thickness"]), label="Height")
    normal = k.vmath('NORMALIZE', k.mix_vec(m, i["Normal"], i["Layer Normal"], "Normal"))
    k.put(o["Normal"], k.bump(k.mul(m, i["Thickness"]), 1.0, 1.0, normal))
    k.put(o["Height"], height)
    k.put(o["Displacement"], _keep_edges(k, k.mul(height, i["Amount"])))
    k.put(o["Relief"], k.mix(m, i["Relief"], i["Layer Relief"]))
    k.put(o["Mask"], m)


# ------------------------------------------------------------------ metal

def build_metal(k):
    i, o, _, v = _begin(k, _common(0.2, 0.5) + [
        ("Color A", C, (1.0, 0.7, 0.3, 1), "Metal"), ("Color B", C, (0.1, 0.06, 0.03, 1), "Tarnish"),
        ("Brushed", F, 0.0, 0.0, 1.0, "Fine lines around the object's Z axis"),
        ("Hammered", F, 0.0, 0.0, 1.0, "Hand-beaten dimples"),
        ("Scratches", F, 0.15, 0.0, 1.0, "Thin random scratches"),
        ("Tarnish", F, 0.0, 0.0, 1.0, "Patina or rust, using Color B"),
    ])
    octaves = k.mul(i["Detail"], 10.0)
    smudge = k.noise(v, 2.2, octaves, 0.6, 0.4, label="Smudges")
    streak = k.noise(k.stretch(v, (1.2, 1.2, 90.0)), 1.0, 4.0, 0.7, label="Brush lines")
    warped = k.vmath('ADD', v, k.vmath('SCALE', k.noise(v, 2.0, 1.0, color=True), 0.12))
    dimple = k.node("TexVoronoi", "Hammer marks", feature='SMOOTH_F1')
    k.put(dimple.inputs['Vector'], warped)
    k.put(dimple.inputs['Scale'], 4.5)
    k.put(dimple.inputs['Smoothness'], 0.12)
    dim = k.math('POWER', dimple.outputs['Distance'], 2.0)

    # a scratch is the thin line where a stretched noise crosses its middle value
    def scratch(stretch):
        n = k.noise(k.stretch(v, stretch), 1.6, 1.0, 0.4, 0.6)
        return k.remap(k.math('ABSOLUTE', k.sub(n, 0.5)), 0.0, 0.006, 1.0, 0.0)
    scr = k.max(scratch((0.7, 4.0, 2.2)), scratch((3.6, 0.8, 1.4)))
    scr = k.mul(k.mul(scr, k.remap(smudge, 0.42, 0.6)), k.mul(i["Scratches"], k.mul(i["Detail"], 2.0)), label="Scratches")

    rustn = k.noise(v, 1.7, k.add(octaves, 3.0), 0.68, 0.2, label="Tarnish")
    tar = k.remap(rustn, k.remap(i["Tarnish"], 0.0, 1.0, 0.8, 0.2, False),
                  k.remap(i["Tarnish"], 0.0, 1.0, 0.95, 0.5, False))
    fleck = k.noise(v, 14.0, 5.0, 0.7, label="Tarnish flecks")

    base = k.mix_col(k.mul(k.remap(streak, 0.3, 0.7), k.mul(i["Brushed"], 0.35)), i["Color A"],
                     (0.35, 0.35, 0.35, 1), 'MULTIPLY', "Brush tint")
    patina = k.mix_col(k.remap(fleck, 0.35, 0.65, 0.0, 0.75), i["Color B"], (0.2, 0.14, 0.1, 1),
                       'MULTIPLY', "Patina variation")
    col = k.mix_col(tar, base, patina)
    rough = k.add(i["Roughness"], k.mul(k.sub(smudge, 0.45), k.mul(i["Detail"], 0.8)))
    rough = k.add(rough, k.mul(k.sub(streak, 0.4), k.mul(i["Brushed"], 0.5)))
    rough = k.add(k.add(rough, k.mul(scr, 0.25)), k.mul(tar, 0.5))
    h = k.mul(dim, k.mul(i["Hammered"], 0.17))
    h = k.add(h, k.mul(streak, k.mul(i["Brushed"], 0.0035)))
    h = k.add(h, k.mul(scr, -0.003))
    h = k.add(h, k.mul(k.mul(fleck, tar), 0.03))
    _finish(k, i, o, col, k.max(rough, 0.03), h, k.mul(i["Hammered"], 0.02), k.add(k.mul(i["Hammered"], 0.03), 0.004), metallic=k.invert(k.mul(tar, 0.85)))


# ------------------------------------------------------------------ wood

def build_wood(k):
    i, o, p, v = _begin(k, _common(0.5, 0.5) + [
        ("Color A", C, (0.5, 0.3, 0.14, 1), "Light growth"), ("Color B", C, (0.25, 0.12, 0.05, 1), "Dark rings"),
        ("Color C", C, (0.05, 0.025, 0.012, 1), "Knots and pores"),
        ("Ring Density", F, 1.0, 0.1, 5.0, "Number of growth rings"),
        ("Fibers", F, 0.5, 0.0, 1.0, "Long fibres and pores along X"),
        ("Knots", F, 0.3, 0.0, 1.0, "How many knots"),
        ("Varnish", F, 0.0, 0.0, 1.0, "Clear glossy coat"),
    ])
    octaves = k.mul(i["Detail"], 8.0)
    fibers = k.mul(i["Fibers"], k.mul(i["Detail"], 2.0), label="Fibre amount")
    # knots: a few random cells, stretched along the grain
    cell = k.voronoi(k.stretch(v, (0.55, 1.0, 1.0)), 1.1, label="Knot cells")
    pick, _, _ = k.separate(cell.outputs['Color'])
    chosen = k.math('GREATER_THAN', k.mul(i["Knots"], 0.9), pick, label="Chosen cells")
    dist = cell.outputs['Distance']
    swirl = k.mul(k.remap(dist, 0.0, 0.42, 1.0, 0.0), chosen, label="Grain bends round knot")
    core = k.mul(k.remap(dist, 0.05, 0.13, 1.0, 0.0), chosen, label="Knot core")

    # rings around a trunk running along X; the axis sits outside the object
    wander = k.noise(k.stretch(v, (0.35, 1.0, 1.0)), 1.1, 2.0, 0.5, color=True, label="Trunk wander")
    q = k.vmath('ADD', p, k.vmath('SCALE', wander, 0.75))
    q = k.vmath('ADD', q, (0.0, 1.1, 0.75))
    bend = k.mul(swirl, 0.42)
    q = k.vmath('ADD', q, k.combine(0.0, bend, bend))
    saw = k.wave(q, k.mul(i["Ring Density"], 1.7), 'RINGS', 'X', 'SAW', 0.6, octaves, 1.5, "Growth rings")
    ring = k.ramp(saw, [(0.0, 0.0), (0.55, 0.3), (0.88, 1.0), (1.0, 0.0)], "Early to late wood")

    fib = k.noise(k.stretch(v, (1.3, 38.0, 38.0)), 1.0, k.add(octaves, 1.0), 0.65, label="Fibres")
    pore = k.remap(k.noise(k.stretch(v, (3.0, 55.0, 55.0)), 1.0, 1.0, label="Pores"), 0.63, 0.72)
    pore = k.mul(pore, fibers)
    broad = k.noise(k.stretch(v, (0.4, 1.5, 1.5)), 1.2, 3.0, label="Board tone")

    col = k.mix_col(k.mul(ring, 0.85), i["Color A"], i["Color B"], label="Rings")
    col = k.mix_col(k.mul(k.remap(fib, 0.35, 0.7), k.mul(fibers, 0.6)), col, i["Color B"], label="Fibres")
    col = k.mix_col(k.remap(broad, 0.35, 0.7, 0.0, 0.45), col, (0.55, 0.5, 0.45, 1), 'MULTIPLY', "Tone")
    col = k.mix_col(k.mul(pore, 0.7), col, i["Color C"], label="Pores")
    col = k.mix_col(k.max(core, k.mul(k.mul(swirl, swirl), 0.55)), col, i["Color C"], label="Knots")
    rough = k.add(i["Roughness"], k.mul(k.sub(fib, 0.5), k.mul(i["Detail"], 0.4)))
    rough = k.sub(rough, k.mul(ring, 0.08))
    h = k.add(k.mul(ring, 0.006), k.mul(fib, k.mul(fibers, 0.008)))
    h = k.sub(k.sub(h, k.mul(pore, 0.006)), k.mul(core, 0.015))
    _finish(k, i, o, col, rough, h, 0.006, 0.009, coat=i["Varnish"])


# ------------------------------------------------------------------ rock

def build_rock(k):
    i, o, p, v = _begin(k, _common(0.75, 0.6) + [
        ("Color A", C, (0.35, 0.33, 0.3, 1), "Main stone"), ("Color B", C, (0.16, 0.15, 0.14, 1), "Second tone"),
        ("Color C", C, (0.03, 0.03, 0.03, 1), "Cracks, veins and dark grains"),
        ("Strata", F, 0.0, 0.0, 1.0, "Sediment layers stacked along Z"),
        ("Cracks", F, 0.3, 0.0, 1.0, "Cracks cut into the stone"),
        ("Veins", F, 0.0, 0.0, 1.0, "Marble veins, using Color C"),
        ("Grains", F, 0.0, 0.0, 1.0, "Granite crystals in all three colours"),
        ("Polish", F, 0.0, 0.0, 1.0, "Flattens the natural relief and adds a clear gloss"),
    ])
    octaves = k.add(k.mul(i["Detail"], 10.0), 2.0)
    warp = k.vmath('SUBTRACT', k.noise(v, 1.3, 4.0, 0.55, color=True, label="Warp"), (0.5, 0.5, 0.5))
    w = k.vmath('ADD', v, k.vmath('SCALE', warp, 0.7))
    body = k.noise(v, 1.8, octaves, 0.6, 0.3, label="Stone body")
    fine = k.noise(v, 11.0, octaves, 0.65, label="Surface grain")

    bent = k.vmath('ADD', v, k.vmath('SCALE', warp, 0.35))
    layer = k.noise(k.stretch(bent, (0.18, 0.18, 5.0)), 1.0, 5.0, 0.62, label="Strata")
    layer = k.remap(layer, 0.36, 0.64)

    edge = k.voronoi(w, 1.5, 'DISTANCE_TO_EDGE', label="Crack network").outputs['Distance']
    broken = k.noise(v, 1.6, 3.0, label="Crack breaks")
    crack = k.mul(k.remap(edge, 0.0, k.remap(fine, 0.3, 0.7, 0.012, 0.045), 1.0, 0.0),
                  k.remap(broken, k.remap(i["Cracks"], 0.0, 1.0, 0.72, 0.2, False),
                          k.remap(i["Cracks"], 0.0, 1.0, 0.85, 0.35, False)), label="Cracks")

    # veins: ridges where warped noise passes through its middle value
    def vein(scale, width):
        n = k.noise(w, scale, 5.0, 0.55, 0.5)
        return k.remap(k.math('ABSOLUTE', k.sub(n, 0.5)), 0.0, width, 1.0, 0.0)
    veins = k.max(vein(0.75, 0.028), k.mul(vein(1.7, 0.012), 0.55))
    veins = k.mul(k.mul(veins, k.remap(body, 0.3, 0.62, 0.15, 1.0)), i["Veins"], label="Veins")

    xtal = k.voronoi(k.vmath('ADD', v, k.vmath('SCALE', warp, 0.1)), 17.0, label="Crystals")
    r, g, _ = k.separate(xtal.outputs['Color'])
    grain_col = k.mix_col(k.math('GREATER_THAN', r, 0.5), i["Color A"], i["Color B"])
    grain_col = k.mix_col(k.math('GREATER_THAN', g, 0.78), grain_col, i["Color C"], label="Crystal colours")

    tone = k.mix(i["Strata"], k.remap(body, 0.32, 0.68), layer, "Body / strata")
    tone = k.mul(tone, k.invert(k.mul(i["Veins"], 0.75)), label="Marble stays calm")
    col = k.mix_col(tone, i["Color A"], i["Color B"], label="Stone tones")
    col = k.mix_col(k.mul(i["Grains"], 0.92), col, grain_col, label="Granite")
    col = k.mix_col(k.mul(k.remap(fine, 0.35, 0.65), k.mul(i["Detail"], k.invert(i["Polish"]))), col,
                    (0.55, 0.55, 0.55, 1), 'MULTIPLY', "Pitting")
    col = k.mix_col(veins, col, i["Color C"], label="Veins")
    col = k.mix_col(k.mul(crack, 0.9), col, i["Color C"], label="Cracks")

    rough = k.add(i["Roughness"], k.mul(k.sub(fine, 0.5), k.mul(i["Detail"], 0.35)))
    rough = k.add(rough, k.mul(crack, 0.3))
    natural = k.add(k.mul(body, 0.16), k.mul(fine, 0.028))
    natural = k.add(natural, k.mul(layer, k.mul(i["Strata"], 0.045)))
    h = k.sub(k.mul(natural, k.invert(i["Polish"])), k.mul(crack, 0.035))
    _finish(k, i, o, col, rough, h, k.mul(k.invert(i["Polish"]), 0.1), k.add(k.mul(k.invert(i["Polish"]), 0.04), 0.01), coat=k.mul(i["Polish"], k.invert(crack)))


# ------------------------------------------------------------------ glass

def build_glass(k):
    i, o, _, v = _begin(k, _common(0.0, 0.5) + [
        ("Color A", C, (1, 1, 1, 1), "Glass tint"), ("Color B", C, (0.8, 0.8, 0.8, 1), "Frosted area tint"),
        ("Frost", F, 0.0, 0.0, 1.0, "Sand-blasted surface"),
        ("Frost Patches", F, 0.0, 0.0, 1.0, "Break the frost into patches"),
        ("Ripples", F, 0.0, 0.0, 1.0, "Hand-blown, wavy surface"),
        ("Smudges", F, 0.1, 0.0, 1.0, "Fingerprints and water marks"),
        ("Coat", F, 0.0, 0.0, 1.0, "Extra clear reflective layer"),
        ("IOR", F, 1.45, 1.0, 2.5, "Index of refraction"),
    ])
    octaves = k.mul(i["Detail"], 10.0)
    patch = k.remap(k.noise(v, 1.4, k.add(octaves, 2.0), 0.6, 0.3, label="Frost patches"), 0.42, 0.56)
    frost = k.mul(i["Frost"], k.mix(i["Frost Patches"], 1.0, patch), label="Frost mask")
    density = k.noise(v, 5.0, octaves, 0.65, label="Frost density")
    frost = k.mul(frost, k.mix(i["Detail"], 1.0, k.remap(density, 0.35, 0.65, 0.25, 1.1)), label="Uneven frost")
    grain = k.noise(v, 70.0, 2.0, label="Frost grain")
    smear = k.remap(k.noise(k.stretch(v, (1.0, 1.0, 0.45)), 3.0, octaves, 0.65, 1.2, label="Smudges"), 0.5, 0.75)
    ripple = k.noise(v, 1.8, 1.0, 0.4, 0.8, label="Ripples")
    col = k.mix_col(frost, i["Color A"], k.mix_col(1.0, i["Color A"], i["Color B"], 'MULTIPLY'), label="Frost tint")
    rough = k.add(i["Roughness"], k.mul(frost, 0.5))
    rough = k.add(rough, k.mul(smear, k.mul(i["Smudges"], k.mul(i["Detail"], 0.6))))
    h = k.add(k.mul(ripple, k.mul(i["Ripples"], 0.22)), k.mul(grain, k.mul(frost, 0.0025)))
    _finish(k, i, o, col, rough, h, k.mul(i["Ripples"], 0.11), k.add(k.mul(i["Ripples"], 0.04), 0.002), transmission=1.0, coat=i["Coat"], ior=i["IOR"])


# ------------------------------------------------------------------ camo

def build_camo(k):
    i, o, _, v = _begin(k, _common(0.85, 0.5) + [
        ("Color A", C, (0.3, 0.3, 0.15, 1), "Background"), ("Color B", C, (0.12, 0.16, 0.06, 1), "First layer"),
        ("Color C", C, (0.12, 0.07, 0.03, 1), "Second layer"), ("Color D", C, (0.015, 0.015, 0.01, 1), "Third layer"),
        ("Color E", C, (0.5, 0.46, 0.3, 1), "Top layer"),
        ("Cover B", F, 0.5, 0.0, 1.0, "Area of the first layer"), ("Cover C", F, 0.4, 0.0, 1.0, "Area of the second layer"),
        ("Cover D", F, 0.25, 0.0, 1.0, "Area of the third layer"),
        ("Cover E", F, 0.0, 0.0, 1.0, "Area of the top layer"),
        ("Spot Size", F, 1.0, 0.1, 10.0, "Size of the colour patches; pixels keep their size"),
        ("Digital", F, 0.0, 0.0, 1.0, "0: organic blobs, 1: square pixels"),
        ("Pixel Size", F, 0.07, 0.005, 0.5, "Size of one digital pixel"),
        ("Speckle", F, 0.0, 0.0, 1.0, "Scatters loose pixels, or ragged edges on blobs, along the borders"),
        ("Stripes", F, 0.0, 0.0, 1.0, "Pull the shapes into horizontal tiger stripes"),
        ("Fabric", F, 0.5, 0.0, 1.0, "Woven cloth relief"),
    ])
    px = i["Pixel Size"]
    snapped = k.vmath('SNAP', v, k.combine(px, px, px), "Pixel grid")
    vec = k.mix_vec(k.math('GREATER_THAN', i["Digital"], 0.5), v, snapped, "Blobs / pixels")
    vec = k.mix_vec(i["Stripes"], vec, k.stretch(vec, (0.45, 0.45, 2.6)), "Stripes")

    wn = k.node("TexWhiteNoise", "Random per pixel", noise_dimensions='3D')
    k.put(wn.inputs['Vector'], k.vmath('FLOOR', k.vmath('DIVIDE', v, k.combine(px, px, px))))
    ragged = k.noise(v, k.math('DIVIDE', 0.7, px), 2.0, 0.6, color=True, label="Ragged edges")
    loose = k.mix_vec(k.math('GREATER_THAN', i["Digital"], 0.5), ragged, wn.outputs['Color'], "Speckle")
    loose = [*k.separate(loose), k.math('FRACT', k.mul(wn.outputs['Value'], 7.0))]

    def layer(offset, cover, scale, label, rnd):
        n = k.noise(k.vmath('ADD', vec, offset), k.math('DIVIDE', scale, i["Spot Size"]), k.mul(i["Detail"], 6.0), 0.5,
                    k.mul(i["Stripes"], 0.5), label=label)
        n = k.add(n, k.mul(k.sub(rnd, 0.5), k.mul(i["Speckle"], 0.22)))
        n = k.mul(n, k.math('GREATER_THAN', cover, 0.0))        # no cover, no stray spots
        cut = k.remap(cover, 0.0, 1.0, 0.7, 0.28, False)
        return k.remap(n, cut, k.add(cut, 0.006), smooth=False)
    col = k.mix_col(layer((0, 0, 0), i["Cover B"], 1.5, "First layer", loose[0]), i["Color A"], i["Color B"])
    col = k.mix_col(layer((17.3, 5.1, 9.7), i["Cover C"], 1.7, "Second layer", loose[1]), col, i["Color C"])
    col = k.mix_col(layer((3.9, 23.7, 14.2), i["Cover D"], 2.0, "Third layer", loose[2]), col, i["Color D"])
    col = k.mix_col(layer((31.6, 12.9, 6.4), i["Cover E"], 2.2, "Top layer", loose[3]), col, i["Color E"])

    threads = None
    for axis in 'XYZ':      # two of the three are always visible on any face
        t = k.wave(v, 14.0, 'BANDS', axis, 'SIN', 0.15, 1.0, 4.0, f"Threads {axis}")
        threads = t if threads is None else k.add(threads, t)
    threads = k.mul(threads, 1 / 3)
    fuzz = k.noise(v, 45.0, 3.0, 0.7, label="Cloth fuzz")
    fade = k.noise(v, 0.9, 4.0, label="Fading")
    col = k.mix_col(k.mul(k.remap(threads, 0.2, 0.8, 1.0, 0.0), k.mul(i["Fabric"], 0.4)), col,
                    (0.4, 0.4, 0.4, 1), 'MULTIPLY', "Thread shadows")
    col = k.mix_col(k.remap(fade, 0.4, 0.75, 0.0, 0.12), col, (0.5, 0.48, 0.42, 1), label="Faded cloth")
    rough = k.add(i["Roughness"], k.mul(k.sub(fuzz, 0.5), k.mul(i["Detail"], 0.3)))
    h = k.mul(k.add(k.mul(threads, 0.012), k.mul(fuzz, 0.004)), i["Fabric"])
    _finish(k, i, o, col, rough, h, k.mul(i["Fabric"], 0.008), k.add(k.mul(i["Fabric"], 0.006), 0.001))


# ------------------------------------------------------------------ paint

def build_paint(k):
    i, o, _, v = _begin(k, _common(0.35, 0.4) + [
        ("Color A", C, (0.5, 0.02, 0.02, 1), "Paint"), ("Color B", C, (0.1, 0.0, 0.02, 1), "Colour seen at shallow angles"),
        ("Angle Shift", F, 0.0, 0.0, 1.0, "Turns towards Color B as the surface turns away"),
        ("Flakes", F, 0.0, 0.0, 1.0, "Metallic flakes"),
        ("Flake Size", F, 0.008, 0.002, 0.2, "Size of one flake"),
        ("Clear Coat", F, 0.0, 0.0, 1.0, "Glossy lacquer on top"),
        ("Orange Peel", F, 0.1, 0.0, 1.0, "Slight waviness of sprayed paint"),
        ("Brush Marks", F, 0.0, 0.0, 1.0, "Strokes of hand-painted surfaces, along X"),
    ])
    octaves = k.mul(i["Detail"], 10.0)
    cell = k.voronoi(v, k.math('DIVIDE', 1.0, i["Flake Size"]), label="Flakes")
    glint, tilt, _ = k.separate(cell.outputs['Color'])
    peel = k.noise(v, 22.0, 1.0, 0.4, label="Orange peel")
    stroke = k.noise(k.stretch(v, (0.8, 26.0, 26.0)), 1.0, k.add(octaves, 1.0), 0.6, 0.3, label="Brush marks")
    uneven = k.noise(v, 1.3, octaves, 0.6, label="Uneven paint")
    view = k.node("LayerWeight", "Viewing angle")
    k.put(view.inputs['Blend'], 0.45)
    col = k.mix_col(k.mul(view.outputs['Facing'], i["Angle Shift"]), i["Color A"], i["Color B"], label="Colour shift")
    bright = k.mix_col(0.22, col, (0.9, 0.9, 0.9, 1))
    col = k.mix_col(k.mul(k.remap(glint, 0.35, 1.0), k.mul(i["Flakes"], 0.8)), col, bright, label="Glints")
    col = k.mix_col(k.mul(k.remap(uneven, 0.3, 0.7), k.mul(i["Detail"], 0.3)), col, (0.6, 0.6, 0.6, 1), 'MULTIPLY', "Unevenness")
    rough = k.add(i["Roughness"], k.mul(k.sub(uneven, 0.5), k.mul(i["Detail"], 0.35)))
    rough = k.add(rough, k.mul(k.sub(tilt, 0.5), k.mul(i["Flakes"], 0.2)))
    h = k.add(k.mul(peel, k.mul(i["Orange Peel"], 0.004)), k.mul(stroke, k.mul(i["Brush Marks"], 0.012)))
    mid = k.mul(i["Brush Marks"], 0.006)
    _finish(k, i, o, col, rough, h, mid, k.add(k.mul(i["Brush Marks"], 0.003), 0.002),
            metallic=k.mul(i["Flakes"], 0.75), coat=i["Clear Coat"])


# ------------------------------------------------------------------ concrete

def build_concrete(k):
    i, o, _, v = _begin(k, _common(0.8, 0.6) + [
        ("Color A", C, (0.36, 0.35, 0.33, 1), "Concrete"), ("Color B", C, (0.2, 0.195, 0.185, 1), "Stains and damp"),
        ("Color C", C, (0.06, 0.055, 0.05, 1), "Holes, cracks and pebbles"),
        ("Stains", F, 0.5, 0.0, 1.0, "Cloudy dark areas"), ("Holes", F, 0.4, 0.0, 1.0, "Air bubbles"),
        ("Cracks", F, 0.2, 0.0, 1.0, "Thin cracks"), ("Pebbles", F, 0.0, 0.0, 1.0, "Exposed stones or terrazzo chips"),
        ("Board Marks", F, 0.0, 0.0, 1.0, "Lines left by wooden formwork, stacked along Z"),
        ("Polish", F, 0.0, 0.0, 1.0, "Smooth, sealed floor"),
    ])
    octaves = k.add(k.mul(i["Detail"], 10.0), 2.0)
    cloud = k.noise(v, 1.1, octaves, 0.62, 0.3, label="Stains")
    sand = k.noise(v, 32.0, k.mul(octaves, 0.5), 0.7, label="Sand")
    wave = k.noise(v, 2.5, 3.0, label="Uneven surface")
    # bubbles: only some cells get one, each with its own size
    cell = k.voronoi(v, 9.0, label="Air bubbles")
    size, _, _ = k.separate(cell.outputs['Color'])
    radius = k.mul(k.remap(size, k.invert(k.mul(i["Holes"], 0.8)), 1.0, 0.0, 1.0, False), 0.2)
    hole = k.remap(k.sub(radius, cell.outputs['Distance']), 0.0, 0.03)
    warp = k.vmath('SUBTRACT', k.noise(v, 2.0, 5.0, 0.6, color=True), (0.5, 0.5, 0.5))
    line = k.voronoi(k.vmath('ADD', v, k.vmath('SCALE', warp, 0.7)), 0.8, 'DISTANCE_TO_EDGE', label="Crack network").outputs['Distance']
    crack = k.mul(k.remap(line, 0.0, 0.009, 1.0, 0.0), k.remap(wave, k.remap(i["Cracks"], 0.0, 1.0, 0.75, 0.2, False),
                  k.remap(i["Cracks"], 0.0, 1.0, 0.85, 0.35, False)), label="Cracks")
    stone = k.voronoi(v, 6.5, label="Pebbles")
    kind, tint, _ = k.separate(stone.outputs['Color'])
    edge = k.voronoi(v, 6.5, 'DISTANCE_TO_EDGE', label="Pebble outlines").outputs['Distance']
    peb = k.mul(k.remap(edge, 0.03, 0.06), k.math('LESS_THAN', kind, k.mul(i["Pebbles"], 0.9)), label="Pebble mask")
    _, _, z = k.separate(v)
    board = k.math('PINGPONG', k.mul(z, 2.2), 0.5)
    joint = k.mul(k.remap(board, 0.0, 0.02, 1.0, 0.0), i["Board Marks"], label="Board joints")
    grain = k.mul(k.noise(k.stretch(v, (1.0, 1.0, 22.0)), 1.0, 5.0, 0.6, label="Board grain"), i["Board Marks"])

    col = k.mix_col(k.mul(k.remap(cloud, 0.36, 0.68), i["Stains"]), i["Color A"], i["Color B"], label="Stains")
    col = k.mix_col(k.mul(k.remap(sand, 0.4, 0.7), k.mul(i["Detail"], 0.6)), col, (0.6, 0.6, 0.6, 1), 'MULTIPLY', "Sand")
    col = k.mix_col(peb, col, k.mix_col(k.ramp(tint, [(0.0, 0.0), (1.0, 1.0)]), i["Color B"], i["Color C"]), label="Pebbles")
    col = k.mix_col(k.mul(k.max(k.max(hole, crack), k.mul(joint, 0.6)), 0.85), col, i["Color C"], label="Holes and cracks")
    rough = k.add(i["Roughness"], k.mul(k.sub(cloud, 0.5), k.mul(i["Detail"], 0.4)))
    natural = k.add(k.add(k.mul(wave, 0.025), k.mul(sand, 0.008)), k.mul(grain, 0.02))
    h = k.mul(natural, k.invert(i["Polish"]))
    h = k.sub(h, k.add(k.add(k.mul(hole, 0.03), k.mul(crack, 0.02)), k.mul(joint, 0.015)))
    flat = k.invert(i["Polish"])
    _finish(k, i, o, col, rough, h, k.mul(flat, 0.0165), 0.018, coat=k.mul(i["Polish"], k.invert(k.max(hole, crack))))


# ------------------------------------------------------------------ tiles and brick

def build_tiles(k):
    i, o, p, v = _begin(k, _common(0.2, 0.7) + [
        ("Color A", C, (0.8, 0.8, 0.78, 1), "Tile or brick"), ("Color B", C, (0.5, 0.5, 0.5, 1), "Second colour"),
        ("Color C", C, (0.3, 0.29, 0.27, 1), "Grout or mortar"),
        ("Width", F, 0.5, 0.02, 5.0, "Length of one tile"), ("Height", F, 0.5, 0.02, 5.0, "Height of one row"),
        ("Row Offset", F, 0.0, 0.0, 1.0, "Shift of every second row: 0.5 for brickwork"),
        ("Gap", F, 0.02, 0.0, 0.2, "Width of the joint"), ("Rounding", F, 0.3, 0.0, 1.0, "Soft tile edges"),
        ("Variation", F, 0.3, 0.0, 1.0, "Mixes Color B in, tile by tile"),
        ("Checker", F, 0.0, 0.0, 1.0, "Alternate Color A and Color B"),
        ("Rustic", F, 0.0, 0.0, 1.0, "Rough, chipped surface like old brick"),
        ("Glaze", F, 0.0, 0.0, 1.0, "Glossy coat on the tiles"),
    ])
    octaves = k.add(k.mul(i["Detail"], 8.0), 2.0)
    x, y = _plane(k, i, p)
    wob = k.noise(v, 7.0, octaves, 0.6, label="Chipped outline")
    fine = k.noise(v, 18.0, octaves, k.remap(i["Detail"], 0.0, 1.0, 0.4, 0.75, False), label="Surface")
    broad = k.noise(v, 1.6, 4.0, label="Large variation")
    row = k.math('FLOOR', k.math('DIVIDE', y, i["Height"]), label="Row")
    shift = k.mul(k.math('FLOORED_MODULO', row, 2.0), i["Row Offset"])
    along = k.add(k.math('DIVIDE', x, i["Width"]), shift)
    column = k.math('FLOOR', along, label="Column")
    fx = k.mul(k.math('FRACT', along), i["Width"])
    fy = k.mul(k.math('FRACT', k.math('DIVIDE', y, i["Height"])), i["Height"])
    mini = lambda a, b: k.math('MINIMUM', a, b)
    dist = mini(mini(fx, k.sub(i["Width"], fx)), mini(fy, k.sub(i["Height"], fy)))
    dist = k.sub(dist, k.mul(k.remap(wob, 0.4, 0.8), k.mul(i["Rustic"], 0.035)), label="Distance to joint")
    half = k.mul(i["Gap"], 0.5)
    tile = k.remap(dist, half, k.add(half, 0.006), label="Tile mask")
    profile = k.remap(dist, half, k.add(half, k.add(k.mul(i["Rounding"], 0.05), 0.004)), label="Tile profile")
    wn = k.node("TexWhiteNoise", "Random per tile", noise_dimensions='3D')
    k.put(wn.inputs['Vector'], k.combine(column, row, i["Seed"]))
    rnd, rnd2, _ = k.separate(wn.outputs['Color'])
    check = k.math('FLOORED_MODULO', k.add(column, row), 2.0)
    col = k.mix_col(k.mix(i["Checker"], k.mul(rnd, i["Variation"]), check), i["Color A"], i["Color B"], label="Tile colour")
    col = k.mix_col(k.mul(rnd2, k.mul(i["Variation"], 0.5)), col, (0.45, 0.45, 0.45, 1), 'MULTIPLY', "Tone per tile")
    dirt = k.mul(k.remap(fine, 0.35, 0.7), k.add(k.mul(i["Rustic"], 0.7), k.mul(k.mul(i["Detail"], i["Detail"]), 0.6)))
    col = k.mix_col(dirt, col, (0.45, 0.42, 0.4, 1), 'MULTIPLY', "Surface tone")
    grout = k.mix_col(k.remap(fine, 0.3, 0.7), i["Color C"], (0.6, 0.6, 0.6, 1), 'MULTIPLY', "Grout")
    col = k.mix_col(tile, grout, col)
    rough = k.add(i["Roughness"], k.mul(k.sub(broad, 0.45), k.mul(i["Detail"], 0.3)))
    rough = k.mix(tile, 0.9, rough)
    h = k.add(k.mul(profile, 0.022), k.mul(k.mul(fine, i["Rustic"]), k.mul(tile, 0.022)))
    h = k.add(h, k.mul(k.mul(tile, rnd2), k.mul(i["Rustic"], 0.01)))
    h = k.add(h, k.mul(k.mul(fine, k.invert(tile)), 0.006))
    _finish(k, i, o, col, rough, h, 0.018, 0.016, coat=k.mul(i["Glaze"], tile))


# ------------------------------------------------------------------ fabric

def build_fabric(k):
    i, o, p, v = _begin(k, _common(0.85, 0.7) + [
        ("Color A", C, (0.05, 0.1, 0.25, 1), "Threads one way"), ("Color B", C, (0.6, 0.6, 0.58, 1), "Threads the other way"),
        ("Color C", C, (0.3, 0.02, 0.02, 1), "Stripes or tartan"),
        ("Threads", F, 24.0, 2.0, 200.0, "Threads per unit"),
        ("Twill", F, 0.0, 0.0, 1.0, "0: plain weave, 0.5: diagonal twill, 1: denim, where the first threads dominate"),
        ("Pattern", F, 0.0, 0.0, 1.0, "Woven tartan in Color C"),
        ("Pattern Size", F, 0.5, 0.05, 5.0, "Size of one tartan repeat"),
        ("Fading", F, 0.2, 0.0, 1.0, "Washed-out areas"), ("Fuzz", F, 0.3, 0.0, 1.0, "Loose fibres"),
    ])
    octaves = k.mul(i["Detail"], 10.0)
    x, y = _plane(k, i, p)
    loose = k.mul(k.sub(k.noise(v, 3.0, 2.0, label="Loose threads"), 0.5), k.mul(i["Detail"], 0.05))
    a = k.mul(k.add(x, loose), i["Threads"])
    b = k.mul(k.add(y, loose), i["Threads"])
    ia, ib = k.math('FLOOR', a), k.math('FLOOR', b)
    plain = k.math('FLOORED_MODULO', k.add(ia, ib), 2.0)
    twill = k.math('GREATER_THAN', k.math('FLOORED_MODULO', k.sub(ia, ib), 4.0), k.mix(k.math('GREATER_THAN', i["Twill"], 0.75), 1.5, 0.5))
    over = k.mix(k.math('GREATER_THAN', i["Twill"], 0.25), plain, twill, "Which thread is on top")
    # a thread is round: highest along its middle
    def rounded(t):
        d = k.sub(k.math('FRACT', t), 0.5)
        return k.math('SQRT', k.max(k.invert(k.mul(k.mul(d, d), 3.8)), 0.0))
    across = k.mix(over, rounded(b), rounded(a), "Thread height")
    fibre = k.mix(over, k.noise(k.stretch(v, (25.0, 130.0, 130.0)), 1.0, 2.0), k.noise(k.stretch(v, (130.0, 130.0, 25.0)), 1.0, 2.0), "Fibres")
    fuzz = k.noise(v, 55.0, 3.0, 0.7, label="Fuzz")
    fade = k.remap(k.noise(v, 1.2, octaves, 0.6, label="Fading"), 0.4, 0.72)

    def bands(t):
        q = k.math('FRACT', k.math('DIVIDE', t, i["Pattern Size"]))
        wide = k.math('LESS_THAN', k.math('ABSOLUTE', k.sub(q, 0.3)), 0.17)
        thin = k.math('LESS_THAN', k.math('ABSOLUTE', k.sub(q, 0.78)), 0.025)
        return k.mul(k.max(wide, thin), i["Pattern"])
    warp = k.mix_col(bands(x), i["Color A"], i["Color C"], label="Threads one way")
    weft = k.mix_col(bands(y), i["Color B"], i["Color C"], label="Threads the other way")
    col = k.mix_col(over, weft, warp, label="Weave")
    col = k.mix_col(k.mul(fade, k.mul(i["Fading"], 0.6)), col, (0.75, 0.75, 0.74, 1), label="Fading")
    col = k.mix_col(k.remap(across, 0.2, 0.9, 0.75, 0.0), col, (0.25, 0.25, 0.25, 1), 'MULTIPLY', "Between threads")
    col = k.mix_col(k.mul(k.remap(fibre, 0.35, 0.7), 0.4), col, (0.5, 0.5, 0.5, 1), 'MULTIPLY', "Fibres")
    rough = k.add(i["Roughness"], k.mul(k.sub(fuzz, 0.5), 0.2))
    unit = k.math('DIVIDE', 0.35, i["Threads"], label="Thread thickness")
    h = k.add(k.mul(across, unit), k.mul(k.mul(fuzz, i["Fuzz"]), k.mul(unit, 0.6)))
    _finish(k, i, o, col, rough, h, k.mul(unit, 0.9), k.mul(unit, 0.4))


# ------------------------------------------------------------------ leather

def build_leather(k):
    i, o, _, v = _begin(k, _common(0.45, 0.6) + [
        ("Color A", C, (0.25, 0.09, 0.035, 1), "Leather"), ("Color B", C, (0.07, 0.022, 0.01, 1), "Creases"),
        ("Color C", C, (0.5, 0.26, 0.12, 1), "Rubbed, worn areas"),
        ("Grain Size", F, 0.06, 0.01, 0.5, "Size of the skin cells"),
        ("Grain", F, 0.6, 0.0, 1.0, "Depth of the skin cells"), ("Wrinkles", F, 0.3, 0.0, 1.0, "Long creases"),
        ("Suede", F, 0.0, 0.0, 1.0, "Brushed, velvety nap instead of smooth skin"),
        ("Rubbed", F, 0.25, 0.0, 1.0, "Areas polished by use"), ("Finish", F, 0.0, 0.0, 1.0, "Clear gloss, up to patent leather"),
    ])
    octaves = k.mul(i["Detail"], 10.0)
    warp = k.vmath('SUBTRACT', k.noise(v, 5.0, 3.0, 0.6, color=True), (0.5, 0.5, 0.5))
    w = k.vmath('ADD', v, k.vmath('SCALE', warp, k.mul(i["Grain Size"], 1.2)))
    freq = k.math('DIVIDE', 1.0, i["Grain Size"])
    edge = k.voronoi(w, freq, 'DISTANCE_TO_EDGE', label="Skin cells").outputs['Distance']
    cell = k.remap(edge, 0.0, 0.28, label="Cell bulge")
    small = k.remap(k.voronoi(w, k.mul(freq, 2.3), 'DISTANCE_TO_EDGE', label="Fine cells").outputs['Distance'], 0.0, 0.2)
    grain = k.add(k.mul(cell, 0.75), k.mul(small, k.mul(i["Detail"], 0.4)))
    fold = k.noise(k.stretch(v, (1.0, 1.0, 2.6)), 1.5, 4.0, 0.5, 0.8, label="Wrinkles")
    fold = k.mul(k.remap(k.math('ABSOLUTE', k.sub(fold, 0.5)), 0.0, 0.035, 1.0, 0.0), i["Wrinkles"])
    use = k.mul(k.remap(k.noise(v, 1.4, octaves, 0.6, label="Use"), 0.42, 0.68), i["Rubbed"])
    nap = k.noise(v, 60.0, 4.0, 0.75, label="Nap")
    smooth_skin = k.invert(i["Suede"])
    deep = k.mul(k.invert(cell), k.mul(i["Grain"], smooth_skin))
    col = k.mix_col(k.mul(use, 0.6), i["Color A"], i["Color C"], label="Rubbed")
    col = k.mix_col(k.max(k.mul(deep, 0.8), k.mul(fold, 0.7)), col, i["Color B"], label="Creases")
    col = k.mix_col(k.mul(k.remap(nap, 0.3, 0.7), k.mul(i["Suede"], 0.7)), col, (0.45, 0.45, 0.45, 1), 'MULTIPLY', "Nap")
    tone = k.remap(k.noise(v, 9.0, octaves, 0.65, label="Uneven dye"), 0.3, 0.7)
    col = k.mix_col(k.mul(tone, k.mul(i["Detail"], 0.45)), col, (0.55, 0.55, 0.55, 1), 'MULTIPLY', "Uneven dye")
    rough = k.add(k.sub(i["Roughness"], k.mul(use, 0.15)), k.mul(deep, 0.25))
    rough = k.add(rough, k.mul(k.sub(tone, 0.5), k.mul(i["Detail"], 0.2)))
    rough = k.mix(i["Suede"], rough, 0.95)
    size = k.mul(i["Grain Size"], 0.22)
    h = k.mul(k.mul(grain, size), k.mul(i["Grain"], smooth_skin))
    h = k.add(k.sub(h, k.mul(fold, 0.014)), k.mul(nap, k.mul(i["Suede"], 0.006)))
    _finish(k, i, o, col, rough, h, k.mul(size, k.mul(i["Grain"], k.mul(smooth_skin, 0.75))), k.add(k.mul(size, 0.4), 0.004),
            coat=k.mul(i["Finish"], smooth_skin))


# ------------------------------------------------------------------ plastic and rubber

def build_plastic(k):
    i, o, _, v = _begin(k, _common(0.35, 0.5) + [
        ("Color A", C, (0.8, 0.12, 0.02, 1), "Plastic or rubber"), ("Color B", C, (0.9, 0.9, 0.88, 1), "Speckles"),
        ("Color C", C, (0.03, 0.03, 0.035, 1), "Second speckles"),
        ("Texture", F, 0.3, 0.0, 1.0, "Moulded grain, as on tools and dashboards"),
        ("Texture Size", F, 0.02, 0.003, 0.3, "Size of the moulded grain"),
        ("Speckles", F, 0.0, 0.0, 1.0, "Recycled-plastic flecks"), ("Ribs", F, 0.0, 0.0, 1.0, "Grip ribs, stacked along Z"),
        ("Rib Size", F, 0.1, 0.01, 1.0, "Distance between ribs"),
        ("Scuffs", F, 0.15, 0.0, 1.0, "Pale scratches from handling"), ("Gloss", F, 0.0, 0.0, 1.0, "Extra clear shine"),
        ("Translucency", F, 0.0, 0.0, 1.0, "Lets light through, like a bottle"),
    ])
    octaves = k.mul(i["Detail"], 10.0)
    grain = k.noise(v, k.math('DIVIDE', 0.6, i["Texture Size"]), 2.0, 0.5, label="Moulded grain")
    grain = k.remap(grain, 0.4, 0.62)
    smear = k.noise(v, 2.0, octaves, 0.6, 0.4, label="Handling")
    def scuff(stretch):
        n = k.noise(k.stretch(v, stretch), 2.2, 2.0, 0.5, 0.4)
        return k.remap(k.math('ABSOLUTE', k.sub(n, 0.5)), 0.0, 0.006, 1.0, 0.0)
    scuffs = k.mul(k.max(scuff((0.8, 5.0, 3.0)), scuff((4.0, 0.9, 2.0))), k.mul(k.remap(smear, 0.45, 0.65), k.mul(i["Scuffs"], k.mul(i["Detail"], 2.0))))
    warp = k.vmath('ADD', v, k.vmath('SCALE', k.noise(v, 9.0, 2.0, color=True), 0.06))
    chip = k.voronoi(warp, 13.0, label="Speckles")
    pick, which, size = k.separate(chip.outputs['Color'])
    fleck = k.mul(k.remap(k.sub(k.mul(size, 0.5), chip.outputs['Distance']), 0.0, 0.03),
                  k.math('LESS_THAN', pick, i["Speckles"]), label="Speckle mask")
    _, _, z = k.separate(v)
    rib = k.math('PINGPONG', k.math('DIVIDE', z, i["Rib Size"]), 0.5)
    rib = k.mul(k.remap(rib, 0.12, 0.3), i["Ribs"], label="Ribs")
    col = k.mix_col(fleck, i["Color A"], k.mix_col(k.math('GREATER_THAN', which, 0.5), i["Color B"], i["Color C"]), label="Speckles")
    col = k.mix_col(k.mul(scuffs, 0.35), col, (0.7, 0.7, 0.7, 1), label="Scuffs")
    col = k.mix_col(k.mul(k.remap(smear, 0.35, 0.7), k.mul(k.mul(i["Detail"], i["Detail"]), 0.45)), col, (0.6, 0.6, 0.6, 1), 'MULTIPLY', "Handling")
    rough = k.add(i["Roughness"], k.mul(k.sub(smear, 0.45), k.mul(i["Detail"], 0.7)))
    rough = k.add(k.add(rough, k.mul(scuffs, 0.25)), k.mul(i["Texture"], 0.12))
    ribs = k.mul(rib, k.mul(i["Rib Size"], 0.25))
    h = k.add(k.mul(grain, k.mul(i["Texture"], k.mul(i["Texture Size"], 0.2))), ribs)
    h = k.sub(h, k.mul(scuffs, 0.002))
    half = k.mul(k.mul(i["Ribs"], i["Rib Size"]), 0.125)
    _finish(k, i, o, col, rough, h, half, k.add(half, k.add(k.mul(i["Texture Size"], 0.1), 0.001)), transmission=i["Translucency"], coat=i["Gloss"])


# ------------------------------------------------------------------ motion

def build_time(k):
    """Seconds since frame 0, so waves, fog and glass move without keyframes."""
    _, o = _io(k, [], [("Seconds", F)])
    n = k.node("Value", "Time")
    d = n.outputs[0].driver_add("default_value").driver
    d.type, d.expression = 'SCRIPTED', "frame / 24"
    k.put(o["Seconds"], n.outputs[0])


SPEED = ("Speed", F, 0.0, 0.0, 10.0, "Moves by itself while the animation plays. 0 stands still")


def _time(k, i):
    return k.mul(k.group(get_group('TIME')).outputs["Seconds"], i["Speed"], label="Movement")


def _inwards(k, i, vec, depth):
    """Pattern coordinates as if seen below the surface: shifts with the view, which reads as depth."""
    view = k.node("VectorTransform", "View direction", vector_type='VECTOR', convert_from='WORLD', convert_to='OBJECT')
    k.put(view.inputs[0], k.node("NewGeometry").outputs['Incoming'])
    return k.vmath('SUBTRACT', vec, k.vmath('SCALE', k.vmath('NORMALIZE', view.outputs[0]), k.mul(i["Scale"], depth)), "Below the surface")


# ------------------------------------------------------------------ ice

def build_ice(k):
    i, o, _, v = _begin(k, _common(0.04, 0.5) + [
        ("Color A", C, (0.85, 0.95, 1, 1), "Ice tint"), ("Color B", C, (0.75, 0.88, 0.95, 1), "Cloudy inside"),
        ("Color C", C, (0.95, 0.98, 1, 1), "Frost, cracks and bubbles"),
        ("Cracks", F, 0.4, 0.0, 1.0, "White cracks inside the ice"),
        ("Bubbles", F, 0.2, 0.0, 1.0, "Trapped air"),
        ("Cloudiness", F, 0.2, 0.0, 1.0, "Milky core, as in ice from a freezer"),
        ("Frost", F, 0.0, 0.0, 1.0, "Crystals growing over the surface"),
        ("Melt", F, 0.3, 0.0, 1.0, "Soft, uneven, wet surface"),
        ("IOR", F, 1.31, 1.0, 2.5, "Index of refraction"),
    ])
    octaves = k.add(k.mul(i["Detail"], 8.0), 1.0)
    warp = k.vmath('SUBTRACT', k.noise(v, 1.6, 3.0, 0.55, color=True, label="Warp"), (0.5, 0.5, 0.5))

    # the same cracks at three depths: thin lines near the surface, soft sheets further in
    crack = None
    for depth, scale, width, power in ((0.02, 1.1, 0.012, 1.0), (0.16, 1.5, 0.035, 0.6), (0.38, 1.9, 0.08, 0.4)):
        q = k.vmath('ADD', _inwards(k, i, v, depth), k.vmath('SCALE', warp, 0.55))
        line = k.voronoi(k.vmath('ADD', q, (depth * 31, depth * 17, 0)), scale, 'DISTANCE_TO_EDGE', label="Cracks").outputs['Distance']
        gone = k.remap(k.noise(q, 1.3, 2.0, label="Crack breaks"), k.remap(i["Cracks"], 0.0, 1.0, 0.75, 0.15, False),
                       k.remap(i["Cracks"], 0.0, 1.0, 0.9, 0.45, False))
        part = k.mul(k.mul(k.remap(line, 0.0, width, 1.0, 0.0), gone), power)
        crack = part if crack is None else k.max(crack, part)
    veil = k.remap(k.noise(v, 7.0, octaves, 0.7, label="Broken light"), 0.3, 0.7, 0.35, 1.0)
    crack = k.mul(k.mul(crack, veil), k.remap(i["Cracks"], 0.0, 0.05), label="Cracks")

    inside = _inwards(k, i, v, 0.12)
    bubble = k.voronoi(k.stretch(inside, (1.0, 1.0, 0.6)), 6.0, label="Bubbles")
    pick, size, _ = k.separate(bubble.outputs['Color'])
    radius = k.mul(k.remap(size, 0.0, 1.0, 0.07, 0.3, False), k.math('LESS_THAN', pick, k.mul(i["Bubbles"], 0.8)))
    bub = k.remap(k.sub(radius, bubble.outputs['Distance']), 0.0, 0.04, label="Bubbles")
    cloud = k.noise(_inwards(k, i, v, 0.3), 1.3, octaves, 0.6, 0.4, label="Cloudy core")
    cloud = k.mul(k.remap(cloud, k.remap(i["Cloudiness"], 0.0, 1.0, 0.7, 0.15, False),
                          k.remap(i["Cloudiness"], 0.0, 1.0, 0.95, 0.55, False)), k.remap(i["Cloudiness"], 0.0, 0.05), label="Cloudy")

    # frost: feathery, because the cells are pulled along a swirling direction
    feather = k.vmath('ADD', v, k.vmath('SCALE', warp, 1.4))
    needle = k.noise(k.stretch(feather, (3.0, 14.0, 14.0)), 1.6, octaves, 0.7, 0.8, label="Frost crystals")
    spread = k.noise(v, 1.5, octaves, 0.65, label="Frost spread")
    frost = k.add(k.sub(spread, 0.5), k.mul(k.sub(needle, 0.5), 0.8))
    frost = k.mul(k.remap(frost, k.remap(i["Frost"], 0.0, 1.0, 0.25, -0.45, False),
                          k.remap(i["Frost"], 0.0, 1.0, 0.4, -0.05, False)), k.remap(i["Frost"], 0.0, 0.05), label="Frost")

    col = k.mix_col(cloud, i["Color A"], i["Color B"], label="Cloudy")
    white = k.max(k.max(crack, k.mul(bub, 0.6)), frost)
    col = k.mix_col(white, col, i["Color C"], label="Frost, cracks, bubbles")
    solid = k.max(k.max(k.mul(crack, 0.7), k.mul(bub, 0.4)), k.max(k.mul(cloud, 0.65), k.mul(frost, 0.85)), label="Not clear here")
    wave = k.noise(v, 1.7, 1.5, 0.4, 0.5, label="Melted surface")
    rough = k.add(i["Roughness"], k.mul(frost, 0.5))
    rough = k.add(rough, k.mul(k.remap(needle, 0.4, 0.7), k.mul(i["Detail"], 0.06)))
    h = k.add(k.mul(wave, k.mul(i["Melt"], 0.16)), k.mul(k.mul(needle, frost), 0.018))
    _finish(k, i, o, col, rough, h, k.mul(i["Melt"], 0.08), k.add(k.mul(i["Melt"], 0.03), 0.005),
            transmission=k.invert(solid), ior=i["IOR"], coat=k.mul(i["Melt"], k.mul(k.invert(frost), 0.5)))


# ------------------------------------------------------------------ water

def build_water(k):
    i, o, _, v = _begin(k, _common(0.02, 0.6) + [
        ("Color A", C, (0.8, 0.95, 1, 1), "Clear water"), ("Color B", C, (0.01, 0.06, 0.1, 1), "Deep or muddy water"),
        ("Color C", C, (0.92, 0.96, 0.97, 1), "Foam and light lines"),
        SPEED,
        ("Waves", F, 0.4, 0.0, 1.0, "Large, slow waves"), ("Ripples", F, 0.3, 0.0, 1.0, "Small ripples"),
        ("Chop", F, 0.2, 0.0, 1.0, "Sharp wave tops, as in wind"),
        ("Depth", F, 0.0, 0.0, 1.0, "0 is clear like a glass of water, 1 is open sea"),
        ("Foam", F, 0.0, 0.0, 1.0, "White foam on the wave tops"),
        ("Light Lines", F, 0.0, 0.0, 1.0, "Dancing net of sunlight, as in a pool"),
        ("Drops", F, 0.0, 0.0, 1.0, "Water drops on the surface"), ("Drop Size", F, 0.1, 0.01, 1.0, "Size of the largest drops"),
        ("IOR", F, 1.333, 1.0, 2.5, "Index of refraction"),
    ])
    octaves = k.mul(i["Detail"], 6.0)
    t = _time(k, i)
    drift = k.vmath('ADD', v, k.combine(k.mul(t, 0.12), k.mul(t, 0.07), 0.0))
    slow, fast = k.mul(t, 0.28, label="Slow"), k.mul(t, 0.6, label="Fast")
    swell = k.noise(drift, 0.9, k.add(octaves, 1.0), 0.42, 0.3, w=slow, label="Waves")
    crest = k.noise(drift, 1.5, k.add(octaves, 1.0), 0.5, 0.2, w=slow, label="Wave tops")
    sharp = k.invert(k.mul(k.math('ABSOLUTE', k.sub(crest, 0.5)), 4.0), clamp=True)      # folded noise: pointed ridges
    ripple = k.noise(drift, 5.0, k.mul(octaves, 0.6), 0.5, 0.5, w=fast, label="Ripples")
    sea = k.mix(i["Chop"], swell, k.add(k.mul(swell, 0.45), k.mul(sharp, 0.45)), "Sea")

    # foam: solid on the highest water, thinning out into lace around it
    lace = k.voronoi(k.vmath('ADD', drift, k.vmath('SCALE', k.noise(drift, 3.0, 4.0, 0.6, color=True), 0.45)), 4.5, 'DISTANCE_TO_EDGE', label="Foam lace")
    lace = k.remap(lace.outputs['Distance'], 0.0, 0.2, 1.0, 0.0)
    froth = k.noise(drift, 16.0, 5.0, 0.72, label="Foam bubbles")
    streak = k.noise(k.stretch(drift, (0.8, 2.6, 1.6)), 1.4, 5.0, 0.6, 0.6, label="Foam streaks")
    start = k.remap(i["Foam"], 0.0, 1.0, 0.72, 0.42, False)
    crowd = k.add(k.mul(sea, 0.6), k.mul(streak, 0.4))
    crowd = k.remap(crowd, start, k.add(start, 0.2), smooth=False, label="Where foam gathers")
    foam = k.add(k.mul(crowd, 0.95), k.add(k.mul(k.mul(lace, 0.5), k.remap(crowd, 0.0, 0.3)), k.mul(k.sub(froth, 0.5), 1.3)))
    foam = k.mul(k.mul(k.remap(foam, 0.4, 0.75), k.remap(crowd, 0.0, 0.12)), k.remap(i["Foam"], 0.0, 0.05), label="Foam")

    # light lines: two nets sliding over each other, as light does below waves
    def net(scale, speed):
        bent = k.vmath('ADD', drift, k.vmath('SCALE', k.noise(drift, 1.6, 2.0, color=True, w=fast), 0.7))
        c = k.node("TexVoronoi", "Light net", feature='DISTANCE_TO_EDGE', voronoi_dimensions='4D')
        for name, x in (("Vector", bent), ("Scale", scale), ("W", k.mul(t, speed))):
            k.put(c.inputs[name], x)
        return k.math('POWER', k.remap(c.outputs['Distance'], 0.0, 0.3, 1.0, 0.0, False), 5.0)
    light = k.mul(k.add(net(1.5, 0.35), k.mul(net(2.3, 0.5), 0.6)), i["Light Lines"], label="Light lines")

    # drops: only some cells hold one; each is a flat dome
    def drops(size, share, offset):
        at = k.vmath('ADD', v, offset)
        c = k.voronoi(at, k.math('DIVIDE', 0.45, size), randomness=0.85, label="Drops")
        pick, big, _ = k.separate(c.outputs['Color'])
        r = k.mul(k.remap(big, 0.0, 1.0, 0.22, 0.52, False), k.math('LESS_THAN', pick, k.mul(i["Drops"], share)))
        edge = k.math('DIVIDE', c.outputs['Distance'], k.max(r, 0.001))
        dome = k.math('SQRT', k.max(k.invert(k.mul(edge, edge)), 0.0))
        return k.mul(k.mul(dome, r), k.mul(size, 1.1))
    drop = k.max(drops(i["Drop Size"], 0.8, (0, 0, 0)), drops(k.mul(i["Drop Size"], 0.65), 1.0, (9.4, 3.7, 2.6)))
    drop = k.max(drop, drops(k.mul(i["Drop Size"], 0.35), 1.2, (5.2, 1.3, 8.1)), label="Drops")
    wet = k.remap(drop, 0.0, 0.002)

    deep = k.mul(i["Depth"], k.remap(sea, 0.2, 0.75, 1.0, 0.75), label="Depth")
    col = k.mix_col(deep, i["Color A"], i["Color B"], label="Clear / deep")
    col = k.mix_col(foam, col, i["Color C"], label="Foam")
    rough = k.mix(foam, k.mul(i["Roughness"], k.mix(i["Drops"], 1.0, k.invert(wet))), 0.75)
    rough = k.add(rough, k.mul(k.sub(froth, 0.5), k.mul(i["Detail"], 0.03)))
    h = k.add(k.mul(sea, k.mul(i["Waves"], 0.42)), k.mul(ripple, k.mul(i["Ripples"], 0.08)))
    h = k.add(k.add(h, k.mul(k.mul(froth, foam), 0.02)), drop)
    _finish(k, i, o, col, rough, h, k.add(k.mul(i["Waves"], 0.21), k.mul(i["Ripples"], 0.04)), k.add(k.mul(i["Waves"], 0.08), 0.01),
            transmission=k.mul(k.invert(deep), k.invert(foam)), ior=i["IOR"],
            glow=light, glow_color=i["Color C"])


# ------------------------------------------------------------------ fog: a volume, not a surface

VOLUME_OUT = [("Density", F), ("Volume Color", C), ("Anisotropy", F), ("Light", F)]


def build_fog(k):
    i, o, p, v = _begin(k, _common(1.0, 0.0) + [
        ("Color A", C, (0.85, 0.9, 0.95, 1), "Fog"), ("Color B", C, (0.45, 0.55, 0.65, 1), "Second colour, in the thin parts"),
        SPEED,
        ("Density", F, 1.0, 0.0, 50.0, "How thick the fog is. Use more on small objects and less on large ones"),
        ("Patches", F, 0.5, 0.0, 1.0, "0 is even haze, 1 is separate puffs"),
        ("Swirl", F, 0.3, 0.0, 1.0, "Curls the fog like smoke"),
        ("Settle", F, 0.0, 0.0, 1.0, "Keeps the fog near the bottom of the object"),
        ("Soft Edges", F, 0.5, 0.0, 1.0, "Hides the shape of the object that holds the fog"),
        ("Round", F, 0.0, 0.0, 1.0, "Gathers the fog into a ball or cloud"),
        ("Glow", F, 0.0, 0.0, 10.0, "Makes the fog shine by itself"),
        ("Light Beams", F, 0.2, 0.0, 0.95, "How strongly light streams towards the camera"),
    ], VOLUME_OUT)
    t = _time(k, i)
    octaves = k.add(k.mul(i["Detail"], 7.0), 1.0)
    drift = k.vmath('ADD', v, k.combine(k.mul(t, 0.15), k.mul(t, 0.05), k.mul(t, -0.04)))
    curl = k.vmath('SUBTRACT', k.noise(drift, 1.1, 2.0, color=True, w=k.mul(t, 0.15), label="Swirl"), (0.5, 0.5, 0.5))
    q = k.vmath('ADD', drift, k.vmath('SCALE', curl, k.mul(i["Swirl"], 2.2)))
    tilt = k.node("VectorRotate", "Tilted, or the noise grid shows as a cube", rotation_type='EULER_XYZ')
    k.put(tilt.inputs['Vector'], q)
    k.put(tilt.inputs['Rotation'], (0.62, 0.81, 0.37))
    puff = k.noise(tilt.outputs[0], 2.0, octaves, 0.58, w=k.add(k.mul(t, 0.12), 0.37), label="Puffs")

    # 0 in the middle of the object's box, 1 at its faces
    box = k.vmath('SCALE', k.vmath('SUBTRACT', k.node("TexCoord").outputs['Generated'], (0.5, 0.5, 0.5)), 2.0, "Place in the object")
    ax, ay, az = k.separate(k.vmath('ABSOLUTE', box))
    _, _, height = k.separate(box)
    side = k.add(k.mul(i["Soft Edges"], 0.94), 0.01)        # never 0: EEVEE would lose the fog
    fade = None
    for a in (ax, ay, az):
        part = k.remap(a, k.invert(side), 1.0, 1.0, k.invert(k.remap(i["Soft Edges"], 0.0, 0.05)))
        fade = part if fade is None else k.mul(fade, part)
    ball = k.sub(1.0, k.vmath('LENGTH', box), label="Ball")
    low = k.math('POWER', k.math('MULTIPLY_ADD', height, -0.5, 0.5, clamp=True), k.mul(i["Settle"], 7.0), label="Settled")

    split = k.math('POWER', i["Patches"], 0.35)
    cut = k.remap(split, 0.0, 1.0, -0.4, 0.48, False)
    level = k.add(puff, k.mul(k.mul(k.sub(ball, 0.42), 1.0), i["Round"]))
    amount = k.remap(level, cut, k.add(cut, k.remap(split, 0.0, 1.0, 0.75, 0.16, False)), label="Fog amount")
    amount = k.mul(k.mul(amount, low), fade)
    col = k.mix_col(k.remap(amount, 0.05, 0.8), i["Color B"], i["Color A"], label="Fog colours")
    density = k.mul(amount, i["Density"], label="Density")
    k.put(o["Density"], density)
    k.put(o["Volume Color"], col)
    k.put(o["Anisotropy"], i["Light Beams"])
    k.put(o["Light"], k.mul(density, i["Glow"]))
    _finish(k, i, o, col, i["Roughness"], puff, 0.5, 0.2)


# ------------------------------------------------------------------ motion design: glass cards, soft gradients, broadcast

def build_motion(k):
    i, o, p, v = _begin(k, _common(0.05, 0.5) + [
        ("Color A", C, (0.1, 0.3, 1, 1), "First colour"), ("Color B", C, (0.6, 0.2, 1, 1), "Second colour"),
        ("Color C", C, (1, 0.4, 0.5, 1), "Third colour"), ("Color D", C, (1, 1, 1, 1), "Edge light and light sweep"),
        SPEED,
        ("Gradient Size", F, 1.0, 0.05, 20.0, "Distance between the colours"),
        ("Flow", F, 0.4, 0.0, 1.0, "0 is a straight gradient, 1 is liquid"),
        ("Tint", F, 1.0, 0.0, 1.0, "0 is clear glass, 1 has the full colours"),
        ("Milky", F, 0.0, 0.0, 1.0, "Soft and solid instead of see-through"),
        ("Frost", F, 0.0, 0.0, 1.0, "Blurs what is behind the glass"),
        ("Inner Light", F, 0.0, 0.0, 5.0, "The colours shine by themselves"),
        ("Edge Light", F, 0.2, 0.0, 5.0, "Bright rim"), ("Edge Width", F, 0.4, 0.0, 1.0, "Width of the bright rim"),
        ("Sweep", F, 0.0, 0.0, 10.0, "Band of light that travels over the glass"),
        ("Sweep Position", F, 0.5, 0.0, 1.0, "Where the band is. Keyframe this, or use Speed"),
        ("Sweep Width", F, 0.15, 0.01, 1.0, "Width of the band"),
        ("Rainbow", F, 0.0, 0.0, 1.0, "Soap-bubble colours in the reflections"),
        ("Ribs", F, 0.0, 0.0, 1.0, "Fluted glass: grooves side by side along X"), ("Rib Size", F, 0.12, 0.005, 2.0, "Width of one groove"),
        ("Lines", F, 0.0, 0.0, 1.0, "Fine screen lines, stacked along Z"), ("Dots", F, 0.0, 0.0, 1.0, "Fine printed dots on X and Z"), ("Line Size", F, 0.03, 0.002, 1.0, "Distance between lines or dots"),
        ("Speckles", F, 0.0, 0.0, 1.0, "Tiny bright grains, as in soft moulded plastic"),
        ("Coat", F, 0.5, 0.0, 1.0, "Extra clear reflective layer"), ("IOR", F, 1.45, 1.0, 2.5, "Index of refraction"),
    ])
    t = _time(k, i)
    x, y, z = k.separate(p)
    # the colours run A, B, C, B, A ... so a moving gradient never jumps
    flow = k.noise(v, 0.7, k.mul(i["Detail"], 4.0), 0.35, 0.9, w=k.mul(t, 0.15), label="Flow")
    place = k.math('DIVIDE', k.add(k.mul(x, 0.32), k.add(k.mul(z, 0.36), k.mul(y, 0.12))), i["Gradient Size"])
    place = k.add(k.add(place, 0.5), k.mul(k.sub(flow, 0.5), k.mul(i["Flow"], 3.2)))
    place = k.math('PINGPONG', k.add(place, k.mul(t, 0.1)), 1.0, label="Place in the gradient")
    grad = k.mix_col(k.remap(place, 0.05, 0.5), i["Color A"], i["Color B"])
    grad = k.mix_col(k.remap(place, 0.5, 0.95), grad, i["Color C"], label="Gradient")
    col = k.mix_col(i["Tint"], (1, 1, 1, 1), grad, label="Tint")

    view = k.node("LayerWeight", "Viewing angle")
    k.put(view.inputs['Blend'], 0.5)
    rim = k.math('POWER', view.outputs['Facing'], k.remap(i["Edge Width"], 0.0, 1.0, 9.0, 1.2, False), label="Rim")
    along = k.add(k.mul(x, 0.3), k.mul(z, 0.12))
    band = k.math('FRACT', k.sub(k.add(along, 1.0), k.add(i["Sweep Position"], k.mul(t, 0.25))))
    band = k.math('ABSOLUTE', k.sub(band, 0.5))
    wide = k.mul(i["Sweep Width"], 0.3)
    sweep = k.add(k.remap(band, 0.0, wide, 1.0, 0.0), k.mul(k.remap(k.math('ABSOLUTE', k.sub(band, k.mul(wide, 1.5))), 0.0, k.mul(wide, 0.18), 1.0, 0.0), 0.5))
    line = k.math('PINGPONG', k.math('DIVIDE', z, i["Line Size"]), 0.5)
    line = k.mul(k.remap(line, 0.2, 0.3), i["Lines"], label="Lines")

    cell = [k.sub(k.math('FRACT', k.math('DIVIDE', a, i["Line Size"])), 0.5) for a in (x, z)]
    dot = k.math('SQRT', k.add(k.mul(cell[0], cell[0]), k.mul(cell[1], cell[1])))
    dot = k.mul(k.remap(dot, 0.24, 0.32, 1.0, 0.0), i["Dots"], label="Dots")
    speck = k.voronoi(v, 24.0, label="Speckles")
    lucky, size, _ = k.separate(speck.outputs['Color'])
    speck = k.mul(k.remap(speck.outputs['Distance'], k.mul(size, 0.2), k.add(k.mul(size, 0.2), 0.08), 1.0, 0.0),
                  k.mul(k.math('LESS_THAN', lucky, 0.4), i["Speckles"]), label="Speckle mask")

    shine = k.add(k.mul(rim, i["Edge Light"]), k.mul(sweep, i["Sweep"]), label="White light")
    shine = k.mul(shine, k.invert(k.mul(line, 0.5)))
    inner = k.mul(i["Inner Light"], k.invert(k.mul(line, 0.6)))
    total = k.add(inner, shine, label="All light")
    glow = k.mix_col(k.math('DIVIDE', shine, k.max(total, 0.0001)), col, i["Color D"], label="Light colour")
    col = k.mix_col(k.mul(line, 0.45), col, (0.1, 0.1, 0.1, 1), 'MULTIPLY', "Lines")
    col = k.mix_col(k.mul(speck, 0.9), col, (1, 1, 1, 1), label="Speckles")
    col = k.mix_col(k.mul(dot, 0.7), col, i["Color D"], label="Dots")

    grain = k.noise(v, 80.0, 2.0, label="Frost grain")
    groove = k.math('PINGPONG', k.math('DIVIDE', x, i["Rib Size"]), 0.5)
    groove = k.math('SQRT', k.max(k.sub(0.25, k.mul(k.sub(0.5, groove), k.sub(0.5, groove))), 0.0), label="Round groove")
    rough = k.add(k.add(i["Roughness"], k.mul(i["Frost"], 0.55)), k.mul(k.sub(k.noise(v, 6.0, 5.0, 0.7, label="Uneven polish"), 0.5), k.mul(i["Detail"], 0.25)))
    h = k.add(k.mul(groove, k.mul(i["Rib Size"], i["Ribs"])), k.mul(grain, k.mul(i["Frost"], 0.001)))
    half = k.mul(k.mul(i["Rib Size"], i["Ribs"]), 0.25)
    film = k.mul(i["Rainbow"], k.remap(flow, 0.25, 0.75, 260.0, 620.0, False), label="Film thickness")
    _finish(k, i, o, col, rough, h, half, k.add(half, 0.001), transmission=k.invert(k.max(i["Milky"], k.mul(dot, 0.7))), coat=i["Coat"], ior=i["IOR"],
            glow=total, glow_color=glow, film=film)


def build_matcap(k):
    """Paint a virtual studio on the view-space normal, independent of scene lights."""
    i, o, _, v = _begin(k, _common(.45, .2) + [
        ("Color A", C, (.55, .22, .11, 1), "Body colour"),
        ("Color B", C, (.08, .02, .01, 1), "Shadow colour"),
        ("Color C", C, (1, .85, .6, 1), "Softbox and rim colour"),
        ("Highlight", F, .4, 0, 1, "Brightness of the softbox at the top left"),
        ("Rim", F, .3, 0, 1, "Light around the silhouette"),
        ("Horizon", F, 0, 0, 1, "Reflect a dark horizon and a bright strip of sky"),
        ("Brightness", F, 1, 0, 4, "Strength of the painted lighting"),
    ])
    grain = k.noise(v, 48, 3, label="Surface grain")
    height = k.mul(k.sub(grain, .5), k.mul(.003, i["Detail"]))
    normal = k.bump(height, i["Bump"], k.math('DIVIDE', 1, i["Scale"]))
    view = k.node("VectorTransform", "View normal", vector_type='NORMAL', convert_from='WORLD', convert_to='CAMERA')
    k.put(view.inputs[0], normal)
    x, y, _ = k.separate(view.outputs[0])
    incoming = k.node("NewGeometry").outputs["Incoming"]
    facing = k.math('ABSOLUTE', k.vmath('DOT_PRODUCT', normal, incoming))
    key = k.add(k.add(k.mul(x, -.48), k.mul(y, .71)), k.mul(facing, .51))
    body = k.mix_col(k.remap(key, -.55, .95), i["Color B"], i["Color A"], label="Wrapped light")

    # Slightly tilted horizon with a narrow bright lip and a softer floor reflection.
    h = k.add(y, k.mul(x, .12))
    sky = k.remap(h, -.08, .04)
    floor = k.remap(h, -.85, -.16, .85, 0)
    reflected = k.mix_col(k.max(sky, floor), i["Color B"], i["Color A"])
    strip = k.remap(k.math('ABSOLUTE', k.sub(h, .1)), .025, .21, 1, 0)
    reflected = k.mix_col(strip, reflected, i["Color C"], label="Studio horizon")
    body = k.mix_col(i["Horizon"], body, reflected)
    half = k.add(k.add(k.mul(x, -.32), k.mul(y, .46)), k.mul(facing, .828))
    width = k.mix(i["Roughness"], .984, .65)
    spot = k.mul(i["Highlight"], k.remap(half, width, 1), label="Softbox")
    edge = k.mul(i["Rim"], k.remap(facing, .05, .62, 1, 0), label="Rim")
    paint = k.mix_col(k.max(spot, edge), body, i["Color C"])
    light = k.mul(i["Brightness"], k.add(1, k.mul(height, 85)))
    # The emission path carries the look even in an unlit render. A small
    # diffuse component lets the material pick up contact shadows and wear.
    base = k.vmath('SCALE', paint, .045)
    _finish(k, i, o, base, i["Roughness"], height, 0, .0015, ior=1.0, glow=light, glow_color=paint)


# ------------------------------------------------------------------ toon

def build_toon(k):
    """Flat cartoon shading. In EEVEE it follows the lights in the scene; Cycles cannot hand lighting
    to a shader, so there (or with Scene Lights at 0) Light Side and Light Height place one lamp."""
    i, o, p, v = _begin(k, _common(.5, 0.0) + [
        ("Color A", C, (.9, .25, .08, 1), "Lit colour"), ("Color B", C, (.35, .05, .08, 1), "Shadow colour"),
        ("Color C", C, (1, .9, .75, 1), "Highlight and rim light"), ("Color D", C, (.01, .01, .015, 1), "Ink: dots and hatching"),
        ("Steps", F, 1.0, 1.0, 6.0, "Number of shadow steps. 1 is classic anime"),
        ("Shadow Size", F, .5, 0.0, 1.0, "How far the shadow reaches"),
        ("Softness", F, .03, 0.0, 1.0, "Hard or soft border between the steps"),
        ("Highlight", F, .35, 0.0, 1.0, "Size of the shiny spot"),
        ("Rim", F, .2, 0.0, 1.0, "Light line around the silhouette"),
        ("Halftone", F, 0.0, 0.0, 1.0, "Comic-book dots in the shadows"),
        ("Hatching", F, 0.0, 0.0, 1.0, "Pen strokes in the shadows"),
        ("Dot Size", F, .06, .005, 1.0, "Distance between dots or strokes"),
        ("Scene Lights", F, 1.0, 0.0, 1.0, "1 follows the lights of the scene (EEVEE). 0 uses the two sliders below"),
        ("Light Side", F, -62.0, -180.0, 180.0, "Direction of the built-in light, in degrees around the object"),
        ("Light Height", F, 38.0, -90.0, 90.0, "Height of the built-in light, in degrees"),
        ("Brightness", F, 1.0, 0.0, 4.0, "Strength of the painted colours"),
    ])
    wobble = k.noise(v, 3.0, k.mul(i["Detail"], 6.0), .6, label="Hand-drawn edge")
    normal = k.node("NewGeometry").outputs['Normal']
    rad = 0.017453293
    side, up = k.sub(k.mul(i["Light Side"], rad), 1.5707963), k.mul(i["Light Height"], rad)
    flat = k.math('COSINE', up)
    lamp = k.combine(k.mul(k.math('COSINE', side), flat), k.mul(k.math('SINE', side), flat), k.math('SINE', up))
    painted = k.add(k.mul(k.vmath('DOT_PRODUCT', normal, lamp), .5), .5, label="Built-in light")

    def seen(closure, label):
        n = k.node("ShaderToRGB", label)
        k.tree.links.new(closure.outputs[0], n.inputs[0])
        s = k.node("SeparateXYZ")
        s.inputs[0].default_value = (1, 1, 1)       # Cycles skips the node above and reads this instead
        k.put(s.inputs[0], n.outputs[0])
        return k.max(s.outputs[0], s.outputs[1])
    diffuse, black = k.node("BsdfDiffuse"), k.node("Emission", "Black: only EEVEE sees it")
    diffuse.inputs['Color'].default_value = (1, 1, 1, 1)
    black.inputs['Strength'].default_value = 0.0
    eevee = k.math('LESS_THAN', seen(black, "Is this EEVEE?"), .5)
    # squeezed to 0-1 so lamps of any strength give a usable range
    bright = seen(diffuse, "Scene light")
    real = k.math('DIVIDE', bright, k.add(bright, .09), label="Any brightness to 0-1")
    scene = k.mul(eevee, i["Scene Lights"], label="Use the scene's lamps?")
    light = k.mix(scene, painted, real, "Light")
    light = k.add(light, k.mul(k.sub(wobble, .5), k.mul(i["Detail"], .12)))

    steps = k.math('ROUND', i["Steps"])
    top = k.remap(i["Shadow Size"], 0.0, 1.0, .02, 1.0, False)
    place = k.mul(k.math('DIVIDE', light, top), steps)
    whole = k.math('FLOOR', place)
    soft = k.add(k.mul(i["Softness"], .5), .004)
    edge = k.remap(k.math('FRACT', place), k.sub(1.0, k.mul(soft, 2.0)), 1.0, label="Border")
    level = k.math('DIVIDE', k.add(whole, edge), steps)
    level = k.math('MINIMUM', k.max(level, 0.0), 1.0, label="Shadow steps")
    shade = k.invert(level)
    col = k.mix_col(level, i["Color B"], i["Color A"], label="Lit / shadow")

    x, y = _plane(k, i, p)
    a, b = k.math('DIVIDE', k.add(x, y), i["Dot Size"]), k.math('DIVIDE', k.sub(x, y), i["Dot Size"])
    ca, cb = k.sub(k.math('FRACT', a), .5), k.sub(k.math('FRACT', b), .5)
    dark = k.remap(k.math('DIVIDE', light, top), 0.0, 1.15, 1.0, 0.0, False, "Darkness")
    dot = k.math('SQRT', k.add(k.mul(ca, ca), k.mul(cb, cb)))
    radius = k.mul(dark, .62)
    dot = k.mul(k.remap(dot, radius, k.add(radius, .06), 1.0, 0.0), k.math('GREATER_THAN', dark, .05))
    stroke = k.math('ABSOLUTE', k.sub(k.math('FRACT', k.add(a, k.mul(wobble, .8))), .5))
    cross = k.math('ABSOLUTE', k.sub(k.math('FRACT', k.add(b, k.mul(wobble, .8))), .5))
    wide = k.mul(dark, .3)
    stroke = k.remap(stroke, wide, k.add(wide, .06), 1.0, 0.0)
    cross = k.mul(k.remap(cross, wide, k.add(wide, .06), 1.0, 0.0), k.remap(dark, .55, .6))
    pen = k.mul(k.max(stroke, cross), k.math('GREATER_THAN', dark, .12), label="Hatching")
    ink = k.max(k.mul(dot, i["Halftone"]), k.mul(pen, i["Hatching"]), label="Ink")
    col = k.mix_col(ink, col, i["Color D"], label="Ink")

    incoming = k.node("NewGeometry").outputs['Incoming']
    half = k.vmath('DOT_PRODUCT', normal, k.vmath('NORMALIZE', k.vmath('ADD', lamp, incoming)))
    size = k.remap(i["Highlight"], 0.0, 1.0, 1.0, .95, False)
    spot = k.remap(half, size, k.add(size, k.add(k.mul(soft, .1), .001)))
    # the same spot from the scene's lamps: gloss against matte does not depend on how strong a lamp is.
    # The border is the GGX formula at the angle "size", for roughness .5
    gloss = k.node("BsdfGlossy")
    gloss.inputs['Color'].default_value = (1, 1, 1, 1)
    gloss.inputs['Roughness'].default_value = .5
    ratio = k.math('DIVIDE', seen(gloss, "Scene highlight"), k.add(bright, .0001))
    border = k.math('DIVIDE', .015625, k.math('POWER', k.sub(1.0, k.mul(k.mul(size, size), .9375)), 2.0))
    shiny = k.remap(ratio, border, k.mul(border, k.add(1.04, k.mul(soft, 2.0))))
    spot = k.mix(scene, spot, k.mul(shiny, k.math('GREATER_THAN', light, k.mul(top, .5))), "Highlight from")
    spot = k.mul(spot, k.math('GREATER_THAN', i["Highlight"], .001), label="Highlight")
    facing = k.math('ABSOLUTE', k.vmath('DOT_PRODUCT', normal, incoming))
    line = k.mul(i["Rim"], .7)
    rim = k.remap(facing, line, k.add(line, k.add(k.mul(soft, .4), .01)), 1.0, 0.0)
    rim = k.mul(k.mul(rim, k.invert(k.mul(shade, .8))), k.math('GREATER_THAN', i["Rim"], .001), label="Rim")
    col = k.mix_col(k.max(spot, rim), col, i["Color C"], label="Light spots")
    _finish(k, i, o, (0, 0, 0, 1), 1.0, 0.0, 0.0, .001, ior=1.0, glow=i["Brightness"], glow_color=col)


# ------------------------------------------------------------------ effects: a node after weathering, only where it is used

EFFECT_MAIN = ("Thin Film", "Film Thickness", "Film Variation", "Film Scale")
EFFECT_LIGHT = ("Caustics", "Caustics Color", "Caustics Scale", "Caustics Speed", "Rainbow Edges", "Only Facing Up")


def build_effects(k):
    i, o = _io(k, [(n, t) + ((0.0, 0.0, 1000.0) if t == F else ()) for n, t in SURFACE] + [
        ("Seed", F, 0.0, 0.0, 10000.0),
        ("Thin Film", F, 0.0, 0.0, 1.0, "Rainbow colours of oil, soap and heated metal"),
        ("Film Thickness", F, 420.0, 100.0, 1200.0, "In nanometres. Changes which colours appear"),
        ("Film Variation", F, .35, 0.0, 1.0, "Uneven film, so the colours swirl"),
        ("Film Scale", F, 1.0, .05, 50.0, "Size of the swirls: higher is finer"),
        ("Caustics", F, 0.0, 0.0, 20.0, "Dancing net of light, as if sunlight comes through water"),
        ("Caustics Color", C, (.85, .97, 1, 1), "Colour of the light"),
        ("Caustics Scale", F, 1.0, .05, 50.0, "Size of the net: higher is finer. It runs on from object to object"),
        ("Caustics Speed", F, .5, 0.0, 10.0, "Moves by itself while the animation plays. 0 stands still"),
        ("Rainbow Edges", F, .4, 0.0, 1.0, "Splits the light into colours at its edges"),
        ("Only Facing Up", F, 0.0, 0.0, 1.0, "1 lights floors and tops only"),
    ], SURFACE + [("Film IOR", F)])
    # --- film. Real interference in the reflections; metals also get it in their colour, because
    # Blender 4.2 has no film on metal
    where = k.group(get_group('COORDS'), Scale=i["Film Scale"], Seed=i["Seed"]).outputs["Seeded"]
    swirl = k.noise(where, 1.4, 3.0, .5, 1.6, label="Film swirls")
    thick = k.mul(i["Film Thickness"], k.add(1.0, k.mul(k.sub(swirl, .5), k.mul(i["Film Variation"], 2.4))), label="Film thickness")
    on = k.math('GREATER_THAN', i["Thin Film"], .001)
    facing = k.math('ABSOLUTE', k.vmath('DOT_PRODUCT', i["Normal"], k.node("NewGeometry").outputs['Incoming']))
    # light bends inside the film (IOR 1.4) before it bounces back
    path = k.math('SQRT', k.sub(1.0, k.mul(k.sub(1.0, k.mul(facing, facing)), .51)))
    path = k.mul(k.mul(thick, path), 2.8 * 6.2831853, label="Path in the film")
    waves = [k.add(k.mul(k.math('COSINE', k.math('DIVIDE', path, nm)), .5), .5) for nm in (630.0, 532.0, 465.0)]
    tint = k.vmath('ADD', k.vmath('SCALE', k.combine(*waves), 1.25), (.12, .12, .12), "Film colours")
    metal = k.vmath('MULTIPLY', k.vmath('ADD', k.vmath('SCALE', i["Base Color"], .55), (.4, .4, .4)), tint)
    k.put(o["Base Color"], k.mix_col(k.mul(i["Thin Film"], i["Metallic"]), i["Base Color"], metal, label="Film on metal"))
    k.put(o["Film"], k.mix(on, i["Film"], thick))
    k.put(o["Film IOR"], k.mix(on, 1.33, k.remap(i["Thin Film"], 0.0, 1.0, 1.0, 1.9, False)))

    # --- light net, in world space
    t = k.mul(k.group(get_group('TIME')).outputs["Seconds"], i["Caustics Speed"], label="Movement")
    geo = k.node("NewGeometry")
    at = k.vmath('SCALE', geo.outputs['Position'], i["Caustics Scale"])
    bent = k.noise(at, 1.3, 2.0, color=True, w=k.mul(t, .5), label="Bent by waves")
    at = k.vmath('ADD', at, k.vmath('SCALE', bent, .75))

    def net(vec, scale, speed):
        c = k.node("TexVoronoi", "Light net", feature='DISTANCE_TO_EDGE', voronoi_dimensions='4D')
        for name, x in (("Vector", vec), ("Scale", scale), ("W", k.mul(t, speed))):
            k.put(c.inputs[name], x)
        return k.math('POWER', k.remap(c.outputs['Distance'], 0.0, .42, 1.0, 0.0, False), 8.0)
    split = []
    for n in (-1.0, 0.0, 1.0):
        shift = k.mul(i["Rainbow Edges"], n * .03)
        vec = k.vmath('ADD', at, k.combine(shift, shift, shift))
        split.append(k.add(k.mul(net(vec, 1.3, .5), 2.6), k.mul(net(vec, 2.0, .7), 1.3)))
    _, _, up = k.separate(geo.outputs['Normal'])
    power = k.mul(i["Caustics"], k.mix(i["Only Facing Up"], 1.0, k.remap(up, .1, .7)), label="Where light falls")
    light = k.vmath('MULTIPLY', k.combine(*split), i["Caustics Color"], "Light net")
    # light shows the colour of what it falls on
    light = k.vmath('MULTIPLY', light, k.vmath('ADD', k.vmath('SCALE', i["Base Color"], .85), (.15, .15, .15)))
    light = k.vmath('SCALE', light, power)
    glow = k.vmath('SCALE', i["Glow Color"], i["Glow"])
    total = k.vmath('ADD', glow, light, "All light")
    some = k.math('GREATER_THAN', i["Caustics"], 0.0)
    k.put(o["Glow"], k.mix(some, i["Glow"], 1.0))
    k.put(o["Glow Color"], k.mix_col(some, i["Glow Color"], total, label="Light colour"))
    for name in ("Metallic", "Roughness", "Transmission", "Coat", "IOR", "Normal"):
        k.put(o[name], i[name])


GROUPS = {
    'COORDS': ("Coordinates", build_coords),
    'PLANE': ("Flat Coordinates", build_plane),
    'MIX': ("Layer Mix", build_mix),
    'WEATHER': ("Weathering", build_weathering),
    'METAL': ("Metal", build_metal),
    'WOOD': ("Wood", build_wood),
    'ROCK': ("Rock", build_rock),
    'GLASS': ("Glass", build_glass),
    'CAMO': ("Camo", build_camo),
    'PAINT': ("Paint", build_paint),
    'CONCRETE': ("Concrete", build_concrete),
    'TILES': ("Tiles & Brick", build_tiles),
    'FABRIC': ("Fabric", build_fabric),
    'LEATHER': ("Leather", build_leather),
    'PLASTIC': ("Plastic", build_plastic),
    'TIME': ("Time", build_time),
    'MOTION': ("Motion Design", build_motion),
    'ICE': ("Ice", build_ice),
    'WATER': ("Water", build_water),
    'FOG': ("Fog", build_fog),
    'MATCAP': ("Matcap", build_matcap),
    'TOON': ("Toon", build_toon),
    'EFFECTS': ("Effects", build_effects),
    'DIRECTION': ("Push Direction", build_direction),
}
CATEGORIES = {
    'METAL': "Metals", 'WOOD': "Wood", 'ROCK': "Rock", 'GLASS': "Glass",
    'MOTION': "Motion Design", 'ICE': "Ice", 'WATER': "Water", 'FOG': "Fog & Smoke", 'CAMO': "Camo",
    'PAINT': "Paint", 'CONCRETE': "Concrete", 'TILES': "Tiles & Brick", 'FABRIC': "Fabric",
    'LEATHER': "Leather", 'PLASTIC': "Plastic & Rubber", 'MATCAP': "Matcaps", 'TOON': "Toon",
}
GENERATORS = tuple(CATEGORIES)
VOLUMES = {'FOG'}                       # fill the object instead of covering it: no layers, wear or baking
CLEAR = {'GLASS', 'MOTION', 'ICE', 'WATER'}     # EEVEE needs raytracing for these
UNUSED = {'FOG': ("Roughness", "Use UV", "Bump", "Displacement"), 'TOON': ("Roughness", "Bump", "Displacement")}       # standard sliders that do nothing here
LAYERED = 'LAYERED'                     # browser category for presets that stack materials
EFFECTS = 'EFFECTS'                     # ... and for presets with a film or caustics
CATEGORIES[LAYERED] = "Layered"
CATEGORIES[EFFECTS] = "Film & Caustics"
MAX_LAYERS = 3
