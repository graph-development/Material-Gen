"""File-wide material list and conservative cleanup of local data."""

import re

import bpy
from bpy.props import BoolProperty, IntProperty, StringProperty

from . import layers, material, ops


def editable(item):
    return item.library is None and not item.override_library and item.is_editable


def disposable(mat):
    return editable(mat) and not mat.get(material.DELETED) and not mat.use_fake_user and not mat.asset_data and not getattr(mat, "use_extra_user", False)


def current(context):
    """The chosen material. Remembered by its own number, because places in the list move when others come and go."""
    return chosen(ops.state(context))


def shown():
    """The materials that In This Scene shows as balls: not Blender's drawing materials, nor the ink of the outline."""
    return [m for m in bpy.data.materials if not getattr(m, "is_grease_pencil", False) and not m.get(material.HELPER)
            and not m.get(material.DELETED)]


def chosen(state):
    mats = [m for m in bpy.data.materials if not m.get(material.DELETED)]
    return next((m for m in mats if m.session_uid == state.material_uid), None) or next(iter(shown()), None)


def remember(state):
    """Called whenever material_index is set."""
    mats = bpy.data.materials
    if mats:
        state.material_uid = mats[min(state.material_index, len(mats) - 1)].session_uid


_picks = []             # Blender needs Python to keep hold of dynamic enum strings


def pick_items(self, context):
    """For the drop-down. Not a list of materials: that makes Blender draw a picture of every one in the project."""
    global _picks
    new = [(m.name, m.name, f"Used {m.users} times" if m.users else "Not used", 'LINKED' if m.library else 'MATERIAL', n)
           for n, m in enumerate(bpy.data.materials) if not m.get(material.DELETED)] or [('NONE', "No materials", "", 0, 0)]
    if new != _picks:
        _picks = new
    return _picks


def pick_get(self):
    mat = chosen(self)
    return list(bpy.data.materials).index(mat) if mat else 0


def pick_set(self, value):
    self.material_index = value


def choose_first(context):
    first = next(iter(shown()), None)
    ops.state(context).material_uid = first.session_uid if first else 0


# Compare stored settings, including nested structures like ramps and image users.
# Shared IDs (images, node groups, objects) must be the very same data-block.
def _value(value):
    if isinstance(value, bpy.types.ID):
        return value.as_pointer()
    if isinstance(value, (str, int, float, type(None))):
        return value
    if isinstance(value, set):
        return frozenset(value)
    if hasattr(value, "bl_rna"):
        return _settings(value)
    if isinstance(value, dict) or hasattr(value, "to_dict"):
        return tuple(sorted((k, _value(v)) for k, v in value.items()))
    return tuple(_value(v) for v in value)


def _settings(item, skip=()):
    values = []
    for prop in item.bl_rna.properties:
        key = prop.identifier
        if key == "rna_type" or key in skip or (prop.is_runtime and key != "cycles"):
            continue
        if prop.is_readonly and prop.type not in {'POINTER', 'COLLECTION'}:
            continue
        value = getattr(item, key)
        # Collections such as curve points can have repeated or empty names.
        # Compare them in order, including the contents of each point.
        values.append((key, tuple(_value(x) for x in value) if prop.type == 'COLLECTION' else _value(value)))
    try:
        custom = item.items()
    except (TypeError, AttributeError):     # some nested structures have no ID properties
        custom = ()
    return (item.bl_rna.identifier, tuple(values), tuple(sorted((k, _value(v)) for k, v in custom)))


_ID = set(bpy.types.ID.bl_rna.properties.keys()) | {"animation_data"}
_NODE_UI = {"location", "location_absolute", "width", "width_hidden", "height", "dimensions",
            "select", "show_options", "show_preview", "show_texture", "hide", "parent", "internal_links",
            "inputs", "outputs", "color", "use_custom_color"}
# "enabled" is refreshed lazily by Blender, so a fresh copy can differ from its source
_SOCKET = {"node", "links", "hide", "hide_value", "show_expanded", "enabled"}


def signature(mat):
    tree = mat.node_tree
    if mat.animation_data or mat.grease_pencil or (tree and tree.animation_data):
        return None
    base = _settings(mat, _ID | {"node_tree", "texture_paint_images", "texture_paint_slots",
                                "paint_active_slot", "paint_clone_slot"})
    if not tree:
        return (base,)
    nodes = []
    for node in tree.nodes:
        if not node.bl_idname.startswith(("ShaderNode", "Node")) or node.type in {'CUSTOM', 'UNDEFINED', 'SCRIPT'}:
            return None
        nodes.append((node.name, _settings(node, _NODE_UI),
                      tuple(_settings(s, _SOCKET) for s in node.inputs),
                      tuple(_settings(s, _SOCKET) for s in node.outputs)))
    links = tuple(sorted((l.from_node.name, l.from_socket.identifier, l.to_node.name,
                          l.to_socket.identifier, l.is_muted) for l in tree.links))
    return base, _value(dict(tree.items())), tuple(sorted(nodes)), links


def changes(merge):
    """Snapshot names and usage for the dialog. Recompute before committing."""
    mats = [m for m in bpy.data.materials if disposable(m)]
    users = bpy.data.user_map()
    if not merge:
        return [(m.name, "", 0) for m in mats if not m.users and not users.get(m)]
    found, result = {}, []
    for mat in sorted(mats, key=lambda m: (bool(re.search(r"\.\d{3,}$", m.name)), m.name)):
        if any(not editable(u) for u in users.get(mat, ())):
            continue
        try:
            key = signature(mat)
        except (TypeError, ValueError, AttributeError, RuntimeError):
            continue     # unsupported settings are never evidence of a match
        if key is not None:
            keep = found.setdefault(key, mat)
            if keep != mat:
                result.append((mat.name, keep.name, mat.users))
    return result


class MATGEN_OT_select_users(bpy.types.Operator):
    bl_idname = "materials_gen.select_users"
    bl_label = "Select Objects"
    bl_description = "Select visible, selectable objects using this material in any slot"
    bl_options = {'UNDO'}

    @classmethod
    def poll(cls, context):
        return context.mode == 'OBJECT' and current(context) is not None

    def execute(self, context):
        mat = current(context)
        matches = [o for o in context.selectable_objects if any(s.material == mat for s in o.material_slots)]
        if not matches:
            self.report({'INFO'}, "No selectable objects use this material")
            return {'CANCELLED'}
        for ob in context.selected_objects:
            ob.select_set(False)
        for ob in matches:
            ob.select_set(True)
        context.view_layer.objects.active = matches[0]
        self.report({'INFO'}, f"Selected {len(matches)} objects")
        return {'FINISHED'}


class MATGEN_OT_rename(bpy.types.Operator):
    bl_idname = "materials_gen.rename"
    bl_label = "Rename"
    bl_description = "Change this material's name everywhere it is used"
    bl_options = {'UNDO'}
    name: StringProperty(name="Name", options={'SKIP_SAVE'})

    @classmethod
    def poll(cls, context):
        mat = current(context)
        return mat is not None and editable(mat)

    def invoke(self, context, event):
        self.original = current(context)
        self.name = self.original.name
        return context.window_manager.invoke_props_dialog(self)

    def execute(self, context):
        mat = current(context)
        if not mat or not editable(mat) or mat != getattr(self, "original", mat):
            self.report({'WARNING'}, "Select the material again")
            return {'CANCELLED'}
        if not self.name.strip():
            self.report({'ERROR'}, "Enter a material name")
            return {'CANCELLED'}
        mat.name = self.name.strip()
        ops.state(context).material_index = list(bpy.data.materials).index(mat)
        return {'FINISHED'}


class _OnCurrent:
    """Works on the material chosen in the sidebar."""
    bl_options = {'UNDO'}

    @classmethod
    def poll(cls, context):
        if current(context) is None:
            cls.poll_message_set("Choose a material first")
            return False
        return True


def _can_hold(ob):
    return ob.type in ops.TYPES and ob.data is not None and not ob.get(material.DECAL) and ob.is_editable and ob.data.is_editable


class MATGEN_OT_put(_OnCurrent, bpy.types.Operator):
    bl_idname = "materials_gen.put"
    bl_label = "Put on Selected"
    bl_description = "Put this material on the selected objects, or on the selected faces in Edit Mode"

    def execute(self, context):
        mat, n, done = current(context), 0, set()
        if mat not in shown():
            self.report({'ERROR'}, f"'{mat.name}' is not made for objects. Choose a ball")
            return {'CANCELLED'}
        if context.mode == 'EDIT_MESH':
            for ob in context.objects_in_mode_unique_data:
                if _can_hold(ob) and ops.has_faces(ob) and ops.put_on_faces(ob, mat):
                    material.sync_normals(ob)
                    n += 1
        else:
            for ob in context.selected_objects:
                if not _can_hold(ob):
                    continue
                # objects that share a mesh also share its slots: touch those once
                if ob.data not in done or any(s.link == 'OBJECT' for s in ob.material_slots):
                    ops.put_on_object(ob, mat, ops.state(context).target)
                done.add(ob.data)
                n += 1
            for ob in context.selected_objects:
                material.sync_normals(ob)
        if not n:
            self.report({'ERROR'}, "Select an object, or faces in Edit Mode")
            return {'CANCELLED'}
        self.report({'INFO'}, f"{mat.name} on {n} object{'s' * (n != 1)}")
        return {'FINISHED'}


class MATGEN_OT_take_off(_OnCurrent, bpy.types.Operator):
    bl_idname = "materials_gen.take_off"
    bl_label = "Remove from Selected"
    bl_description = "Take this material off the selected objects. It stays in the project"

    def execute(self, context):
        mat, n = current(context), 0
        for ob in {*context.selected_objects, *context.objects_in_mode}:
            if not _can_hold(ob):
                continue
            slots = [s for s in ob.material_slots if s.material == mat]
            for s in slots:
                s.material = None
            if slots:
                material.sync_normals(ob)
                n += 1
        if not n:
            self.report({'ERROR'}, f"No selected object uses '{mat.name}'")
            return {'CANCELLED'}
        self.report({'INFO'}, f"Removed from {n} object{'s' * (n != 1)}")
        return {'FINISHED'}


class MATGEN_OT_duplicate(_OnCurrent, bpy.types.Operator):
    bl_idname = "materials_gen.duplicate"
    bl_label = "Duplicate"
    bl_description = "Make a copy that you can change without changing this one"

    def execute(self, context):
        layers.pack_masks()
        mat = current(context).copy()
        layers.own_masks(mat)
        if mat.asset_data:
            mat.asset_clear()
        ops.state(context).material_index = list(bpy.data.materials).index(mat)
        self.report({'INFO'}, f"Made {mat.name}")
        return {'FINISHED'}


class MATGEN_OT_replace(_OnCurrent, bpy.types.Operator):
    bl_idname = "materials_gen.replace"
    bl_label = "Replace Everywhere…"
    bl_description = "Use another material wherever this one is used"
    other: StringProperty(name="Use Instead", options={'SKIP_SAVE'})

    def invoke(self, context, event):
        self.original = current(context)
        return context.window_manager.invoke_props_dialog(self, confirm_text="Replace")

    def draw(self, context):
        self.layout.label(text=f"Replace '{self.original.name}' everywhere with:")
        self.layout.prop_search(self, "other", bpy.data, "materials", text="")

    def execute(self, context):
        mat, new = current(context), bpy.data.materials.get(self.other)
        if new is None or new == mat or getattr(new, "is_grease_pencil", False) or mat != getattr(self, "original", mat):
            self.report({'ERROR'}, "Choose another material")
            return {'CANCELLED'}
        obs = [o for o in bpy.data.objects if any(s.material == mat for s in o.material_slots)]
        mat.user_remap(new)
        for ob in obs:
            material.sync_normals(ob)
        ops.state(context).material_index = list(bpy.data.materials).index(new)
        self.report({'INFO'}, f"{new.name} is now on {len(obs)} object{'s' * (len(obs) != 1)}")
        return {'FINISHED'}


class MATGEN_OT_delete_material(_OnCurrent, bpy.types.Operator):
    bl_idname = "materials_gen.delete"
    bl_label = "Delete from Project…"
    bl_description = "Delete this material from the .blend. Asks first when it is used"

    @classmethod
    def poll(cls, context):
        if not super().poll(context):
            return False
        if not editable(current(context)):
            cls.poll_message_set("This material is linked from another file")
            return False
        return True

    def invoke(self, context, event):
        mat = current(context)
        self.original = mat
        n = sum(any(s.material == mat for s in o.material_slots) for o in bpy.data.objects)
        if not n and not mat.users:
            return self.execute(context)
        what = f"{n} object{'s use' if n != 1 else ' uses'} it and will have no material" if n else "Something in the project still uses it"
        return context.window_manager.invoke_confirm(self, event, title=f"Delete '{mat.name}'?", message=what + ".",
                                                     confirm_text="Delete", icon='WARNING')

    def execute(self, context):
        mat = current(context)
        if mat != getattr(self, "original", mat):
            self.report({'WARNING'}, "Choose the material again")
            return {'CANCELLED'}
        name = mat.name
        obs = [o for o in bpy.data.objects if any(s.material == mat for s in o.material_slots)]
        material.remove(mat)
        for ob in obs:
            material.sync_normals(ob)
        choose_first(context)
        self.report({'INFO'}, f"Deleted {name}")
        return {'FINISHED'}


class MATGEN_OT_cleanup(bpy.types.Operator):
    bl_idname = "materials_gen.cleanup"
    bl_label = "Review Materials"
    bl_description = "Review local materials before deleting or merging. Assets and fake users are kept"
    bl_options = {'UNDO'}
    merge: BoolProperty(options={'HIDDEN', 'SKIP_SAVE'})
    confirmed: BoolProperty(options={'HIDDEN', 'SKIP_SAVE'})
    page: IntProperty(name="Page", default=1, min=1, options={'SKIP_SAVE'})

    @classmethod
    def poll(cls, context):
        return context.mode == 'OBJECT' and bool(bpy.data.materials)

    def invoke(self, context, event):
        self.plan = changes(self.merge)
        if not self.plan:
            self.report({'INFO'}, "No matching duplicates found" if self.merge else "No unused materials found")
            return {'CANCELLED'}
        self.confirmed = True
        return context.window_manager.invoke_props_dialog(self, width=520)

    def draw(self, context):
        layout = self.layout
        action = "Merge duplicates" if self.merge else "Delete unused"
        layout.label(text=f"{action} ({len(self.plan)})?", icon='QUESTION')
        pages = (len(self.plan) + 9) // 10
        start = (min(self.page, pages) - 1) * 10
        if pages > 1:
            layout.prop(self, "page", text=f"Page (1–{pages})")
        if self.merge:
            layout.label(text="Remove (users)   →   Keep and use instead")
        for old, keep, count in self.plan[start:start + 10]:
            layout.label(text=f"{old} ({count})  →  {keep}" if keep else old)

    def execute(self, context):
        if not self.confirmed:
            self.report({'WARNING'}, "Review the changes in More Tools first")
            return {'CANCELLED'}
        plan = changes(self.merge)
        if not plan or plan != getattr(self, "plan", plan):
            self.report({'WARNING'}, "Materials changed. Review them again")
            return {'CANCELLED'}
        local = {m.name: m for m in bpy.data.materials if disposable(m)}
        done = 0
        try:
            for old, keep, count in plan:
                mat = local[old]
                if keep:
                    mat.user_remap(local[keep])
                material.remove(mat)
                done += 1
        except (RuntimeError, KeyError, TypeError) as exc:
            self.report({'WARNING'}, f"Stopped after {done} materials. {exc}")
            return {'FINISHED'}     # keep undo available even for a partial remap
        choose_first(context)
        self.report({'INFO'}, f"{'Merged' if self.merge else 'Deleted'} {done} materials")
        return {'FINISHED'}


classes = (MATGEN_OT_select_users, MATGEN_OT_rename, MATGEN_OT_put, MATGEN_OT_take_off,
           MATGEN_OT_duplicate, MATGEN_OT_replace, MATGEN_OT_delete_material, MATGEN_OT_cleanup)
register, unregister = bpy.utils.register_classes_factory(classes)
