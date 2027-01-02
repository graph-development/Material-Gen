"""The material balls in the sidebar. Drag a ball onto any object, or onto the selected faces in Edit Mode.

Blender has no panel item that can be dragged onto an object. So the panel keeps a space free, this file draws the
balls into it and catches the mouse there. Python is not told where a panel item ends up on the screen, so the four
corners of the space hold a small icon in a color of its own; `find` looks for them each time the sidebar is drawn,
and the balls are drawn over them.
"""

import time

import blf
import bpy
import bpy.utils.previews
import gpu
import numpy as np
from bpy.app.handlers import persistent
from bpy.props import EnumProperty
from bpy_extras import view3d_utils
from gpu_extras.batch import batch_for_shader
from mathutils import Vector

from . import library, manager, material, ops, props

TAB = "Material Gen"        # the sidebar tab
TILE, NAME, GAP, PAD, INFO, BAR = 44, 14, 5, 6, 20, 5   # in points; a tile grows to fill the width
MOST = 17                                               # height of the space in rows of buttons, at most
MARKS = (31 / 255, 43 / 255, 53 / 255), (53 / 255, 31 / 255, 45 / 255)     # upper corners, lower corners
LIVE = bpy.app.version >= (5, 2)    # older Blender can crash while it draws material pictures: use the library's there
MODES = {'OBJECT', 'EDIT_MESH'}
BACK, TILE_BACK = (.11, .11, .11, 1), (.2, .2, .2, 1)
ACCENT, TEXT, DIM = (.28, .45, .7, 1), (.92, .92, .92, 1), (.66, .66, .66, 1)

_marks = None               # the two corner icons
_hover = None               # (region pointer, what the mouse is on)
_scroll = {'SCENE': 0.0, 'LIBRARY': 0.0}    # in points
_filter = None              # what the library showed last: another choice starts at the top again
_columns, _step = 4, 65.0      # of the last draw; step: from one row to the next, in points
_space = {}                 # region pointer -> (x0, y0, x1, y1, pixels per point): where the balls are now
_corners = {}               # region pointer -> (what it depends on, left x, right x, size of a corner icon)
_rows = 4                   # height the panel kept free, in rows of buttons


def unit():
    return bpy.context.preferences.system.ui_scale


def scene_materials():
    return manager.shown()


def keys(st):
    return [m.session_uid for m in scene_materials()] if st.tab == 'SCENE' else [p["id"] for p in props.visible(st)]


# ------------------------------------------------------------------ the space in the panel

def place(layout, context):
    """Keep room for the balls in a panel."""
    global _rows
    st = ops.state(context)
    if context.mode not in MODES:
        layout.label(text="Go to Object Mode to drag materials", icon='INFO')
        return
    lines = -(-(len(keys(st)) + 1) // _columns)         # + 1: the Remove tile
    _rows = max(4.5, min(MOST, (lines * _step + 2 * PAD - GAP + INFO) / 20))
    col = layout.column(align=True)
    for n in range(2):
        row = col.row(align=True)
        for side in ('LEFT', 'RIGHT'):
            part = row.row(align=True)
            part.alignment = side
            part.template_icon(_marks[str(n)].icon_id, scale=1.0)
        if n == 0:
            blank = col.column()
            blank.scale_y = _rows - 2
            blank.label(text="")


def _read(x, width, height):
    b = gpu.state.active_framebuffer_get().read_color(x, 0, width, height, 4, 0, 'FLOAT')
    b.dimensions = width * height * 4
    return np.array(b, np.float32).reshape(height, width, 4)[..., :3]


def _is(pixels, n):
    return (np.abs(pixels - np.array(MARKS[n], np.float32)) < 1.6 / 255).all(axis=-1)


def _middle(column, size):
    """Middle of a corner icon in one column of pixels, if all of it is there."""
    at = np.flatnonzero(column)
    if len(at) < size - 1 or at[-1] - at[0] > size + 1:
        return None
    return float(at[0] + at[-1] + 1) / 2


def find(region):
    """Where the space is in this region, or None."""
    v, w, h = region.view2d, region.width, region.height
    zoom = (v.view_to_region(1000, 0, clip=False)[0] - v.view_to_region(0, 0, clip=False)[0]) / 1000
    u, key = unit() * zoom, region.as_pointer()
    depends = (w, round(u, 3))
    if _corners.get(key, (None,))[0] != depends:
        pixels = _read(0, w, h)
        for n in range(2):
            ys, xs = np.nonzero(_is(pixels, n))
            left = xs[xs < (xs.min() + xs.max()) / 2] if len(xs) else xs
            if len(left) and 8 * u < left.max() - left.min() + 1 < 24 * u and xs.max() - xs.min() > 60 * u:
                size = int(left.max() - left.min() + 1)
                _corners[key] = (depends, int(xs.min()), int(xs.max()), size)
                break
        else:
            return None
    _, x0, x1, size = _corners[key]
    pixels = _read(x0 + size // 2, 1, h)[:, 0]
    top, low = (_middle(_is(pixels, n), size) for n in range(2))
    if top is None and low is None:
        return None
    high = _rows * 20 * u
    edge = max(0, (20 * u - size) / 2)
    y1 = top + 10 * u if top is not None else low - 10 * u + high
    y0 = low - 10 * u if low is not None else y1 - high
    return (x0 - edge, y0, x1 + 1 + edge, y1, u)


class Grid:
    """Where everything is, in region pixels. Built fresh for each draw and click."""

    def __init__(self, context, space):
        global _columns, _step, _filter
        self.x0, self.y0, self.x1, self.y1, self.u = space
        u = self.u
        self.st = st = ops.state(context)
        self.tab, self.keys = st.tab, keys(st)
        now = (st.category, st.search)
        if _filter != now:
            _filter = now
            _scroll['LIBRARY'] = 0.0
        self.low, self.high = self.y0 + INFO * u, self.y1               # the part that scrolls
        room = self.x1 - self.x0 - (2 * PAD + BAR + 3) * u
        self.columns = _columns = max(1, int((room + GAP * u) // ((TILE + GAP) * u)))
        self.size = (room + GAP * u) / self.columns - GAP * u
        self.step = self.size + (NAME + GAP) * u
        _step = self.step / u
        lines = -(-(len(self.keys) + 1) // self.columns)
        self.long = lines * self.step + (2 * PAD - GAP) * u
        self.most = max(0.0, (self.long - (self.high - self.low)) / u)      # how far it can scroll, in points
        if self.most < 1:         # rounding, not a row that is hidden
            self.most = 0.0
        self.at = _scroll[self.tab] = min(max(0.0, _scroll[self.tab]), self.most)
        self.boxes = []                 # (what, x0, y0, x1, y1): the pictures
        for n, key in enumerate([None, *self.keys]):
            line, column = divmod(n, self.columns)
            y = self.high - PAD * u + self.at * u - line * self.step
            if y < self.low or y - self.step > self.high:
                continue
            x = self.x0 + PAD * u + column * (self.size + GAP * u)
            self.boxes.append((('item', key) if n else ('none', None), x, y - self.size, x + self.size, y))

    def bar(self):
        """The handle of the scroll bar: (x0, y0, x1, y1), or None when everything fits."""
        if not self.most:
            return None
        view = self.high - self.low - 8 * self.u
        handle = max(24 * self.u, view * (self.high - self.low) / self.long)
        top = self.high - 4 * self.u - (view - handle) * self.at / self.most
        return (self.x1 - (BAR + 3) * self.u, top - handle, self.x1 - 3 * self.u, top)

    def hit(self, x, y):
        """None outside; ('empty', None) between the balls."""
        if not (self.x0 <= x <= self.x1 and self.y0 <= y <= self.y1):
            return None
        if y >= self.low:
            if self.most and x >= self.x1 - (BAR + 6) * self.u:
                return ('bar', None)
            for what, x0, y0, x1, y1 in self.boxes:
                if x0 <= x <= x1 and y0 - NAME * self.u <= y <= y1:
                    return what
        return ('empty', None)


def grid(context, region=None):
    region = region or context.region
    space = _space.get(region.as_pointer()) if region else None
    return Grid(context, space) if space else None


def by_uid(uid):
    return next((m for m in bpy.data.materials if m.session_uid == uid), None)


def redraw():
    for w in bpy.context.window_manager.windows:
        for a in w.screen.areas:
            if a.type == 'VIEW_3D':
                a.tag_redraw()


# ------------------------------------------------------------------ pictures

_textures, _pixels = {}, {}         # key -> GPUTexture; key -> array waiting to be sent to the GPU
_done, _queue, _dirty = set(), [], {}
_job = None                         # (uid, time it started)


def _shrink(p):
    w, h = p.image_size
    a = np.empty(w * h * 4, np.float32)
    p.image_pixels_float.foreach_get(a)
    a = a.reshape(h, w, 4)
    if w >= 256 and w % 2 == h % 2 == 0:
        a = a.reshape(h // 2, 2, w // 2, 2, 4).mean((1, 3))
    return np.ascontiguousarray(a, np.float32)


def _texture(key):
    a = _pixels.pop(key, None)
    if a is not None:
        h, w = a.shape[:2]
        _textures[key] = gpu.types.GPUTexture((w, h), format='RGBA8', data=gpu.types.Buffer('FLOAT', w * h * 4, a.ravel()))
    return _textures.get(key)


def library_texture(pid):
    key = ('L', pid)
    if key not in _textures and key not in _pixels:
        p = library.picture(pid)
        if p is None or not p.image_size[0]:
            return None
        _pixels[key] = _shrink(p)
    return _texture(key)


def own_color(mat):
    """The main color if it is not the one of the preset (or there is no preset), else None."""
    g = material.nodes_of(mat)[0] if mat.node_tree else None
    s = g.inputs.get("Color A") if g else None
    p = library.presets.get(mat.get("materials_gen_preset", ""))
    if s is None or p is None:
        return mat.diffuse_color[:3]
    want = p["inputs"].get("Color A")
    if want is None:
        want = material.defaults(g)["Color A"]
    elif isinstance(want, str):         # a saved preset has numbers
        want = material.hex_to_linear(want)
    now = s.default_value
    return now[:3] if max(abs(a - b) for a, b in zip(now[:3], want[:3])) > .004 else None


def scene_texture(mat):
    if not LIVE:
        return library_texture(mat.get("materials_gen_preset", "")) if own_color(mat) is None else None
    _listen()
    uid = mat.session_uid
    if uid not in _done and uid not in _queue and (_job is None or _job[0] != uid):
        _queue.append(uid)
        _wake()
    # until its own picture is ready: the one of the preset it came from
    return _texture(('S', uid)) or library_texture(mat.get("materials_gen_preset", ""))


def forget(kind=None):
    """Drop cached pictures: 'L' for the library, None for everything."""
    for store in (_textures, _pixels):
        for key in [k for k in store if kind in (None, k[0])]:
            del store[key]
    if kind is None:
        _done.clear(), _queue.clear(), _dirty.clear()


def _wake():
    if not bpy.app.background and not bpy.app.timers.is_registered(_tick):
        bpy.app.timers.register(_tick, first_interval=.05)


def _busy():
    screens = [w.screen for w in bpy.context.window_manager.windows]
    return any(s.is_animation_playing for s in screens) or bpy.app.is_job_running('RENDER')


def _tick():
    """Blender renders material previews in the background; ask for one at a time and fetch it."""
    global _job
    now = time.time()
    for uid, when in list(_dirty.items()):
        if now - when > .6:             # wait until a slider is let go
            del _dirty[uid]
            _done.discard(uid)
            redraw()
    if _job:
        uid, start = _job
        mat = by_uid(uid)
        if mat and now - start < 30 and (bpy.app.is_job_running('RENDER_PREVIEW') or now - start < .1):
            return .1
        _job = None
        if mat:
            p = mat.preview
            if p and p.image_size[0]:
                a = _shrink(p)
                if a.any():
                    _pixels[('S', uid)] = a
            _done.add(uid)
            redraw()
    if _queue and (_busy() or material.waiting() or now - material.last_build < 1):
        return .5
    while _queue:
        uid = _queue.pop(0)
        mat = by_uid(uid)
        if mat is None:
            continue
        if mat.library or mat.override_library or mat.node_tree is None:
            _done.add(uid)              # linked data must not be touched
            continue
        if mat.preview and mat.preview.is_image_custom:     # somebody's own picture: show it, never replace it
            if mat.preview.image_size[0]:
                _pixels[('S', uid)] = _shrink(mat.preview)
            _done.add(uid)
            redraw()
            continue
        mat.asset_generate_preview()    # does not make it an asset
        _job = (uid, now)
        return .1
    return .3 if _dirty else None


@persistent
def _changed(scene, depsgraph):
    if not LIVE:
        return
    for u in depsgraph.updates:
        if isinstance(u.id, bpy.types.Material):
            uid = u.id.original.session_uid
            if uid in _done:
                _dirty[uid] = time.time()
    if _dirty:
        _wake()


@persistent
def _loaded(*_):
    global _job
    _job = None
    forget()
    _space.clear(), _corners.clear()


def _listen():
    material.listen(bpy.app.handlers.depsgraph_update_post, _changed)
    material.listen(bpy.app.handlers.load_post, _loaded)


# ------------------------------------------------------------------ drawing

def _fill(x0, y0, x1, y1, color, radius=0.0, clip=None):
    if clip:
        if y0 < clip[0] or y1 > clip[1]:
            radius = 0
        y0, y1 = max(y0, clip[0]), min(y1, clip[1])
        if y1 <= y0:
            return
    pts = []
    if radius:
        for cx, cy, a in ((x1 - radius, y1 - radius, 0), (x0 + radius, y1 - radius, 1), (x0 + radius, y0 + radius, 2), (x1 - radius, y0 + radius, 3)):
            for n in range(6):
                t = (a + n / 5) * np.pi / 2
                pts.append((cx + radius * float(np.cos(t)), cy + radius * float(np.sin(t))))
    else:
        pts = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    shader = gpu.shader.from_builtin('UNIFORM_COLOR')
    shader.uniform_float("color", color)
    batch_for_shader(shader, 'TRIS', {"pos": pts}, indices=[(0, n, n + 1) for n in range(1, len(pts) - 1)]).draw(shader)


_image_shader = None


def image_shader():
    """Blender's own picture shader treats colors differently in 4.2 and 5.2 (too bright in 4.2), this one does not.
    The 3D view wants linear colors, the sidebar wants them as they are in the picture."""
    global _image_shader
    if _image_shader is None:
        between = gpu.types.GPUStageInterfaceInfo("materials_gen_picture")
        between.smooth('VEC2', "uv")
        info = gpu.types.GPUShaderCreateInfo()
        info.push_constant('MAT4', "ModelViewProjectionMatrix")
        info.push_constant('FLOAT', "linear")
        info.sampler(0, 'FLOAT_2D', "image")
        info.vertex_in(0, 'VEC2', "pos")
        info.vertex_in(1, 'VEC2', "texCoord")
        info.vertex_out(between)
        info.fragment_out(0, 'VEC4', "fragColor")
        info.vertex_source("void main() { uv = texCoord; gl_Position = ModelViewProjectionMatrix * vec4(pos, 0.0, 1.0); }")
        info.fragment_source("""void main() {
            vec4 c = texture(image, uv);
            vec3 low = c.rgb / 12.92, high = pow((c.rgb + 0.055) / 1.055, vec3(2.4));
            fragColor = vec4(mix(c.rgb, mix(low, high, step(vec3(0.04045), c.rgb)), linear), c.a);
        }""")
        _image_shader = gpu.shader.create_from_info(info)
    return _image_shader


def _image(tex, x0, y0, x1, y1, clip=None):
    v0, v1, high = 0.0, 1.0, y1 - y0
    if clip:
        v0, v1 = max(0.0, (clip[0] - y0) / high), min(1.0, (clip[1] - y0) / high)
        if v1 <= v0:
            return
        y0, y1 = y0 + v0 * high, y0 + v1 * high
    shader = image_shader()
    shader.bind()
    shader.uniform_sampler("image", tex)
    shader.uniform_float("linear", 1.0 if bpy.context.region.type == 'WINDOW' else 0.0)
    batch_for_shader(shader, 'TRI_FAN', {"pos": [(x0, y0), (x1, y0), (x1, y1), (x0, y1)],
                                         "texCoord": [(0, v0), (1, v0), (1, v1), (0, v1)]}).draw(shader)


def _text(text, x, y, size, color, width=None, center=False):
    blf.size(0, size)
    if width and blf.dimensions(0, text)[0] > width:
        while len(text) > 1 and blf.dimensions(0, text + "…")[0] > width:
            text = text[:-1]
        text = text.rstrip() + "…"
    if center:
        x += ((width or 0) - blf.dimensions(0, text)[0]) / 2
    blf.position(0, x, y, 0)
    blf.color(0, *color)
    blf.draw(0, text)


def _ball(what, tab, x0, y0, x1, y1, u, clip=None):
    """One tile: picture and plain fallback."""
    _fill(x0, y0, x1, y1, TILE_BACK, 4 * u, clip)
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    if what[0] == 'none':
        r = 13 * u
        _fill(cx - r, cy - r, cx + r, cy + r, (.36, .36, .36, 1), r, clip)
        _fill(cx - r * .55, cy - 1.2 * u, cx + r * .55, cy + 1.2 * u, (.9, .9, .9, 1), 0, clip)
        return
    if tab == 'LIBRARY':
        tex = library_texture(what[1])
    else:
        mat = by_uid(what[1])
        tex = scene_texture(mat) if mat else None
        if mat and tex is None:
            r = (x1 - x0) * .36
            _fill(cx - r, cy - r, cx + r, cy + r, (*[max(0, c) ** .4545 for c in own_color(mat) or mat.diffuse_color[:3]], 1), r, clip)
    if tex:
        m = 2 * u
        _image(tex, x0 + m, y0 + m, x1 - m, y1 - m, clip)


def title(tab, key):
    if tab == 'LIBRARY':
        return library.presets.get(key, {}).get("name", "")
    mat = by_uid(key)
    return mat.name if mat else ""


def chosen(context):
    st = ops.state(context)
    return st.preset if st.tab == 'LIBRARY' else getattr(manager.current(context), "session_uid", None)


def _info(context, g, hover):
    """The line below the balls: the full name, or what to do."""
    if hover and hover[0] == 'item':
        return title(g.tab, hover[1])
    if hover and hover[0] == 'none':
        return "Drag onto an object to remove its material"
    if not g.keys:
        return "No materials yet. Open Library" if g.tab == 'SCENE' else "Nothing found"
    if hover:
        return "Drag a ball onto an object" if context.mode == 'OBJECT' else "Drag a ball onto the selected faces"
    return title(g.tab, chosen(context)) or "Drag a ball onto an object"


def draw():
    context = bpy.context
    region = context.region
    key = region.as_pointer()
    if region.width < 60 or context.mode not in MODES or (region.active_panel_category != TAB and key not in _space):
        _space.pop(key, None)
        return
    space = find(region)
    if space is None:
        _space.pop(key, None)
        return
    _space[key] = space
    g = Grid(context, space)
    u, clip = g.u, (g.low, g.high)
    hover = _hover[1] if _hover and _hover[0] == key else None
    if hover and hover[0] == 'item' and hover[1] not in g.keys:
        hover = None
    now = chosen(context)
    gpu.state.blend_set('ALPHA')
    _fill(g.x0, g.y0, g.x1, g.y1, BACK)
    blf.enable(0, blf.CLIPPING)
    blf.clipping(0, g.x0, g.low, g.x1, g.high)
    for what, x0, y0, x1, y1 in g.boxes:
        on = what == hover
        if what[0] == 'item' and what[1] == now or on:
            b = 2 * u
            _fill(x0 - b, y0 - b, x1 + b, y1 + b, ACCENT if what[0] == 'item' and what[1] == now else (.5, .5, .5, 1), 5 * u, clip)
        _ball(what, g.tab, x0, y0, x1, y1, u, clip)
        _text("Remove" if what[0] == 'none' else title(g.tab, what[1]), x0 - u, y0 - 11 * u, 9.5 * u, TEXT if on else DIM, x1 - x0 + 2 * u, True)
    blf.disable(0, blf.CLIPPING)
    bar = g.bar()
    if bar:
        _fill(*bar, (.55, .55, .55, 1) if hover and hover[0] == 'bar' else (.36, .36, .36, 1), BAR / 2 * u)
    _fill(g.x0, g.y0, g.x1, g.low, (.15, .15, .15, 1))
    _text(_info(context, g, hover), g.x0 + PAD * u, g.y0 + 6 * u, 11 * u, TEXT, g.x1 - g.x0 - 2 * PAD * u, True)
    gpu.state.blend_set('NONE')


# ------------------------------------------------------------------ what is under the mouse

def find_view(window, mx, my):
    """(area, region) of the 3D View at a window position, unless another part of the editor covers it."""
    for a in window.screen.areas:
        if a.type != 'VIEW_3D' or not (a.x <= mx < a.x + a.width and a.y <= my < a.y + a.height):
            continue
        inside = [r for r in a.regions if r.width > 1 and r.height > 1 and r.x <= mx < r.x + r.width and r.y <= my < r.y + r.height]
        if any(r.type not in {'WINDOW', 'TOOL_HEADER', 'HUD', 'XR'} for r in inside):
            return None, None
        return a, next((r for r in inside if r.type == 'WINDOW'), None)
    return None, None


def hits(context, area, region, xy):
    """Everything under a position in a 3D View, front to back: (object, point, normal, material number, materials)."""
    rv3d = region.data or area.spaces.active.region_3d
    space = area.spaces.active
    origin = view3d_utils.region_2d_to_origin_3d(region, rv3d, xy)
    direction = view3d_utils.region_2d_to_vector_3d(region, rv3d, xy).normalized()
    dg = context.evaluated_depsgraph_get()
    start, step, last = origin, 0.0, None
    for _ in range(256):
        hit, at, normal, face, ob, _ = context.scene.ray_cast(dg, start, direction)
        if not hit:
            break
        # from far away a hit is not exact: look again from close by
        near = at - direction * max(1e-4, (at - start).length * 1e-5)
        if (near - start).dot(direction) > 0:
            again = context.scene.ray_cast(dg, near, direction)
            if again[0]:
                hit, at, normal, face, ob, _ = again
        # Go on just behind it. A decal lies very close to its model: a large step would jump through the front of the
        # model and find its back. So the step starts tiny and grows only while the same face is hit again.
        this = (ob.original, face)
        same, last = this == last, this
        step = step * 2 if same else max(1e-7, max(map(abs, at)) * 3e-7)
        start = at + direction * step
        if same:
            continue
        ob = ob.original
        if not ob.visible_in_viewport_get(space):
            continue
        me = ob.evaluated_get(dg).data
        slot, mats = 0, ()
        if isinstance(me, bpy.types.Mesh) and 0 <= face < len(me.polygons):
            slot = me.polygons[face].material_index
            mats = me.materials
            if slot < len(mats) and mats[slot] and mats[slot].original.get(material.HELPER):
                continue                # the toon outline is not the object, and a decal lies on it
        if ob.get(material.DECAL):
            continue
        yield ob, at, normal, slot, mats


def pick(context, area, region, xy):
    """(object, slot index) under a position in a 3D View, or (None, 0). The index is None when that part of the object
    has its material from a modifier."""
    for ob, _, _, slot, mats in hits(context, area, region, xy):
        return ob, material.slot_of(ob, mats, slot)
    rv3d, space = region.data or area.spaces.active.region_3d, area.spaces.active
    origin = view3d_utils.region_2d_to_origin_3d(region, rv3d, xy)
    # clouds, hair and metaballs have no faces to hit: use their box on the screen
    best = None
    for ob in context.visible_objects:
        if ob.type not in ops.TYPES - {'MESH', 'CURVE', 'FONT', 'SURFACE'} or not ob.visible_in_viewport_get(space):
            continue
        pts = [view3d_utils.location_3d_to_region_2d(region, rv3d, ob.matrix_world @ Vector(c)) for c in ob.bound_box]
        pts = [p for p in pts if p]
        if pts and min(p.x for p in pts) <= xy[0] <= max(p.x for p in pts) and min(p.y for p in pts) <= xy[1] <= max(p.y for p in pts):
            far = (ob.matrix_world.translation - origin).length
            if best is None or far < best[0]:
                best = (far, ob)
    return (best[1], min(best[1].active_material_index, max(0, len(best[1].material_slots) - 1))) if best else (None, 0)


# ------------------------------------------------------------------ the mouse

class _InSidebar:
    bl_options = {'INTERNAL'}

    @classmethod
    def poll(cls, context):
        a, r = context.area, context.region
        return bool(a and r and a.type == 'VIEW_3D' and r.type == 'UI' and r.as_pointer() in _space and context.mode in MODES)


class MATGEN_OT_drag(_InSidebar, bpy.types.Operator):
    bl_idname = "materials_gen.drag"
    bl_label = "Drag Material"
    bl_description = "Drag a ball onto an object. Click to choose it"

    def invoke(self, context, event):
        g = grid(context)
        self.what = g.hit(event.mouse_region_x, event.mouse_region_y) if g else None
        if self.what is None:
            return {'PASS_THROUGH'}
        if self.what[0] == 'empty':
            return {'FINISHED'}
        self.tab, self.start = g.tab, (event.mouse_x, event.mouse_y)
        self.mouse, self.window, self.moved = self.start, context.window, False
        self.target, self.slot, self.handles = None, 0, []
        if self.what[0] == 'bar':
            x0, y0, x1, y1 = g.bar()
            y = event.mouse_region_y
            self.speed = g.most / max(1, g.high - g.low - 8 * g.u - (y1 - y0))      # points for one pixel
            if not y0 <= y <= y1:           # beside the handle: jump there
                _scroll[g.tab] = max(0.0, (g.high - 4 * g.u - (y1 - y0) / 2 - y) * self.speed)
            self.first = min(_scroll[g.tab], g.most)
            redraw()
        else:
            add = bpy.types.SpaceView3D.draw_handler_add
            self.handles = [(add(self.draw_ball, (), r, 'POST_PIXEL'), r) for r in ('WINDOW', 'UI')]
            self.handles.append((add(self.draw_target, (), 'WINDOW', 'POST_VIEW'), 'WINDOW'))
        context.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    def draw_ball(self):
        r = bpy.context.region
        if not self.moved:
            return
        u = unit()
        x, y, half = self.mouse[0] - r.x, self.mouse[1] - r.y, 24 * u
        gpu.state.blend_set('ALPHA')
        _ball(self.what, self.tab, x - half, y - half, x + half, y + half, u)
        if self.target:
            name = self.target.name
            if len(self.target.material_slots) > 1:
                name += "  ·  no slot here" if self.slot is None else f"  ·  slot {self.slot + 1}"
            if bpy.context.mode == 'EDIT_MESH' and self.target in bpy.context.objects_in_mode:
                name = "Selected faces" if ops.has_faces(self.target) else name
            blf.size(0, 12 * u)
            wide = blf.dimensions(0, name)[0]
            _fill(x + half + 4 * u, y - 10 * u, x + half + 16 * u + wide, y + 10 * u, ACCENT, 4 * u)
            _text(name, x + half + 10 * u, y - 4 * u, 12 * u, TEXT)
        gpu.state.blend_set('NONE')

    def draw_target(self):
        ob = self.target
        if not self.moved or ob is None:
            return
        c = [ob.matrix_world @ Vector(v) for v in ob.bound_box]
        lines = [c[n] for pair in ((0, 1), (1, 2), (2, 3), (3, 0), (4, 5), (5, 6), (6, 7), (7, 4), (0, 4), (1, 5), (2, 6), (3, 7)) for n in pair]
        shader = gpu.shader.from_builtin('POLYLINE_UNIFORM_COLOR')
        shader.uniform_float("viewportSize", gpu.state.viewport_get()[2:])
        shader.uniform_float("lineWidth", 2 * unit())
        shader.uniform_float("color", (*ACCENT[:3], 1))
        batch_for_shader(shader, 'LINES', {"pos": lines}).draw(shader)

    def aim(self, context):
        self.target, self.slot = None, 0
        area, region = find_view(self.window, *self.mouse)
        if region:
            self.target, self.slot = pick(context, area, region, (self.mouse[0] - region.x, self.mouse[1] - region.y))

    def finish(self):
        for handle, region in self.handles:
            bpy.types.SpaceView3D.draw_handler_remove(handle, region)
        self.handles = []
        redraw()

    def cancel(self, context):
        self.finish()

    def modal(self, context, event):
        if event.type in {'ESC', 'RIGHTMOUSE'}:
            self.finish()
            return {'CANCELLED'}
        done = event.type == 'LEFTMOUSE' and event.value == 'RELEASE'
        if event.type == 'MOUSEMOVE' or done:
            self.mouse = (event.mouse_x, event.mouse_y)
            if self.what[0] == 'bar':
                _scroll[self.tab] = max(0.0, self.first + (self.start[1] - self.mouse[1]) * self.speed)
            else:
                self.moved = self.moved or max(abs(a - b) for a, b in zip(self.mouse, self.start)) > 5 * unit()
                if self.moved:
                    self.aim(context)
            redraw()
        if not done:
            return {'RUNNING_MODAL'}
        self.finish()
        if self.what[0] == 'bar':
            return {'FINISHED'}
        if self.moved:
            return self.drop(context)
        choose(context, self.tab, self.what)
        return {'FINISHED'}

    def drop(self, context):
        if self.target is None:
            return {'CANCELLED'}
        try:
            text = ops.drop(context, self.target, self.slot, *self.source())
        except ops.DropError as e:
            self.report({'ERROR'}, str(e))
            return {'CANCELLED'}
        bpy.ops.ed.undo_push(message="Drop Material")
        self.report({'INFO'}, text)
        return {'FINISHED'}

    def source(self):
        """(material, preset): both None to remove."""
        if self.what[0] == 'none':
            return None, None
        if self.tab == 'LIBRARY':
            return None, library.presets.get(self.what[1])
        return by_uid(self.what[1]), None


def choose(context, tab, what):
    st = ops.state(context)
    if what[0] != 'item':
        return
    if tab == 'LIBRARY':
        if what[1] in library.presets:
            st.preset = what[1]
    else:
        mat = by_uid(what[1])
        if mat:
            st.material_index = list(bpy.data.materials).index(mat)
    redraw()


class MATGEN_OT_scroll(_InSidebar, bpy.types.Operator):
    bl_idname = "materials_gen.scroll"
    bl_label = "Scroll Materials"
    action: EnumProperty(items=[('UP', "Up", ""), ('DOWN', "Down", ""), ('PAN', "Pan", "")])

    def invoke(self, context, event):
        g = grid(context)
        if g is None or g.hit(event.mouse_region_x, event.mouse_region_y) is None:
            return {'PASS_THROUGH'}
        by = (event.mouse_prev_y - event.mouse_y) * -1 / g.u if self.action == 'PAN' else (-1 if self.action == 'UP' else 1) * g.step / g.u
        if by < 0 and g.at <= 0 or by > 0 and g.at >= g.most:
            return {'PASS_THROUGH'}         # at the end: the sidebar scrolls on
        _scroll[g.tab] = min(max(0.0, g.at + by), g.most)
        context.region.tag_redraw()
        return {'FINISHED'}


class MATGEN_OT_hover(bpy.types.Operator):
    bl_idname = "materials_gen.hover"
    bl_label = "Show Material Name"
    bl_options = {'INTERNAL'}

    @classmethod
    def poll(cls, context):
        return _hover is not None or _InSidebar.poll.__func__(cls, context)

    def invoke(self, context, event):
        global _hover
        r = context.region
        now = None
        if _InSidebar.poll.__func__(type(self), context):
            what = grid(context).hit(event.mouse_region_x, event.mouse_region_y)
            now = (r.as_pointer(), what) if what else None
        if now != _hover:
            _hover = now
            redraw()
        return {'PASS_THROUGH'}


# ------------------------------------------------------------------ menus

class MATGEN_MT_ball(bpy.types.Menu):
    bl_idname = "MATGEN_MT_ball"
    bl_label = "Material"

    def draw(self, context):
        layout, mat = self.layout, manager.current(context)
        layout.operator_context = 'INVOKE_DEFAULT'
        if mat:
            layout.label(text=f"{mat.name}  ·  used {mat.users}×" if mat.users else f"{mat.name}  ·  not used", icon='MATERIAL')
            layout.separator()
        layout.operator("materials_gen.put", icon='CHECKMARK')
        layout.operator("materials_gen.take_off", icon='REMOVE')
        layout.operator("materials_gen.select_users", icon='RESTRICT_SELECT_OFF')
        layout.separator()
        layout.operator("materials_gen.duplicate", icon='DUPLICATE')
        layout.operator("materials_gen.replace", icon='UV_SYNC_SELECT')
        layout.operator("materials_gen.rename", text="Rename…", icon='GREASEPENCIL')
        layout.separator()
        layout.operator("materials_gen.delete", icon='TRASH')


class MATGEN_MT_preset(bpy.types.Menu):
    bl_idname = "MATGEN_MT_preset"
    bl_label = "Library Material"

    def draw(self, context):
        layout = self.layout
        layout.operator_context = 'INVOKE_DEFAULT'
        p = library.presets.get(ops.state(context).preset)
        if p:
            layout.label(text=p["name"], icon='MATERIAL')
            layout.separator()
        layout.operator("materials_gen.apply", icon='CHECKMARK')
        layout.operator("materials_gen.layer_add", icon='ADD').mask = 'NOISE'
        if p and p.get("user"):
            layout.separator()
            layout.operator("materials_gen.delete_preset", text="Delete Preset…", icon='TRASH')


classes = (MATGEN_OT_drag, MATGEN_OT_scroll, MATGEN_OT_hover, MATGEN_MT_ball, MATGEN_MT_preset)
_register, _unregister = bpy.utils.register_classes_factory(classes)
_keys = []
_handle = None


def register():
    global _marks, _handle
    _register()
    _listen()
    _marks = bpy.utils.previews.new()
    for n, color in enumerate(MARKS):
        p = _marks.new(str(n))
        p.icon_size = p.image_size = (32, 32)
        p.icon_pixels_float = p.image_pixels_float = [*color, 1.0] * 1024
    _handle = bpy.types.SpaceView3D.draw_handler_add(draw, (), 'UI', 'POST_PIXEL')
    kc = bpy.context.window_manager.keyconfigs.addon
    if kc:                      # none in background mode
        km = kc.keymaps.new(name="View2D Buttons List", space_type='EMPTY')
        for idname, event, value, action in (("materials_gen.drag", 'LEFTMOUSE', 'PRESS', None), ("materials_gen.hover", 'MOUSEMOVE', 'ANY', None),
                                             ("materials_gen.scroll", 'WHEELUPMOUSE', 'PRESS', 'UP'), ("materials_gen.scroll", 'WHEELDOWNMOUSE', 'PRESS', 'DOWN'),
                                             ("materials_gen.scroll", 'TRACKPADPAN', 'ANY', 'PAN')):
            item = km.keymap_items.new(idname, event, value, head=True)
            if action:
                item.properties.action = action
            _keys.append((km, item))
        km = kc.keymaps.new(name="3D View", space_type='VIEW_3D')       # the mouse left the sidebar
        _keys.append((km, km.keymap_items.new("materials_gen.hover", 'MOUSEMOVE', 'ANY', head=True)))


def unregister():
    global _job, _hover, _marks, _handle, _filter
    for km, item in _keys:
        km.keymap_items.remove(item)
    _keys.clear()
    bpy.types.SpaceView3D.draw_handler_remove(_handle, 'UI')
    for timer in (_tick, material.sweep):
        if bpy.app.timers.is_registered(timer):
            bpy.app.timers.unregister(timer)
    material.unlisten(bpy.app.handlers.load_post, _loaded)
    material.unlisten(bpy.app.handlers.depsgraph_update_post, _changed)
    forget()
    bpy.utils.previews.remove(_marks)
    _space.clear(), _corners.clear()
    _job = _hover = _marks = _handle = _filter = None
    _unregister()
