"""Bakes our materials to texture files.

Everything happens on a copy in a temporary scene, so the user's object, materials
and render settings are never switched around. Each map is the value that reaches the
Principled BSDF, sent through an Emission shader; only Normal and AO need real shading.
"""

import math
import os
import re

import bmesh
import bpy
import numpy as np

from . import imageio, material

UV_NAME = "MG Bake"
# id: (label, file suffix, Principled input, channels, value where nothing was baked)
MAPS = {
    'COLOR': ("Base Color", "BaseColor", "Base Color", 3, 0.0),
    'METAL': ("Metallic", "Metallic", "Metallic", 1, 0.0),
    'ROUGH': ("Roughness", "Roughness", "Roughness", 1, 1.0),
    'NORMAL': ("Normal", "Normal", None, 3, (0.5, 0.5, 1.0)),
    'HEIGHT': ("Height", "Height", None, 1, 0.5),
    'AO': ("Ambient Occlusion", "AO", None, 1, 1.0),
    'TRANS': ("Transmission", "Transmission", "Transmission Weight", 1, 0.0),
    'COAT': ("Coat", "Coat", "Coat Weight", 1, 0.0),
    'GLOW': ("Glow", "Emission", "Emission Color", 3, 0.0),
}
ORM = "ORM"
COLLECTIONS = ("scenes", "objects", "meshes", "materials", "worlds", "images")


class BakeError(Exception):
    pass


def principled(mat):
    out = mat.node_tree.get_output_node('CYCLES')
    link = out.inputs['Surface'].links[0] if out and out.inputs['Surface'].is_linked else None
    return link.from_node if link and link.from_node.type == 'BSDF_PRINCIPLED' else None


def bakeable(mat):
    return bool(mat and material.generator_of(mat) and principled(mat))


def needed(ob):
    """Maps that a material made from the baked files cannot do without, next to the usual ones."""
    shaders = [principled(s.material) for s in ob.material_slots if bakeable(s.material)]
    out = set()
    for key, name in (('TRANS', "Transmission Weight"), ('COAT', "Coat Weight"), ('GLOW', "Emission Strength")):
        sockets = [b.inputs[name] for b in shaders]
        if any(s.is_linked for s in sockets) or len(sockets) > 1 and any(s.default_value > 0 for s in sockets):
            out.add(key)
    return out


def problem(ob):
    """Why this object cannot be baked, or None."""
    if ob.type != 'MESH':
        return "convert it to a mesh first"
    if not ob.data.polygons:
        return "it has no faces"
    mats = [s.material for s in ob.material_slots if s.material]
    if any(material.is_volume(m) for m in mats if material.generator_of(m)) and not any(map(bakeable, mats)):
        return "fog fills the object and has no surface to bake"
    if not any(map(bakeable, mats)):
        return "it has no Material Gen material"
    if any(material.generator_of(m) and not material.is_current(m) for m in mats):
        return "update its material first"
    return None


def file_names(stem, maps, orm, ext):
    out = {m: f"{stem}_{MAPS[m][1]}.{ext}" for m in MAPS if m in maps}
    if orm:
        out[ORM] = f"{stem}_ORM.{ext}"
    return out


def safe_stem(name):
    return re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "_", name).strip(" .") or "Object"


# ------------------------------------------------------------------ temporary scene

class Studio:
    """Temporary scene shown in the window while baking; removes itself afterwards."""

    def __enter__(self):
        self.before = {c: set(getattr(bpy.data, c)) for c in COLLECTIONS}
        self.window = bpy.context.window or bpy.context.window_manager.windows[0]
        self.user_scene = self.window.scene
        self.user_layer = self.window.view_layer
        self.scene = bpy.data.scenes.new("MG Bake")
        self.window.scene = self.scene
        return self

    def __exit__(self, *_):
        if bpy.context.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
        self.window.scene = self.user_scene
        self.window.view_layer = self.user_layer
        for c in COLLECTIONS:
            data = getattr(bpy.data, c)
            for item in set(data) - self.before[c]:
                data.remove(item)

    def show(self, ob):
        self.scene.collection.objects.link(ob)
        layer = self.scene.view_layers[0]
        layer.update()
        ob.hide_set(False)
        ob.select_set(True)
        layer.objects.active = ob


def unwrap(mesh):
    """Add a non-overlapping UV map for baking. The map the material uses stays the render map."""
    with Studio() as st:
        ob = bpy.data.objects.new("MG Unwrap", mesh)
        st.show(ob)
        render = next((u.name for u in mesh.uv_layers if u.active_render), None)
        active = mesh.uv_layers.active.name if mesh.uv_layers.active else None
        uv = mesh.uv_layers.get(UV_NAME) or mesh.uv_layers.new(name=UV_NAME, do_init=False)
        if uv is None:
            raise BakeError("the mesh already has the maximum of 8 UV maps")
        mesh.uv_layers.active = uv
        hidden = [p.index for p in mesh.polygons if p.hide]
        bpy.ops.object.mode_set(mode='EDIT')
        bpy.ops.mesh.reveal(select=False)
        bm = bmesh.from_edit_mesh(mesh)
        chosen = [f.index for f in bm.faces if f.select]
        bpy.ops.mesh.select_all(action='SELECT')
        bpy.ops.uv.smart_project(angle_limit=math.radians(66), island_margin=0.006)
        bpy.ops.object.mode_set(mode='OBJECT')
        for p in mesh.polygons:             # leave the selection and hiding as they were
            p.select = False
        for e in mesh.edges:
            e.select = False
        for v in mesh.vertices:
            v.select = False
        for i in chosen:
            mesh.polygons[i].select = True
        for i in hidden:
            mesh.polygons[i].hide = True
        if render:
            mesh.uv_layers[render].active_render = True
            mesh.uv_layers.active = mesh.uv_layers[active]


def pick_uv(ob, mode):
    """Name of the UV map to bake into, making one when needed."""
    layers = ob.data.uv_layers
    if mode == 'NEW' or not layers:
        if not ob.data.is_editable:
            raise BakeError("it is linked, so a UV map cannot be added")
        unwrap(ob.data)
        return UV_NAME
    uv = layers.active
    co = np.empty(len(uv.data) * 2, np.float32)
    uv.data.foreach_get("uv", co)
    if co.min() < -0.001 or co.max() > 1.001:
        raise BakeError(f"UV map '{uv.name}' goes outside the 0-1 square, so the maps would overlap. "
                        "Set UV Map to New")
    if np.ptp(co.reshape(-1, 2), axis=0).min() < 1e-5:
        raise BakeError(f"UV map '{uv.name}' is empty. Set UV Map to New")
    return uv.name


# ------------------------------------------------------------------ material copies

class Wiring:
    """One temporary material copy that can show any of its maps."""

    def __init__(self, mat, image):
        self.mat = mat
        t = self.tree = mat.node_tree
        material.solo(mat, None)
        self.gen = material.nodes_of(mat)[0]
        stack = material.top_of(mat)
        self.bsdf = principled(mat)
        self.out = t.get_output_node('CYCLES')
        # flat surface: the maps must hold the full relief
        disp = self.gen.inputs["Displacement"]
        for l in list(disp.links) + list(self.out.inputs['Displacement'].links):
            t.links.remove(l)
        disp.default_value = 0.0
        mat.displacement_method = 'BUMP'
        self.emit = t.nodes.new('ShaderNodeEmission')
        self.plain = t.nodes.new('ShaderNodeBsdfDiffuse')
        # Height is signed: raised goes in red, sunken in green. Baking loses a fraction of a
        # percent on some border pixels; around zero that is harmless, with an offset it dents.
        self.unit = 1.0 if self.gen.inputs["Scale"].is_linked else max(self.gen.inputs["Scale"].default_value, 0.01)
        self.encode = t.nodes.new('ShaderNodeCombineColor')
        self.signs = []
        for channel in (0, 1):
            m, pos = t.nodes.new('ShaderNodeMath'), t.nodes.new('ShaderNodeMath')
            m.operation, pos.operation = 'MULTIPLY', 'MAXIMUM'
            pos.inputs[1].default_value = 0.0
            t.links.new(stack.outputs["Height"], m.inputs[0])
            t.links.new(m.outputs[0], pos.inputs[0])
            t.links.new(pos.outputs[0], self.encode.inputs[channel])
            self.signs.append(m.inputs[1])
        target = t.nodes.new('ShaderNodeTexImage')
        target.image = image
        t.nodes.active = target

    def source(self, socket, dest):
        for l in list(dest.links):
            self.tree.links.remove(l)
        if socket.is_linked:
            self.tree.links.new(socket.links[0].from_socket, dest)
        elif socket.type == 'VALUE':
            dest.default_value = [socket.default_value] * 3 + [1.0]
        elif socket.type == 'RGBA':
            dest.default_value = socket.default_value

    def show(self, key, unit):
        surface = self.out.inputs['Surface']
        strength = self.emit.inputs['Strength']
        for l in list(strength.links):
            self.tree.links.remove(l)
        strength.default_value = 1.0
        if key in ('NORMAL', 'AO'):
            self.source(self.bsdf.inputs['Normal'], self.plain.inputs['Normal'])
            self.tree.links.new(self.plain.outputs[0], surface)
            return
        if key == 'HEIGHT':
            self.signs[0].default_value, self.signs[1].default_value = unit, -unit
            self.tree.links.new(self.encode.outputs[0], self.emit.inputs['Color'])
        else:
            self.source(self.bsdf.inputs[MAPS[key][2]], self.emit.inputs['Color'])
            if key == 'GLOW':
                power = self.bsdf.inputs['Emission Strength']
                strength.default_value = power.default_value
                if power.is_linked:
                    self.tree.links.new(power.links[0].from_socket, strength)
        self.tree.links.new(self.emit.outputs[0], surface)


# ------------------------------------------------------------------ baking

def bake_object(ob, maps, size, samples, uv_mode='ACTIVE', directx=False, device='CPU', step=lambda: None):
    """Returns ({map: pixels}, info). Pixels are linear float arrays (h, w, channels)."""
    uv = pick_uv(ob, uv_mode)
    dg = bpy.context.evaluated_depsgraph_get()
    dg.update()
    evaluated = ob.evaluated_get(dg)
    matrix = ob.matrix_world.copy()
    slots = [s.material for s in ob.material_slots]
    result = {}
    with Studio() as st:
        mesh = bpy.data.meshes.new_from_object(evaluated, preserve_all_data_layers=True, depsgraph=dg)
        if uv not in mesh.uv_layers:
            raise BakeError(f"a modifier removes UV map '{uv}'")
        # 'active' is where the bake goes; 'active_render' is what the material reads
        mesh.uv_layers.active = mesh.uv_layers[uv]
        keep = [i for i, m in enumerate(slots) if bakeable(m)]
        bm = bmesh.new()
        bm.from_mesh(mesh)
        place = {n: material.slot_of(ob, mesh.materials, n) for n in {f.material_index for f in bm.faces}}
        drop, skipped = [], 0
        for f in bm.faces:
            n = f.material_index
            slot = place[n]
            if slot in keep:
                f.material_index = slot
                continue
            drop.append(f)              # the ink of an outline is no part of the object, so nothing to report
            foreign = mesh.materials[min(n, len(mesh.materials) - 1)] if len(mesh.materials) else None
            skipped += not (slot is None and foreign and foreign.get(material.HELPER))
        bmesh.ops.delete(bm, geom=drop, context='FACES')
        bm.to_mesh(mesh)
        bm.free()
        if not mesh.polygons:
            raise BakeError("no face uses a Material Gen material")
        copy = bpy.data.objects.new("MG Bake", mesh)
        copy.matrix_world = matrix
        image = bpy.data.images.new("MG Bake", size, size, alpha=True, float_buffer=True, is_data=True)
        used = {i: Wiring(slots[i].copy(), image) for i in keep}
        filler = next(iter(used.values())).mat
        mesh.materials.clear()
        index = np.empty(len(mesh.polygons), np.int32)
        mesh.polygons.foreach_get("material_index", index)
        for i in range(len(slots)):
            mesh.materials.append(used[i].mat if i in used else filler)
        mesh.polygons.foreach_set("material_index", index)
        st.show(copy)

        sc = st.scene
        sc.render.engine = 'CYCLES'
        sc.cycles.device = device
        sc.cycles.use_denoising = False
        sc.cycles.use_adaptive_sampling = False
        sc.world = bpy.data.worlds.new("MG Bake")
        sc.world.light_settings.distance = max(max(copy.dimensions), 1e-3)
        b = sc.render.bake
        b.use_selected_to_active = False
        b.target = 'IMAGE_TEXTURES'
        b.use_clear = False                 # we fill the background ourselves, see below
        b.margin_type = 'ADJACENT_FACES'
        b.normal_space = 'TANGENT'
        b.normal_r, b.normal_b = 'POS_X', 'POS_Z'
        b.normal_g = 'NEG_Y' if directx else 'POS_Y'
        unit = max(w.unit for w in used.values())
        raw = np.empty(size * size * 4, np.float32)
        span = 0.0
        b.margin = max(4, size // 64)
        for key in (m for m in MAPS if m in maps):
            for w in used.values():
                w.show(key, unit)
            sc.cycles.samples = max(samples, 64) if key == 'AO' else samples
            kind = key if key in ('NORMAL', 'AO') else 'EMIT'
            # Start from "nothing here": borders then blend towards a neutral value, not black
            _, _, _, ch, empty = MAPS[key]
            px = raw.reshape(size, size, 4)
            px[..., :3] = 0.0 if key == 'HEIGHT' else empty
            px[..., 3] = 1.0
            image.pixels.foreach_set(raw)
            image.update()
            if bpy.ops.object.bake(type=kind) != {'FINISHED'}:
                raise BakeError(f"Blender could not bake {MAPS[key][0]}")
            image.pixels.foreach_get(raw)
            a = px[..., :ch].copy()
            if key == 'HEIGHT':
                a = (px[..., 0:1] - px[..., 1:2]) / unit
                limit = float(np.abs(a).max())
                if limit * unit < 1e-5:     # flat: do not blow rounding noise up into relief
                    span, a = 0.0, np.full_like(a, 0.5)
                else:
                    span = 2 * limit        # mid grey stays exactly "no change"
                    a = a / span + 0.5
            result[key] = a
            step()
    return result, {"uv": uv, "height_range": span, "skipped_faces": skipped}


def fit(baked, info, ext, wanted, extra):
    """Before saving: drop extra maps that hold nothing, and scale strong light down to what a PNG can hold."""
    wanted = wanted | {k for k in extra if baked[k].max() > 1e-3}
    info["glow"] = 1.0
    if 'GLOW' in wanted and ext != 'exr':
        info["glow"] = max(1.0, float(baked['GLOW'].max()))
        baked['GLOW'] = baked['GLOW'] / info["glow"]
    return wanted


def save(folder, stem, baked, wanted, ext, orm):
    """Write the wanted maps, and only those, and return {map: path}."""
    names = file_names(stem, wanted, orm, ext)
    paths = {k: os.path.join(folder, n) for k, n in names.items()}
    for key, path in paths.items():
        if key == ORM:
            px = np.concatenate([baked[k] for k in ('AO', 'ROUGH', 'METAL')], axis=2)
        else:
            px = baked[key]
        if ext == 'exr':
            imageio.write_exr(path, px)
        elif key in ('COLOR', 'GLOW'):
            imageio.write_png(path, imageio.to_srgb(px), 8)
        else:
            imageio.write_png(path, px, 16 if key in ('HEIGHT', 'NORMAL') else 8)
    return paths


# ------------------------------------------------------------------ material from the files

def baked_material(name, paths, info, source, directx):
    """A plain image-texture material that uses the baked files."""
    mat = bpy.data.materials.new(name)
    if mat.node_tree is None:
        mat.use_nodes = True
    t = mat.node_tree
    t.nodes.clear()
    new, link = t.nodes.new, t.links.new
    out, bsdf, uv = new('ShaderNodeOutputMaterial'), new('ShaderNodeBsdfPrincipled'), new('ShaderNodeUVMap')
    out.location, bsdf.location, uv.location = (400, 0), (100, 0), (-900, 0)
    uv.uv_map = info["uv"]
    link(bsdf.outputs[0], out.inputs['Surface'])
    src = principled(source)
    for s in src.inputs:                    # carry over plain values such as IOR
        if not s.is_linked and s.type in ('VALUE', 'RGBA') and s.name in bsdf.inputs:
            bsdf.inputs[s.name].default_value = s.default_value
    glass = next((g for g in material.generators_in(source) if "IOR" in g.inputs), None)
    if glass:
        bsdf.inputs['IOR'].default_value = glass.inputs["IOR"].default_value
        mat.use_raytrace_refraction = True
    y = 600
    for key, path in paths.items():
        if key in (ORM, 'AO'):
            continue                        # for game engines; Blender computes its own occlusion
        img = bpy.data.images.load(path, check_existing=True)
        imageio.make_relative(img)
        img.reload()
        img.colorspace_settings.is_data = key not in ('COLOR', 'GLOW')
        if key in ('COLOR', 'GLOW'):
            img.colorspace_settings.name = 'Linear Rec.709' if path.endswith('.exr') else 'sRGB'
        tex = new('ShaderNodeTexImage')
        tex.image, tex.label, tex.location = img, MAPS[key][0], (-650, y)
        y -= 300
        link(uv.outputs[0], tex.inputs[0])
        if key == 'NORMAL':
            color = tex.outputs[0]
            if directx:
                sep, inv, com = new('ShaderNodeSeparateColor'), new('ShaderNodeMath'), new('ShaderNodeCombineColor')
                inv.operation = 'SUBTRACT'
                inv.inputs[0].default_value = 1.0
                sep.location, inv.location, com.location = (-370, y), (-280, y - 150), (-200, y)
                link(color, sep.inputs[0])
                link(sep.outputs[0], com.inputs[0])
                link(sep.outputs[1], inv.inputs[1])
                link(inv.outputs[0], com.inputs[1])
                link(sep.outputs[2], com.inputs[2])
                color = com.outputs[0]
            nm = new('ShaderNodeNormalMap')
            nm.uv_map, nm.location = info["uv"], (-120, y + 300)
            link(color, nm.inputs['Color'])
            link(nm.outputs[0], bsdf.inputs['Normal'])
        elif key == 'HEIGHT':
            d = new('ShaderNodeDisplacement')
            d.location = (100, -600)
            g = material.nodes_of(source)[0].inputs["Displacement"]
            d.inputs['Midlevel'].default_value = 0.5
            d.inputs['Scale'].default_value = info["height_range"] * (0.0 if g.is_linked else g.default_value)
            link(tex.outputs[0], d.inputs['Height'])
            link(d.outputs[0], out.inputs['Displacement'])
            mat.displacement_method = source.displacement_method
        else:
            link(tex.outputs[0], bsdf.inputs[MAPS[key][2]])
            if key == 'GLOW':
                bsdf.inputs['Emission Strength'].default_value = info.get("glow", 1.0)
    return mat
