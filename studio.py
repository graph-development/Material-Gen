"""Renders a material thumbnail in a temporary scene, then removes every trace of it."""

import math

import bpy

from . import material

SIZE = 256
COLLECTIONS = ("scenes", "objects", "meshes", "lights", "cameras", "worlds", "materials")

# outline of the sample object, spun around Z: foot, neck, ball with a groove, flat crown
PROFILE = [(0, -1.0), (0.78, -1.0), (0.8, -0.98), (0.8, -0.86), (0.78, -0.84), (0.5, -0.84)]


def _profile():
    pts = list(PROFILE)
    for d in range(-56, 67, 2):
        a = math.radians(d)
        r = 1.0 if not -10 <= d <= 2 else 0.93
        pts.append((r * math.cos(a), r * math.sin(a) + 0.1))
    top = pts[-1]
    return pts + [(top[0] - 0.02, top[1] + 0.015), (top[0] - 0.08, top[1] + 0.015),
                  (top[0] - 0.1, top[1] - 0.05), (0, top[1] - 0.05)]


def _lathe(name, steps=96):
    pts = _profile()
    n = len(pts)
    verts, faces, uvs = [], [], []
    for s in range(steps):
        a = 2 * math.pi * s / steps
        verts += [(r * math.cos(a), r * math.sin(a), z) for r, z in pts]
    for s in range(steps):
        t = (s + 1) % steps
        for j in range(n - 1):
            quad = [(s, j), (t, j), (t, j + 1), (s, j + 1)]
            if pts[j][0] == 0:
                quad.pop(1)
            elif pts[j + 1][0] == 0:
                quad.pop(2)
            faces.append([a * n + b for a, b in quad])
            uvs += [((s + (a != s)) / steps * 3, b / (n - 1)) for a, b in quad]
    me = bpy.data.meshes.new(name)
    me.from_pydata(verts, [], faces)
    layer = me.uv_layers.new()
    layer.data.foreach_set("uv", [x for uv in uvs for x in uv])
    me.shade_smooth()
    me.set_sharp_from_angle(angle=math.radians(32))
    return me


def _look_at(obj, target):
    from mathutils import Vector
    obj.rotation_euler = (Vector(target) - obj.location).to_track_quat('-Z', 'Y').to_euler()


def _world(scene):
    w = scene.world = bpy.data.worlds.new("MG Studio")
    if w.node_tree is None:
        w.use_nodes = True
    t = w.node_tree
    t.nodes.clear()
    tc = t.nodes.new('ShaderNodeTexCoord')
    sep = t.nodes.new('ShaderNodeSeparateXYZ')
    ramp = t.nodes.new('ShaderNodeValToRGB')
    bg = t.nodes.new('ShaderNodeBackground')
    out = t.nodes.new('ShaderNodeOutputWorld')
    el = ramp.color_ramp.elements
    el[0].position, el[0].color = 0.0, (0.03, 0.03, 0.033, 1)
    el[1].position, el[1].color = 1.0, (0.9, 0.92, 0.95, 1)
    e = el.new(0.3)
    e.color = (0.5, 0.5, 0.5, 1)
    t.links.new(tc.outputs['Generated'], sep.inputs[0])
    t.links.new(sep.outputs['Z'], ramp.inputs[0])
    t.links.new(ramp.outputs[0], bg.inputs['Color'])
    t.links.new(bg.outputs[0], out.inputs['Surface'])


def _backdrop(scene):
    me = bpy.data.meshes.new("MG Backdrop")
    prof = [(-6.0, -1.0), (2.2, -1.0)]
    prof += [(2.2 + 1.5 * math.sin(a), 0.5 - 1.5 * math.cos(a)) for a in (math.radians(d) for d in range(10, 91, 10))]
    prof += [(3.7, 9.0)]
    verts = [(x, y, z) for y, z in prof for x in (-12, 12)]
    me.from_pydata(verts, [], [(2 * j, 2 * j + 1, 2 * j + 3, 2 * j + 2) for j in range(len(prof) - 1)])
    me.shade_smooth()
    mat = bpy.data.materials.new("MG Backdrop")
    if mat.node_tree is None:
        mat.use_nodes = True
    bsdf = next(n for n in mat.node_tree.nodes if n.type == 'BSDF_PRINCIPLED')
    bsdf.inputs['Base Color'].default_value = (0.09, 0.09, 0.095, 1)
    bsdf.inputs['Roughness'].default_value = 0.7
    # fine grid so refraction in glass is visible
    chk = mat.node_tree.nodes.new('ShaderNodeTexChecker')
    tc = mat.node_tree.nodes.new('ShaderNodeTexCoord')
    chk.inputs['Scale'].default_value = 2.5
    chk.inputs['Color1'].default_value = (0.03, 0.03, 0.032, 1)
    chk.inputs['Color2'].default_value = (0.042, 0.042, 0.045, 1)
    mat.node_tree.links.new(tc.outputs['Object'], chk.inputs['Vector'])
    mat.node_tree.links.new(chk.outputs[0], bsdf.inputs['Base Color'])
    me.materials.append(mat)
    ob = bpy.data.objects.new("MG Backdrop", me)
    ob.location.z = -0.003
    scene.collection.objects.link(ob)


def render(mat, filepath, samples=48):
    """Render mat to a PNG. Uses Cycles on the CPU so it looks the same on every machine."""
    before = {c: set(getattr(bpy.data, c)) for c in COLLECTIONS}
    try:
        sc = bpy.data.scenes.new("MG Studio")
        ob = bpy.data.objects.new("MG Sample", _lathe("MG Sample"))
        ob.data.materials.append(mat)
        sc.collection.objects.link(ob)
        _backdrop(sc)
        _world(sc)
        for loc, size, power in (((-3.2, -3.0, 3.6), 2.6, 210), ((3.6, -1.2, 2.2), 1.6, 80), ((0.5, 2.4, 4.2), 2.5, 110)):
            li = bpy.data.lights.new("MG Light", 'AREA')
            li.size, li.energy = size, power
            lo = bpy.data.objects.new("MG Light", li)
            lo.location = loc
            _look_at(lo, (0, 0, 0))
            sc.collection.objects.link(lo)
        cam = bpy.data.objects.new("MG Camera", bpy.data.cameras.new("MG Camera"))
        cam.data.lens = 92
        cam.location = (0, -6.3, 2.6)
        _look_at(cam, (0, 0, -0.03))
        sc.collection.objects.link(cam)
        sc.camera = cam

        r = sc.render
        r.engine = 'CYCLES'
        r.resolution_x = r.resolution_y = SIZE
        r.resolution_percentage = 100
        r.filepath = filepath
        r.use_file_extension = False
        r.image_settings.file_format = 'PNG'
        r.image_settings.color_mode = 'RGB'
        sc.cycles.device = 'CPU'
        sc.cycles.samples = samples
        sc.cycles.use_denoising = True
        sc.cycles.volume_bounces = 6        # clouds are white because light bounces around in them
        if material.generator_of(mat) == 'TOON':
            sc.view_settings.view_transform = 'Standard'        # the drawn colours, not a film look
        else:
            sc.view_settings.view_transform = 'AgX'
            sc.view_settings.look = 'AgX - Medium High Contrast'
        bpy.ops.render.render(write_still=True, scene=sc.name)
    finally:
        for c in COLLECTIONS:
            data = getattr(bpy.data, c)
            for item in set(data) - before[c]:
                data.remove(item)
