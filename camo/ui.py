import bpy

from . import palettes, preview
from .props import OUTPUT_SIZES


class CAMOLAB_UL_colors(bpy.types.UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        row = layout.row(align=True)
        sw = row.row(align=True)
        sw.ui_units_x = 1.6
        sw.prop(item, "color", text="")
        hx = row.row(align=True)
        hx.ui_units_x = 3.6
        hx.prop(item, "hex", text="")
        row.prop(item, "weight", text="", slider=True)
        row.prop(item, "transparent", text="", icon='HIDE_ON' if item.transparent else 'HIDE_OFF',
                 emboss=False)


def _settings(context):
    return context.scene.camo_lab


# -------------------------------------------------------------- panel bodies

def draw_main(self, context):
    props = _settings(context)
    layout = self.layout

    box = layout.box()
    col = box.column(align=True)
    iid = preview.icon_id()
    if iid and props.colors:
        col.template_icon(icon_value=iid, scale=11)
    else:
        col.label(text="Preview appears here", icon='TEXTURE')
    sub = col.row()
    sub.alignment = 'CENTER'
    sub.enabled = False
    w, h = props.output_size(context)
    sub.label(text=preview.info["text"] or f"{w}×{h}px")

    row = layout.row(align=True)
    row.prop(props, "seed")
    row.operator("camo_lab.new_seed", text="", icon='FILE_REFRESH')
    row.operator("camo_lab.reset", text="", icon='LOOP_BACK')

    if not props.colors:
        layout.label(text="No colours yet: pick a palette below", icon='INFO')

    row = layout.row(align=True)
    row.prop(props, "live_preview", text="Live Preview", toggle=True, icon='HIDE_OFF')
    row.operator("camo_lab.refresh_preview", text="", icon='FILE_REFRESH')
    big = layout.row()
    big.scale_y = 1.7
    big.operator("camo_lab.generate", text="Generate", icon='IMAGE_DATA')


def draw_pattern(self, context):
    props = _settings(context)
    col = self.layout.column(align=False)
    col.use_property_split = True
    col.use_property_decorate = False
    for key in ("pixel_size", "spot_size", "solidity", "merge", "edge_passes", "noise"):
        col.prop(props, key, slider=True)
    col.prop(props, "tileable")


def draw_symmetry(self, context):
    props = _settings(context)
    layout = self.layout
    layout.row(align=True).prop(props, "symmetry", expand=True)
    layout.label(text="Flip Generated")
    row = layout.row(align=True)
    op = row.operator("camo_lab.flip", text="Flip H", icon='ARROW_LEFTRIGHT', depress=props.flip_h)
    op.axis = 'H'
    op = row.operator("camo_lab.flip", text="Flip V", icon='EVENT_DOWN_ARROW', depress=props.flip_v)
    op.axis = 'V'


def draw_colors(self, context):
    props = _settings(context)
    layout = self.layout
    row = layout.row(align=True)
    row.prop(props, "palette", text="")
    row = layout.row(align=True)
    row.operator("camo_lab.palette_save", text="Save", icon='ADD')
    row.operator("camo_lab.palette_delete", text="", icon='X')
    row.operator("camo_lab.palette_export", text="Export", icon='EXPORT')
    row.operator("camo_lab.palette_import", text="Import", icon='IMPORT')

    row = layout.row()
    row.template_list("CAMOLAB_UL_colors", "", props, "colors", props, "colors_index",
                      rows=max(3, min(len(props.colors), 8)))
    side = row.column(align=True)
    side.operator("camo_lab.color_add", text="", icon='ADD')
    side.operator("camo_lab.color_remove", text="", icon='REMOVE')
    side.separator()
    side.operator("camo_lab.color_move", text="", icon='TRIA_UP').direction = 'UP'
    side.operator("camo_lab.color_move", text="", icon='TRIA_DOWN').direction = 'DOWN'

    total = sum(c.weight for c in props.colors)
    if props.colors:
        r = layout.row()
        r.enabled = False
        r.label(text=f"Weights total {total}% (used as proportions)")


def draw_holes(self, context):
    props = _settings(context)
    layout = self.layout
    layout.operator("camo_lab.hole_add", text="Add Hole", icon='ADD')
    for i, hole in enumerate(props.holes):
        box = layout.box()
        head = box.row(align=True)
        head.prop(hole, "expanded", text="", emboss=False,
                  icon='DISCLOSURE_TRI_DOWN' if hole.expanded else 'DISCLOSURE_TRI_RIGHT')
        head.prop(hole, "enabled", text="")
        head.label(text=f"Hole {i + 1}")
        head.operator("camo_lab.hole_remove", text="", icon='X', emboss=False).index = i
        if not hole.expanded:
            continue
        col = box.column(align=False)
        col.active = hole.enabled
        col.use_property_split = True
        col.use_property_decorate = False
        for key in ("width", "height", "feather", "jagged", "offset_x", "offset_y"):
            col.prop(hole, key, slider=True)
        col.prop(hole, "invert")


def draw_output(self, context):
    props = _settings(context)
    layout = self.layout
    grid = layout.grid_flow(row_major=True, columns=3, even_columns=True, align=True)
    for key, (label, w, h) in OUTPUT_SIZES.items():
        grid.prop_enum(props, "output", key, text=label)
    col = layout.column(align=True)
    if props.output == 'CUSTOM':
        row = col.row(align=True)
        row.prop(props, "custom_width")
        row.prop(props, "custom_height")
    elif props.output == 'OBJECT':
        col.prop(props, "object_long_side")
    w, h = props.output_size(context)
    r = layout.row()
    r.enabled = False
    r.label(text=f"{w} × {h} px")

    layout.separator()
    col = layout.column()
    col.use_property_split = True
    col.use_property_decorate = False
    col.prop(props, "image_name")
    col.prop(props, "apply_material")
    sub = col.column()
    sub.active = props.apply_material
    sub.prop(props, "projection", expand=True)
    sub.prop(props, "tex_scale")
    layout.operator("camo_lab.save_image", text="Save PNG…", icon='FILE_IMAGE')


# -------------------------------------------------------------- panel classes per editor

SECTIONS = (
    ("PATTERN", "Pattern", draw_pattern, set()),
    ("SYMMETRY", "Symmetry", draw_symmetry, {'DEFAULT_CLOSED'}),
    ("COLORS", "Colors", draw_colors, set()),
    ("HOLES", "Holes / Vignette", draw_holes, {'DEFAULT_CLOSED'}),
    ("OUTPUT", "Output", draw_output, set()),
)


TAB = "Material Gen"


def _make(space):
    tag = space.split('_')[0]
    main_id = f"CAMOLAB_PT_{tag}_main"
    out = [type(main_id, (bpy.types.Panel,), {
        "bl_idname": main_id, "bl_label": "Camo Texture", "bl_space_type": space,
        "bl_region_type": 'UI', "bl_category": TAB, "draw": draw_main,
    })]
    for key, label, fn, opts in SECTIONS:
        pid = f"CAMOLAB_PT_{tag}_{key.lower()}"
        out.append(type(pid, (bpy.types.Panel,), {
            "bl_idname": pid, "bl_label": label, "bl_space_type": space,
            "bl_region_type": 'UI', "bl_category": TAB, "bl_parent_id": main_id,
            "bl_options": opts, "draw": fn,
        }))
    return out


# In the 3D View camo is a material in the library like any other (generators.build_camo).
# This makes flat, seamless PNG textures, so it lives where images are: the Image Editor.
classes = [CAMOLAB_UL_colors] + _make('IMAGE_EDITOR')


def register():
    for c in classes:
        bpy.utils.register_class(c)


def unregister():
    for c in reversed(classes):
        bpy.utils.unregister_class(c)
