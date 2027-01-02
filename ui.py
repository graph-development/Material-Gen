import bpy

from . import bake, balls, brands, brushes, decals, effects, layers, library, links, material, ops, storage, textures, title_buttons
from . import gt_updates
from .generators import CATEGORIES, CLEAR, EFFECT_LIGHT, EFFECT_MAIN, MAIN, MASKS, TAG, UNUSED

WEAR_MAIN = ("Edge Wear", "Dust", "Grime")


class _Panel:
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = balls.TAB


class _MaterialPanel(_Panel):
    """Sections that edit the active material. The sliders ARE the node sockets,
    so dragging one only changes a number: no rebuild, and undo and keyframes work."""

    @classmethod
    def poll(cls, context):
        mat = ops.active_material(context)
        return mat is not None and not (cls.surface_only and material.is_volume(mat))

    surface_only = False        # True: hidden for fog, which has no surface

    def sliders(self, node, names, layout=None):
        col = (layout or self.layout).column()
        col.use_property_split = True
        for name in names:
            s = node.inputs.get(name)
            if s is None:
                continue
            if s.is_linked:
                col.label(text=f"{name}: driven by a node", icon='LINKED')
            else:
                row = col.row(align=True)
                row.prop(s, "default_value", text=name)
                if s.type == 'RGBA' and brands.brands and name.startswith("Color "):
                    row.context_string_set("materials_gen_socket", name)
                    row.popover("MATGEN_PT_brand_pick", text="", icon='COLOR')


class MATGEN_PT_browser(_Panel, bpy.types.Panel):
    bl_label = "Material Gen"

    def draw_header_preset(self, context):
        row = self.layout.row(align=True)
        title_buttons.draw(row, links.HELP_URL, links.GUIDE_URL)

    def draw(self, context):
        st, layout = ops.state(context), self.layout
        gt_updates.draw_notice(layout)
        layout.row(align=True).prop(st, "tab", expand=True)
        if st.tab == 'LIBRARY':
            col = layout.column(align=True)
            col.prop(st, "category", text="")
            col.prop(st, "search", text="", icon='VIEWZOOM')
        balls.place(layout, context)

        ob = context.object
        if context.mode != 'EDIT_MESH' and ob and len(ob.material_slots) > 1:
            layout.template_list("MATERIAL_UL_matslots", "materials_gen", ob, "material_slots",
                                 ob, "active_material_index", rows=2)
        big = layout.row(align=True)
        big.scale_y = 1.6
        big.operator("materials_gen.apply" if st.tab == 'LIBRARY' else "materials_gen.put", icon='MATERIAL',
                     text="Put on Selected Faces" if context.mode == 'EDIT_MESH' else "Put on Selected")
        big.menu("MATGEN_MT_preset" if st.tab == 'LIBRARY' else "MATGEN_MT_ball", text="", icon='DOWNARROW_HLT')


class MATGEN_PT_options(_Panel, bpy.types.Panel):
    bl_label = "Options"
    bl_parent_id = "MATGEN_PT_browser"
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        st, layout = ops.state(context), self.layout
        if context.mode != 'EDIT_MESH':
            layout.row(align=True).prop(st, "target", expand=True)
        col = layout.column(align=True)
        col.prop(st, "apply_on_click")
        col.prop(st, "unique")


class MATGEN_PT_brand(_Panel, bpy.types.Panel):
    bl_label = "Brand Colors"
    bl_parent_id = "MATGEN_PT_browser"
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        st, layout = ops.state(context), self.layout
        if brands.trouble:
            layout.label(text=brands.trouble, icon='ERROR')
        row = layout.row(align=True)
        if brands.brands:
            row.prop(st, "brand", text="")
        row.operator("materials_gen.brand_new", text="" if brands.brands else "New Brand", icon='ADD')
        if not brands.brands:
            return
        row.operator("materials_gen.brand_delete", text="", icon='TRASH')
        row = layout.row(align=True)
        for c in st.brand_colors:
            row.prop(c, "value", text="")
        row.operator("materials_gen.brand_color_add", text="", icon='ADD')
        row.operator("materials_gen.brand_color_remove", text="", icon='REMOVE')
        row = layout.row(align=True)
        row.scale_y = 1.3
        row.operator("materials_gen.brand_use", icon='COLOR').step = 0
        row.operator("materials_gen.brand_use", text="", icon='FILE_REFRESH').step = 1
        found = brands.active(context)[1]
        if found and found[0].name == "Base Color":
            draw_swatches(layout, st, "Base Color")


def draw_swatches(layout, st, socket):
    grid = layout.grid_flow(row_major=True, columns=5, even_columns=True, align=True)
    for n, code in enumerate(brands.brands.get(st.brand, ())):
        op = grid.operator("materials_gen.brand_set", text="", icon_value=brands.icon(code))
        op.index, op.socket = n, socket


class MATGEN_PT_brand_pick(bpy.types.Panel):
    """Opens from the button beside a color."""
    bl_label = "Brand Color"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'HEADER'
    bl_options = {'INSTANCED'}
    bl_ui_units_x = 9

    def draw(self, context):
        st, socket = ops.state(context), getattr(context, "materials_gen_socket", "")
        self.layout.label(text=f"{st.brand}  →  {socket}")
        draw_swatches(self.layout, st, socket)


def layer_name(index, node):
    name = node.label.removeprefix("MG ") or node.node_tree.name
    return f"Layer {index}: {name}" if index else f"Base: {name}"


class MATGEN_MT_copy_mask(bpy.types.Menu):
    bl_label = "Copy Mask"
    bl_description = "Give another layer the mask of this one"

    def draw(self, context):
        index, nodes = ops.chosen(context)[0], material.generators_in(ops.active_material(context))
        for n in range(len(nodes) - 1, 0, -1):
            if n != index:
                self.layout.operator("materials_gen.mask_copy", text="To " + layer_name(n, nodes[n])).target = n


class MATGEN_PT_layers(_MaterialPanel, bpy.types.Panel):
    surface_only = True
    bl_label = "Layers"
    bl_parent_id = "MATGEN_PT_adjust"
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        layout, mat = self.layout, ops.active_material(context)
        if not material.is_current(mat):
            layout.operator("materials_gen.update_material", icon='FILE_REFRESH')
            return
        index, _, mix = ops.chosen(context)
        row = layout.row()
        stack = row.column(align=True)
        nodes = material.generators_in(mat)
        for n in reversed(range(len(nodes))):       # top layer first, as you see it
            stack.operator("materials_gen.layer_select", text=layer_name(n, nodes[n]), depress=n == index).index = n
        if len(nodes) > 1:
            side = row.column(align=True)
            side.operator("materials_gen.layer_move", text="", icon='TRIA_UP').up = True
            side.operator("materials_gen.layer_move", text="", icon='TRIA_DOWN').up = False
            side.operator("materials_gen.layer_remove", text="", icon='X')
        row = layout.row(align=True)
        row.operator("materials_gen.layer_add", icon='ADD').mask = 'NOISE'
        row.operator("materials_gen.layer_replace", icon='UV_SYNC_SELECT')
        if len(nodes) > 1:
            row = layout.row(align=True)
            solo = material.solo_of(mat) is not None
            row.operator("materials_gen.layer_solo", icon='SOLO_ON' if solo else 'SOLO_OFF', depress=solo)
            sub = row.row(align=True)
            sub.enabled = mix is not None and len(nodes) > 2
            sub.menu("MATGEN_MT_copy_mask", icon='COPYDOWN')
        if mix is None:
            return

        box = layout.box()
        box.label(text="Where this layer shows")
        kind = layers.mask_type(mix)
        grid = box.grid_flow(row_major=True, columns=2, even_columns=True, align=True)
        for key, (label, _, _) in layers.TYPES.items():
            grid.operator("materials_gen.mask_type", text=label, depress=key == kind).kind = key
        if kind == 'PAINTED':
            if context.mode == 'PAINT_TEXTURE':
                box.operator("materials_gen.mask_done", icon='CHECKMARK')
                grid = box.grid_flow(row_major=True, columns=2, even_columns=True, align=True)
                for key, (label, _) in brushes.KINDS.items():
                    grid.operator("materials_gen.mask_brush", text=label, depress=key == brushes.active(context)).kind = key
                box.prop(*brushes.size(context), text="Size")
            else:
                box.operator("materials_gen.mask_paint", icon='BRUSH_DATA')
            if material.mask_node(mat, mix):
                row = box.row(align=True)
                row.operator("materials_gen.mask_fill", text="Fill").value = 'WHITE'
                row.operator("materials_gen.mask_fill", text="Clear").value = 'BLACK'
        self.sliders(mix, ("Coverage", "Softness", "Breakup", "Thickness", "Opacity"), box)


class MATGEN_PT_mask(_MaterialPanel, bpy.types.Panel):
    surface_only = True
    bl_label = "Mask Details"
    bl_parent_id = "MATGEN_PT_layers"
    bl_options = {'DEFAULT_CLOSED'}

    @classmethod
    def poll(cls, context):
        return super().poll(context) and ops.chosen(context)[2] is not None

    def draw(self, context):
        mix = ops.chosen(context)[2]
        self.sliders(mix, ("Mask Scale", "Reach", "Invert"))
        self.layout.label(text="Blend several masks")
        self.sliders(mix, MASKS)


class MATGEN_PT_adjust(_MaterialPanel, bpy.types.Panel):
    bl_label = "Edit Material"

    def draw(self, context):
        mat = ops.active_material(context)
        index, node, _ = ops.chosen(context)
        layout = self.layout
        row = layout.row(align=True)
        row.prop(mat, "name", text="", icon='MATERIAL')
        row.operator("materials_gen.reset", text="", icon='LOOP_BACK')
        if not material.is_current(mat):
            layout.operator("materials_gen.update_material", icon='FILE_REFRESH')
        if material.layers_of(mat):
            layout.label(text=layer_name(index, node), icon='RENDERLAYERS')
        unused = UNUSED.get(node.node_tree.get(TAG), ())
        self.sliders(node, [n for n in MAIN if n not in unused])
        self.sliders(node, ("Speed", "Density", "Sweep Position"))        # only some materials have these
        layout.operator("materials_gen.random_seed", icon='FILE_REFRESH')
        uv = node.inputs["Use UV"].default_value > 0.5
        row = layout.row(align=True)
        row.enabled = not material.is_volume(mat)
        row.operator("materials_gen.coords", text="Object", depress=not uv).mode = 'OBJECT'
        row.operator("materials_gen.coords", text="UV", depress=uv).mode = 'UV'
        ob = context.object
        if uv and ob.type == 'MESH' and not ob.data.uv_layers:
            layout.label(text="This mesh has no UV map", icon='ERROR')
        sc = context.scene
        if 'TOON' in material.signature(mat) and sc.view_settings.view_transform != 'Standard':
            box = layout.box()
            box.label(text="Film look makes toon colors pale", icon='INFO')
            box.operator("materials_gen.true_colors")
        if (CLEAR.intersection(material.signature(mat)) and 'EEVEE' in sc.render.engine
                and not sc.eevee.use_raytracing):
            box = layout.box()
            box.label(text="EEVEE glass needs raytracing", icon='INFO')
            box.prop(sc.eevee, "use_raytracing", text="Turn On Raytracing", toggle=True)
        if CLEAR.intersection(material.signature(mat)) and 'EEVEE' in sc.render.engine:
            layout.prop(mat, "use_raytrace_refraction", text="See Through in EEVEE")
        if material.is_volume(mat):
            if ob.type == 'MESH' and min(ob.dimensions) < 1e-4:
                layout.label(text="Fog needs a closed object, such as a cube", icon='ERROR')
            if 'EEVEE' in sc.render.engine:
                layout.prop(sc.eevee, "volumetric_tile_size", text="Fog Detail")
        if material.is_volume(mat) and sc.render.engine == 'CYCLES' and sc.cycles.volume_bounces < 2:
            box = layout.box()
            box.label(text="Too dark? Let light bounce in the fog", icon='INFO')
            box.prop(sc.cycles, "volume_bounces")
        if len(context.selected_objects) > 1:
            layout.operator("materials_gen.copy_settings", icon='COPYDOWN')


class MATGEN_PT_finish(_MaterialPanel, bpy.types.Panel):
    bl_label = "Colors & Finish"
    bl_parent_id = "MATGEN_PT_adjust"
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        index, node, _ = ops.chosen(context)
        if material.layers_of(ops.active_material(context)):
            self.layout.label(text=layer_name(index, node), icon='RENDERLAYERS')
        names = [s.name for s in node.inputs if s.name not in MAIN + ("Use UV", "Displacement")
                 + UNUSED.get(node.node_tree.get(TAG), ())]
        self.sliders(node, sorted(names, key=lambda n: not n.startswith("Color")))


class MATGEN_PT_weathering(_MaterialPanel, bpy.types.Panel):
    surface_only = True
    bl_label = "Weathering"
    bl_parent_id = "MATGEN_PT_adjust"
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        self.sliders(material.nodes_of(ops.active_material(context))[1],
                     (*WEAR_MAIN, "Edge Color", "Edge Metallic", "Edge Width", "Curvature", "Dust Color", "Wear Scale"))


class MATGEN_PT_displacement(_MaterialPanel, bpy.types.Panel):
    surface_only = True
    bl_label = "Displacement"
    bl_parent_id = "MATGEN_PT_adjust"
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        layout, ob = self.layout, context.object
        mat = ops.active_material(context)
        if not material.is_current(mat):
            layout.operator("materials_gen.update_material", icon='FILE_REFRESH')
            return
        on = mat.displacement_method != 'BUMP'
        layout.operator("materials_gen.displacement", depress=on, icon='MOD_DISPLACE')
        if not on:
            return
        self.sliders(material.nodes_of(mat)[0], ("Displacement",))
        if ob.type != 'MESH':
            return
        if material.lacks_normals(ob):      # e.g. the material was linked to another object by hand
            layout.operator("materials_gen.update_material", text="Fix Edges and Pattern", icon='ERROR')
        mod = ops.subdivision(ob)
        if mod is None:
            layout.label(text="Needs a dense mesh", icon='INFO')
            layout.operator("materials_gen.subdivide", icon='MOD_SUBSURF')
        else:
            row = layout.row(align=True)
            row.prop(mod, "levels", text="View")
            row.prop(mod, "render_levels", text="Render")


class MATGEN_PT_effects(_MaterialPanel, bpy.types.Panel):
    surface_only = True
    bl_label = "Film, Caustics & Outline"
    bl_parent_id = "MATGEN_PT_adjust"
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        layout, mat, ob = self.layout, ops.active_material(context), context.object
        fx = material.effects_of(mat)
        for kind, label, names in (('FILM', "Thin Film", EFFECT_MAIN), ('CAUSTICS', "Caustic Light", EFFECT_LIGHT)):
            on = effects.is_on(mat, kind)
            layout.operator("materials_gen.effect", text=label, depress=on).kind = kind
            if on:
                self.sliders(fx, names)
        if effects.clear(ob) and hasattr(ob, "cycles"):
            layout.operator("materials_gen.real_caustics", text="Real Caustics (Cycles)", depress=ob.cycles.is_caustics_caster)
        mod = effects.outline_of(ob) if ob.type == 'MESH' else None
        layout.operator("materials_gen.outline", depress=mod is not None)
        if mod:
            col = layout.column()
            col.use_property_split = True
            col.prop(*effects.thickness(mod), text="Thickness")
            ink = effects.ink_of(mod)
            if ink:
                col.prop(ink, "default_value", text="Ink")


class MATGEN_PT_decals(_Panel, bpy.types.Panel):
    bl_label = "Decals"
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        layout, ob = self.layout, context.object
        row = layout.row()
        row.scale_y = 1.3
        row.operator("materials_gen.decal_add", text="Your Image", icon='FILE_IMAGE').kind = 'IMAGE'
        grid = layout.grid_flow(row_major=True, columns=2, even_columns=True, align=True)
        for key, (label, _) in decals.KINDS.items():
            grid.operator("materials_gen.decal_add", text=label).kind = key
        mod = decals.modifier(ob) if decals.is_decal(ob) else None
        if mod is None:
            return
        row = layout.row(align=True)
        row.prop(ob, "name", text="", icon='IMAGE_DATA')
        row.operator("materials_gen.decal_delete", text="", icon='TRASH')
        layout.operator("materials_gen.decal_move", text="Move", icon='ARROW_LEFTRIGHT')
        col = layout.column()
        col.use_property_split = True
        for name in ("Size", "Turn", "Lift"):
            col.prop(*effects.slider(mod, name), text=name)
        look = decals.shader(ob)
        if look:
            for name in decals.LOOK:
                col.prop(look.inputs[name], "default_value", text=name)


class MATGEN_PT_tools(_Panel, bpy.types.Panel):
    bl_label = "More Tools"
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        pass


class MATGEN_PT_textures(_Panel, bpy.types.Panel):
    bl_label = "Image Textures"
    bl_parent_id = "MATGEN_PT_tools"
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        layout = self.layout
        layout.operator("materials_gen.textures", icon='FILE_FOLDER')
        sockets = textures.controls(context)
        if sockets:
            scale, switch, strength = sockets
            layout.prop(scale, "default_value", text="Scale")
            on = switch.default_value > .5
            layout.operator("materials_gen.anti_tile", depress=on)
            if on:
                layout.prop(strength, "default_value", text="Strength", slider=True)


class MATGEN_PT_manager(_Panel, bpy.types.Panel):
    bl_label = "Clean Up Project"
    bl_parent_id = "MATGEN_PT_tools"
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        layout = self.layout
        col = layout.column(align=True)
        col.prop(ops.state(context), "material_pick", text="")
        row = col.row(align=True)
        row.operator("materials_gen.select_users")
        row.operator("materials_gen.rename")
        col = layout.column(align=True)
        col.operator("materials_gen.cleanup", text="Find Duplicates", icon='VIEWZOOM').merge = True
        col.operator("materials_gen.cleanup", text="Delete Unused", icon='TRASH').merge = False


class MATGEN_PT_bake(_Panel, bpy.types.Panel):
    bl_label = "Bake Maps"
    bl_parent_id = "MATGEN_PT_tools"
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        st, layout = context.scene.materials_gen_bake, self.layout
        layout.prop(st, "folder", text="")
        layout.row(align=True).prop(st, "size", expand=True)
        grid = layout.grid_flow(row_major=True, columns=2, even_columns=True, align=True)
        for key, spec in bake.MAPS.items():
            grid.prop(st, "map_" + key, text="AO" if key == 'AO' else spec[0], toggle=True)
        col = layout.column()
        col.use_property_split = True
        col.use_property_decorate = False
        col.row().prop(st, "format", expand=True)
        col.row().prop(st, "normal", expand=True)
        col.row().prop(st, "uv", expand=True)
        col.prop(st, "samples")
        col.prop(st, "orm")
        col.prop(st, "use_result")
        big = layout.row()
        big.scale_y = 1.4
        big.operator("materials_gen.bake", icon='RENDER_STILL')
        layout.separator()
        col = layout.column()
        col.use_property_split = True
        col.use_property_decorate = False
        col.prop(st, "repeat")
        layout.operator("materials_gen.seamless", icon='TEXTURE')


class MATGEN_PT_presets(_Panel, bpy.types.Panel):
    bl_label = "My Presets"
    bl_parent_id = "MATGEN_PT_tools"
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        if library.trouble:
            self.layout.label(text=library.trouble, icon='ERROR')
        col = self.layout.column(align=True)
        row = col.row(align=True)
        row.operator("materials_gen.save_preset", icon='ADD')
        row.operator("materials_gen.delete_preset", text="", icon='TRASH')
        row = col.row(align=True)
        row.operator("materials_gen.export_pack", text="Export Pack", icon='EXPORT')
        row.operator("materials_gen.import_pack", text="Import Pack", icon='IMPORT')


classes = (MATGEN_PT_browser, MATGEN_PT_options, MATGEN_PT_brand, MATGEN_PT_brand_pick, MATGEN_PT_adjust, MATGEN_PT_finish,
           MATGEN_MT_copy_mask, MATGEN_PT_layers, MATGEN_PT_mask, MATGEN_PT_weathering, MATGEN_PT_effects, MATGEN_PT_displacement, MATGEN_PT_decals,
           MATGEN_PT_tools, MATGEN_PT_presets, MATGEN_PT_textures, MATGEN_PT_bake, MATGEN_PT_manager)
register, unregister = bpy.utils.register_classes_factory(classes)
