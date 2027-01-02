import os
import random
import re

import bmesh
import bpy
from bpy.props import BoolProperty, EnumProperty, StringProperty
from bpy_extras.io_utils import ExportHelper, ImportHelper

from . import bake, library, material, props, seamless, storage, studio

TYPES = {'MESH', 'CURVE', 'SURFACE', 'META', 'FONT', 'CURVES', 'POINTCLOUD', 'VOLUME'}


def state(context):
    return context.window_manager.materials_gen


def active_material(context):
    """The active object's material if it is one of ours and can be edited."""
    ob = context.object
    mat = ob.active_material if ob else None
    return mat if mat and mat.library is None and material.generator_of(mat) else None


def chosen(context):
    """(index, generator node, mix node or None) of the layer being edited; index 0 is the base."""
    mat = active_material(context)
    layers = material.layers_of(mat)
    index = min(state(context).layer, len(layers))
    return (index, *layers[index - 1]) if index else (0, material.nodes_of(mat)[0], None)


def reseed(mat):
    for node in material.generators_in(mat):
        material.set_values(node, {"Seed": random_seed()})


def selected_materials(context):
    mats = [s.material for ob in context.selected_objects for s in ob.material_slots]
    mats.append(active_material(context))
    return [m for m in dict.fromkeys(mats) if m and m.library is None and material.generator_of(m)]


def random_seed():
    return float(random.randint(1, 9999))


class _NeedsMaterial:
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        if active_material(context):
            return True
        cls.poll_message_set("The active object has no Material Gen material")
        return False


# ------------------------------------------------------------------ applying

def put_on_object(ob, mat, target):
    """Returns the materials that were replaced."""
    slots = ob.material_slots
    if not slots or target == 'NEW':
        ob.data.materials.append(mat)
        ob.active_material_index = len(slots) - 1
        return []
    chosen = list(slots) if target == 'ALL' else [slots[ob.active_material_index]]
    old = [s.material for s in chosen]
    for s in chosen:
        s.material = mat
    return old


def put_on_faces(ob, mat):
    bm = bmesh.from_edit_mesh(ob.data)
    faces = [f for f in bm.faces if f.select]
    if not faces:
        return False
    if not ob.material_slots:
        ob.data.materials.append(None)      # unselected faces keep "no material"
    index = next((n for n, s in enumerate(ob.material_slots) if s.material == mat), None)
    if index is None:
        ob.data.materials.append(mat)
        index = len(ob.data.materials) - 1
    for f in faces:
        f.material_index = index
    bmesh.update_edit_mesh(ob.data, loop_triangles=False)
    ob.active_material_index = index
    return True


def has_faces(ob):
    return ob.type == 'MESH' and any(f.select for f in bmesh.from_edit_mesh(ob.data).faces)


def _same(a, b, seeds=True):
    """Two materials that came from the same preset and still look the same."""
    if material.solo_of(a) or material.solo_of(b):
        return False
    looks = [material.to_preset(m, "", "") for m in (a, b)]
    if not seeds:
        for look in looks:
            for part in (look, *look.get("layers", ())):
                part["inputs"].pop("Seed", None)
    return (looks[0] == looks[1] and a.displacement_method == b.displacement_method
            and len(a.node_tree.links) == len(b.node_tree.links) and a.node_tree.animation_data is None)


def untouched(mat):
    """True for a material that is still exactly what its preset gives, so that nothing is lost without it."""
    preset = library.presets.get(mat.get("materials_gen_preset", ""))
    if not preset or not re.fullmatch(re.escape(preset["name"]) + r"(\.\d+)?", mat.name):
        return False
    fresh = material.build(preset)
    same = _same(mat, fresh, seeds=False) and len(mat.node_tree.nodes) == len(fresh.node_tree.nodes)
    bpy.data.materials.remove(fresh)
    return same


def from_library(preset, unique=False):
    """A material for a preset. An untouched one that is already in the project is used again."""
    mat = material.build(preset)
    if unique:
        reseed(mat)
        return mat
    for old in bpy.data.materials:
        if (old != mat and not old.get(material.DELETED) and old.get("materials_gen_preset") == preset["id"] and old.library is None and old.is_editable
                and material.generator_of(old) and _same(old, mat)):
            bpy.data.materials.remove(mat)
            return old
    return mat


class DropError(Exception):
    pass


def drop(context, ob, slot, mat=None, preset=None):
    """Put a material (or a preset, or nothing: remove) on what is under the mouse. Returns what to tell the user."""
    if ob.type not in TYPES or ob.data is None or ob.get(material.DECAL):
        raise DropError(f"'{ob.name}' cannot hold a material")
    remove = mat is None and preset is None
    in_edit = context.mode == 'EDIT_MESH' and ob in context.objects_in_mode_unique_data[:] + list(context.objects_in_mode)
    faces = [o for o in context.objects_in_mode_unique_data if has_faces(o)] if in_edit else []
    if faces and not has_faces(ob):
        faces = []
    if not all(o.is_editable and o.data.is_editable for o in faces or [ob]):
        raise DropError(f"'{ob.name}' is linked from another file and cannot be edited")
    if slot is None and not faces:
        raise DropError(f"This part of '{ob.name}' gets its material from a modifier, not from a slot of the object")
    if remove and not faces and (not ob.material_slots or ob.material_slots[slot].material is None):
        raise DropError(f"'{ob.name}' has no material there")
    if preset:
        mat = from_library(preset, state(context).unique)
    where = "selected faces" if faces else ob.name
    for o in faces:
        put_on_faces(o, mat)
    if not faces:
        if ob.material_slots:
            ob.material_slots[slot].material = mat
            ob.active_material_index = slot
        else:
            ob.data.materials.append(mat)
    for o in faces or [ob]:
        material.sync_normals(o)
    return f"Removed from {where}" if remove else f"{mat.name} on {where}"


class MATGEN_OT_apply(bpy.types.Operator):
    bl_idname = "materials_gen.apply"
    bl_label = "Put on Selected"
    bl_description = "Put this preset on all selected objects. In Edit Mode: on the selected faces"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        if context.selected_objects or context.mode == 'EDIT_MESH':
            return True
        cls.poll_message_set("Select at least one object")
        return False

    def execute(self, context):
        st = state(context)
        preset = library.presets.get(st.preset)
        if not preset:
            self.report({'ERROR'}, "Pick a preset first")
            return {'CANCELLED'}
        faces = context.mode == 'EDIT_MESH'
        pool = context.objects_in_mode_unique_data if faces else context.selected_objects
        shared, done, replaced, skipped, count = None, set(), [], 0, 0
        for ob in pool:
            if ob.type not in TYPES or ob.data is None or ob.get(material.DECAL):
                continue
            if not (ob.is_editable and ob.data.is_editable):
                skipped += 1
                continue
            if faces and not any(f.select for f in bmesh.from_edit_mesh(ob.data).faces):
                continue
            count += 1
            # objects that share a mesh also share its slots: touch those once
            own_slots = any(s.link == 'OBJECT' for s in ob.material_slots)
            if ob.data in done and not own_slots:
                continue
            done.add(ob.data)
            if st.unique or shared is None:
                shared = from_library(preset, st.unique)
            if faces:
                put_on_faces(ob, shared)
            else:
                replaced += put_on_object(ob, shared, st.target)
        for ob in pool:
            material.sync_normals(ob)
        for mat in set(replaced):
            # tidy up our own leftovers while browsing; never anyone else's materials, or one that was changed
            if mat and mat.users == 0 and mat.library is None and material.generator_of(mat) and untouched(mat):
                material.remove(mat)
        if not count:
            self.report({'ERROR'}, "Selected objects are linked and cannot be edited" if skipped else
                        "Select some faces first" if faces else "Nothing selected can hold a material")
            return {'CANCELLED'}
        what = "selected faces" if faces else f"{count} object{'s' * (count != 1)}"
        note = f" ({skipped} linked skipped)" if skipped else ""
        self.report({'INFO'}, f"{preset['name']} on {what}{note}")
        return {'FINISHED'}


# ------------------------------------------------------------------ adjusting

class MATGEN_OT_random_seed(bpy.types.Operator):
    bl_idname = "materials_gen.random_seed"
    bl_label = "Randomize Seed"
    bl_description = "New random pattern for every Material Gen material on the selected objects"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        if selected_materials(context):
            return True
        cls.poll_message_set("No Material Gen material on the selected objects")
        return False

    def execute(self, context):
        for mat in selected_materials(context):
            reseed(mat)
        return {'FINISHED'}


class MATGEN_OT_coords(_NeedsMaterial, bpy.types.Operator):
    bl_idname = "materials_gen.coords"
    bl_label = "Texture Coordinates"
    mode: EnumProperty(items=[('OBJECT', "Object", ""), ('UV', "UV", "")])

    @classmethod
    def description(cls, context, p):
        return ("Follow the object's UV map" if p.mode == 'UV' else
                "Run through the object in 3D; no UV map needed")

    def execute(self, context):
        for node in material.generators_in(active_material(context)):
            material.set_values(node, {"Use UV": float(self.mode == 'UV')})
        return {'FINISHED'}


class MATGEN_OT_copy_settings(_NeedsMaterial, bpy.types.Operator):
    bl_idname = "materials_gen.copy_settings"
    bl_label = "Copy Settings to Selected"
    bl_description = "Give the same settings to materials of the same type on the selected objects. Seeds stay different"

    def execute(self, context):
        src = active_material(context)
        kind, n = material.signature(src), 0

        def nodes(mat):
            return [*material.nodes_of(mat), *(x for pair in material.layers_of(mat) for x in pair)]
        values = [material.get_values(node) for node in nodes(src)]
        for v in values:
            v.pop("Seed", None)
        film = material.to_preset(src, "", "").get("effects")
        for mat in selected_materials(context):
            if mat != src and material.signature(mat) == kind:
                for node, v in zip(nodes(mat), values):
                    material.set_values(node, v)
                if film:
                    material.add_effects(mat, film)
                else:
                    material.remove_effects(mat)
                material.sync_displacement(mat)
                n += 1
        self.report({'INFO'}, f"Updated {n} other material{'s' * (n != 1)}")
        return {'FINISHED'}


class MATGEN_OT_reset(_NeedsMaterial, bpy.types.Operator):
    bl_idname = "materials_gen.reset"
    bl_label = "Reset to Preset"
    bl_description = ("Undo all slider changes of the chosen layer and go back to its preset. "
                      "On the base, weathering is reset too")

    def execute(self, context):
        mat = active_material(context)
        index, node, mix = chosen(context)
        preset = library.presets.get(node.get(material.FROM_PRESET, mat.get("materials_gen_preset")))
        at = node.get(material.FROM_INDEX, 0)
        entry = preset
        if preset and at:
            entry = preset["layers"][at - 1] if at <= len(preset.get("layers", ())) else None
        if not entry or entry["generator"] != node.node_tree.get(material.gen.TAG):
            self.report({'ERROR'}, "The preset this came from is not in the library")
            return {'CANCELLED'}
        material.set_values(node, {**material.defaults(node), **entry["inputs"]})
        if index == 0:
            wear = material.nodes_of(mat)[1]
            material.set_values(wear, {**material.defaults(wear), **material.weathering_of(preset)})
            if preset.get("effects") and not material.is_volume(mat):
                usual = material.defaults(material.add_effects(mat))
                own = material.gen.EFFECT_MAIN + material.gen.EFFECT_LIGHT
                material.add_effects(mat, {**{k: usual[k] for k in own if k in usual}, **preset["effects"]})
            else:
                material.remove_effects(mat)
        elif "mix" in entry:
            material.set_values(mix, {**material.defaults(mix), **entry["mix"]})
        material.sync_displacement(mat)
        return {'FINISHED'}


class MATGEN_OT_update(bpy.types.Operator):
    bl_idname = "materials_gen.update_material"
    bl_label = "Update Material"
    bl_description = "Move materials made with an older version to the new one, keeping your settings"
    bl_options = {'REGISTER', 'UNDO'}
    poll = MATGEN_OT_random_seed.poll

    def execute(self, context):
        for mat in selected_materials(context):
            if not material.is_latest(mat):
                material.update(mat)
        for ob in context.selected_objects:
            material.sync_normals(ob)
        return {'FINISHED'}


# ------------------------------------------------------------------ displacement

# a believable first amount; hammer marks and bricks are deep, wood grain is shallow
START = {'METAL': 0.35, 'WOOD': 1.5, 'TILES': 0.5}


class MATGEN_OT_displacement(_NeedsMaterial, bpy.types.Operator):
    bl_idname = "materials_gen.displacement"
    bl_label = "Real Displacement"
    bl_description = "Switch real surface relief on or off for this material"

    @classmethod
    def poll(cls, context):
        if not super().poll(context):
            return False
        if material.is_volume(active_material(context)):
            cls.poll_message_set("Fog has no surface to displace")
            return False
        return True

    def execute(self, context):
        mat = active_material(context)
        s = material.nodes_of(mat)[0].inputs.get("Displacement")
        if s is None:
            self.report({'ERROR'}, "Update the material first")
            return {'CANCELLED'}
        on = mat.displacement_method != 'BUMP'
        if not on and not material.is_latest(mat):       # older node groups do not know about clean edges
            material.update(mat)
            s = material.nodes_of(mat)[0].inputs["Displacement"]
        s.default_value = 0.0 if on else START.get(material.generator_of(mat), 1.0)
        material.sync_displacement(mat)
        return {'FINISHED'}


def subdivision(ob):
    return next((m for m in reversed(ob.modifiers) if m.type in {'SUBSURF', 'MULTIRES'}), None)


class MATGEN_OT_subdivide(bpy.types.Operator):
    bl_idname = "materials_gen.subdivide"
    bl_label = "Add Subdivision"
    bl_description = ("Add a Subdivision modifier that keeps the shape and gives displacement enough "
                      "points, on every selected mesh that has none")
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        if context.mode == 'OBJECT' and any(o.type == 'MESH' for o in context.selected_objects):
            return True
        cls.poll_message_set("Select a mesh in Object Mode")
        return False

    def execute(self, context):
        dg = context.evaluated_depsgraph_get()
        n = 0
        for ob in context.selected_objects:
            if ob.type != 'MESH' or not ob.is_editable or subdivision(ob):
                continue
            # each level makes four times the faces: stop at about 100k in view, 1M in renders
            faces = max(1, len(ob.evaluated_get(dg).data.polygons))

            def levels(limit):
                count, lv = faces, 0
                while count * 4 <= limit and lv < 9:
                    count, lv = count * 4, lv + 1
                return lv
            m = ob.modifiers.new("MG Displacement", 'SUBSURF')
            m.subdivision_type = 'SIMPLE'
            m.levels, m.render_levels = levels(100_000), levels(1_000_000)
            material.sync_normals(ob)
            n += 1
        self.report({'INFO'}, f"Subdivision added to {n} object{'s' * (n != 1)}")
        return {'FINISHED'}


# ------------------------------------------------------------------ baking

class MATGEN_OT_bake(bpy.types.Operator):
    bl_idname = "materials_gen.bake"
    bl_label = "Bake Maps"
    bl_description = ("Save the materials of the selected objects as image files, one set per object. "
                      "Blender is busy until it finishes")
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        if context.mode != 'OBJECT':
            cls.poll_message_set("Go to Object Mode")
        elif bpy.app.is_job_running('RENDER') or bpy.app.is_job_running('OBJECT_BAKE'):
            cls.poll_message_set("Wait for the current render to finish")
        elif not context.selected_objects:
            cls.poll_message_set("Select at least one object")
        else:
            return True
        return False

    @staticmethod
    def folder(st):
        if st.folder.startswith("//") and not bpy.data.filepath:
            raise bake.BakeError("Save your .blend first, or choose another folder")
        if not st.folder.strip():
            raise bake.BakeError("Choose a folder")
        if not st.maps() and not st.orm:
            raise bake.BakeError("Choose at least one map")
        return os.path.abspath(bpy.path.abspath(st.folder))

    def plan(self, context):
        """(folder, [(object, file stem)]); raises BakeError."""
        folder = self.folder(context.scene.materials_gen_bake)
        jobs, taken = [], set()
        for ob in context.selected_objects:
            if bake.problem(ob):
                continue
            base = stem = bake.safe_stem(ob.name)
            n = 2
            while stem.lower() in taken:
                stem, n = f"{base}_{n}", n + 1
            taken.add(stem.lower())
            jobs.append((ob, stem))
        if not jobs:
            ob = context.object if context.object in context.selected_objects else context.selected_objects[0]
            raise bake.BakeError(f"Cannot bake '{ob.name}': {bake.problem(ob)}")
        return folder, jobs

    @staticmethod
    def extra(st, ob):
        """Maps that are not ticked but that Apply Baked Material needs for this object."""
        return bake.needed(ob) - st.maps() if st.use_result else set()

    def invoke(self, context, event):
        try:
            folder, jobs = self.plan(context)
        except bake.BakeError as e:
            self.report({'ERROR'}, str(e))
            return {'CANCELLED'}
        st = context.scene.materials_gen_bake
        names = [n for ob, stem in jobs for n in bake.file_names(stem, st.maps() | self.extra(st, ob), st.orm, st.format).values()]
        return self.ask(context, event, folder, names)

    def ask(self, context, event, folder, names):
        """Run now, or first ask when files would be replaced."""
        old = [n for n in names if os.path.exists(os.path.join(folder, n))]
        if old:
            return context.window_manager.invoke_confirm(
                self, event, title="Replace Maps", icon='WARNING', confirm_text="Replace",
                message=f"{len(old)} file{'s' * (len(old) != 1)} with the same name will be replaced, "
                        f"such as {old[0]}")
        return self.execute(context)

    def execute(self, context):
        st, wm = context.scene.materials_gen_bake, context.window_manager
        try:
            folder, jobs = self.plan(context)
            os.makedirs(folder, exist_ok=True)
        except (bake.BakeError, OSError) as e:
            self.report({'ERROR'}, str(e))
            return {'CANCELLED'}
        wanted = st.maps()
        maps = wanted | ({'AO', 'ROUGH', 'METAL'} if st.orm else set())
        selected, active = list(context.selected_objects), context.view_layer.objects.active
        device = context.scene.cycles.device if hasattr(context.scene, "cycles") else 'CPU'
        size, samples, uv, ext, orm, apply = int(st.size), st.samples, st.uv, st.format, st.orm, st.use_result
        directx = st.normal == 'DX'
        done, failed, notes, ticks = 0, [], [], [0]

        def step():
            ticks[0] += 1
            wm.progress_update(ticks[0])
        extras = {stem: self.extra(st, ob) for ob, stem in jobs}
        wm.progress_begin(0, sum(len(maps | e) for e in extras.values()))
        try:
            for ob, stem in jobs:
                try:
                    baked, info = bake.bake_object(ob, maps | extras[stem], size, samples, uv, directx, device, step)
                    files = bake.fit(baked, info, ext, wanted, extras[stem])
                    paths = bake.save(folder, stem, baked, files, ext, orm)
                except (bake.BakeError, OSError, RuntimeError) as e:
                    failed.append(f"{ob.name}: {e}")
                    continue
                done += 1
                if 'HEIGHT' in wanted:
                    notes.append(f"{stem} height range {info['height_range']:.4f}")
                if files - wanted:
                    notes.append(f"{stem} also needed " + ", ".join(bake.MAPS[k][0] for k in bake.MAPS if k in files - wanted))
                if info["glow"] > 1:
                    notes.append(f"{stem} glow strength {info['glow']:.2f}, as a PNG holds at most 1")
                if info["skipped_faces"]:
                    notes.append(f"{stem}: faces with other materials were left out")
                if apply:
                    src = next(s.material for s in ob.material_slots if bake.bakeable(s.material))
                    mat = bake.baked_material(f"{stem} Baked", paths, info, src, directx)
                    for s in ob.material_slots:
                        if bake.bakeable(s.material):
                            s.material = mat
        finally:
            wm.progress_end()
            for ob in selected:
                ob.select_set(True)
            context.view_layer.objects.active = active
        for f in failed:
            self.report({'WARNING'}, f)
        if not done:
            self.report({'ERROR'}, "Nothing was baked. " + failed[0])
            return {'CANCELLED'}
        self.report({'INFO'}, f"Baked {done} object{'s' * (done != 1)} to {folder}"
                    + (". " + "; ".join(notes) if notes else ""))
        return {'FINISHED'}


class MATGEN_OT_seamless(bpy.types.Operator):
    bl_idname = "materials_gen.seamless"
    bl_label = "Seamless Texture"
    bl_description = ("Save the active material as square pictures that repeat without a visible seam. "
                      "Uses the folder, size and maps above")
    bl_options = {'REGISTER'}
    ask = MATGEN_OT_bake.ask

    @classmethod
    def poll(cls, context):
        if context.mode != 'OBJECT':
            cls.poll_message_set("Go to Object Mode")
        elif bpy.app.is_job_running('RENDER') or bpy.app.is_job_running('OBJECT_BAKE'):
            cls.poll_message_set("Wait for the current render to finish")
        elif active_material(context) is None:
            cls.poll_message_set("The active object has no Material Gen material")
        else:
            return True
        return False

    def plan(self, context):
        """(folder, material, file stem); raises BakeError."""
        folder, mat = MATGEN_OT_bake.folder(context.scene.materials_gen_bake), active_material(context)
        why = seamless.problem(mat)
        if why:
            raise bake.BakeError(f"Cannot use '{mat.name}': {why}")
        return folder, mat, bake.safe_stem(mat.name) + "_Seamless"

    def invoke(self, context, event):
        try:
            folder, _, stem = self.plan(context)
        except bake.BakeError as e:
            self.report({'ERROR'}, str(e))
            return {'CANCELLED'}
        st = context.scene.materials_gen_bake
        return self.ask(context, event, folder, bake.file_names(stem, st.maps(), st.orm, st.format).values())

    def execute(self, context):
        st, wm = context.scene.materials_gen_bake, context.window_manager
        wanted, ticks = st.maps(), [0]
        maps = wanted | ({'AO', 'ROUGH', 'METAL'} if st.orm else set())
        device = context.scene.cycles.device if hasattr(context.scene, "cycles") else 'CPU'
        size, samples, ext, orm, directx, repeat = int(st.size), st.samples, st.format, st.orm, st.normal == 'DX', st.repeat

        def step():
            ticks[0] += 1
            wm.progress_update(ticks[0])
        wm.progress_begin(0, len(maps) + 3)
        try:
            folder, mat, stem = self.plan(context)
            os.makedirs(folder, exist_ok=True)
            baked, info = seamless.make(mat, maps, size, samples, repeat, directx, device, step)
            bake.save(folder, stem, baked, bake.fit(baked, info, ext, wanted, set()), ext, orm)
            painted = any(m.inputs["Painted"].default_value > 0 for _, m in material.layers_of(mat))
        except (bake.BakeError, OSError, RuntimeError) as e:
            self.report({'ERROR'}, str(e))
            return {'CANCELLED'}
        finally:
            wm.progress_end()
        x, y = info["size"]
        covers = f"{x:.3g} m" if abs(x - y) < .005 * x else f"{x:.3g} x {y:.3g} m"
        self.report({'WARNING' if painted else 'INFO'}, f"Saved {stem} to {folder}. It repeats every {covers}"
                    + (f"; height range {info['height_range']:.4f}" if 'HEIGHT' in wanted else "")
                    + (". A painted mask belongs to its model, so it is not in the picture" if painted else ""))
        return {'FINISHED'}


# ------------------------------------------------------------------ user presets

class MATGEN_OT_save(bpy.types.Operator):
    bl_idname = "materials_gen.save_preset"
    bl_label = "Save Custom Preset"
    bl_description = "Save the active material's settings, with a rendered thumbnail, to My Presets"
    name: StringProperty(name="Name", maxlen=60)
    replace: BoolProperty(name="Replace Same Name", default=False,
                          description="Overwrite your existing preset with this name")

    @classmethod
    def poll(cls, context):
        if bpy.app.is_job_running('RENDER'):
            cls.poll_message_set("Wait for the current render to finish")
            return False
        return _NeedsMaterial.poll.__func__(cls, context)

    def invoke(self, context, event):
        self.name = active_material(context).name
        return context.window_manager.invoke_props_dialog(self, confirm_text="Save")

    def execute(self, context):
        name = self.name.strip()
        if not name:
            self.report({'ERROR'}, "Type a name")
            return {'CANCELLED'}
        if not props.refresh(state(context)):
            self.report({'ERROR'}, f"Nothing was saved. {library.trouble}")
            return {'CANCELLED'}
        old = library.find_user(name)
        if old and not self.replace:
            self.report({'ERROR'}, f"You already have a preset called '{old['name']}'. "
                                   "Use another name or tick Replace Same Name")
            return {'CANCELLED'}
        pid = old["id"] if old else library.new_id(name)
        mat = active_material(context)
        chain = [*material.nodes_of(mat), *(x for pair in material.layers_of(mat) for x in pair)]
        linked = ["the painted mask" if s.name == "Paint Mask" else s.name for node in chain for s in node.inputs
                  if s.is_linked and s.links[0].from_node not in chain]
        try:
            studio.render(mat, library.thumb_target(pid))
        except Exception as e:      # a preset without a picture is better than no preset
            self.report({'WARNING'}, f"Thumbnail failed: {e}")
        try:
            library.add_user(material.to_preset(mat, name, pid))
        except OSError as e:
            self.report({'ERROR'}, f"Could not save the preset: {e}")
            return {'CANCELLED'}
        mat["materials_gen_preset"] = pid
        for n, node in enumerate(material.generators_in(mat)):
            node[material.FROM_PRESET], node[material.FROM_INDEX] = pid, n
        st = state(context)
        st.search, st.category = "", 'MINE'
        props.select(st, pid)
        away = storage.away()
        if linked:
            self.report({'WARNING'}, f"Saved '{name}', but not what is plugged into: {', '.join(linked)}" + (f". It is{away}" if away else ""))
        else:
            self.report({'WARNING' if away else 'INFO'}, f"Saved '{name}'{away}")
        return {'FINISHED'}


class MATGEN_OT_delete(bpy.types.Operator):
    bl_idname = "materials_gen.delete_preset"
    bl_label = "Delete Preset"
    bl_description = "Delete the chosen preset from My Presets. Materials already made from it stay"

    @classmethod
    def poll(cls, context):
        if library.presets.get(state(context).preset, {}).get("user"):
            return True
        cls.poll_message_set("Only your own presets can be deleted")
        return False

    def invoke(self, context, event):
        name = library.presets[state(context).preset]["name"]
        return context.window_manager.invoke_confirm(
            self, event, title="Delete Preset", message=f"Delete '{name}'? This cannot be undone.",
            confirm_text="Delete", icon='WARNING')

    def execute(self, context):
        st = state(context)
        try:
            done = library.remove_user(st.preset)
        except OSError as e:
            self.report({'ERROR'}, f"Could not delete the preset: {e}")
            return {'CANCELLED'}
        props.select(st)
        if not done:
            self.report({'ERROR'}, "Your presets were changed by another Blender. Choose the preset again")
            return {'CANCELLED'}
        return {'FINISHED'}


class MATGEN_OT_export(bpy.types.Operator, ExportHelper):
    bl_idname = "materials_gen.export_pack"
    bl_label = "Export Preset Pack"
    bl_description = "Write presets and their thumbnails to a .zip you can share"
    filename_ext = ".zip"
    filter_glob: StringProperty(default="*.zip", options={'HIDDEN'})
    what: EnumProperty(name="Export", items=[
        ('MINE', "All My Presets", "Everything in My Presets"),
        ('CURRENT', "Chosen Preset", "Only the preset shown in the browser"),
    ])

    def invoke(self, context, event):
        self.filepath = "materials_gen_pack.zip"
        return super().invoke(context, event)

    def execute(self, context):
        if self.what == 'MINE':
            items = library.user_presets()
        else:
            items = [p for p in (library.presets.get(state(context).preset),) if p]
        if not items:
            self.report({'ERROR'}, "Nothing to export yet: save a preset first")
            return {'CANCELLED'}
        try:
            library.export_pack(self.filepath, items)
        except OSError as e:
            self.report({'ERROR'}, f"Could not write the pack: {e}")
            return {'CANCELLED'}
        self.report({'INFO'}, f"Exported {len(items)} preset{'s' * (len(items) != 1)}")
        return {'FINISHED'}


class MATGEN_OT_import(bpy.types.Operator, ImportHelper):
    bl_idname = "materials_gen.import_pack"
    bl_label = "Import Preset Pack"
    bl_description = "Add the presets from a .zip pack to My Presets"
    filename_ext = ".zip"
    filter_glob: StringProperty(default="*.zip", options={'HIDDEN'})

    def execute(self, context):
        try:
            added, skipped = library.import_pack(self.filepath)
        except library.PackError as e:
            self.report({'ERROR'}, f"Could not import: {e}")
            return {'CANCELLED'}
        st = state(context)
        if added:
            st.search, st.category = "", 'MINE'
        props.select(st, st.current)
        away = storage.away() if added else ""
        self.report({'WARNING' if away else 'INFO'}, f"Added {added}, already had {skipped}" + (f". Saved{away}" if away else ""))
        return {'FINISHED'}


classes = (MATGEN_OT_apply, MATGEN_OT_random_seed, MATGEN_OT_coords, MATGEN_OT_copy_settings,
           MATGEN_OT_reset, MATGEN_OT_update, MATGEN_OT_displacement, MATGEN_OT_subdivide,
           MATGEN_OT_bake, MATGEN_OT_seamless, MATGEN_OT_save, MATGEN_OT_delete, MATGEN_OT_export, MATGEN_OT_import)
register, unregister = bpy.utils.register_classes_factory(classes)
