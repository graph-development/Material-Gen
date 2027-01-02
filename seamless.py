"""Pictures of a material that repeat without a visible seam.

A flat piece that is a little too large is baked. Its extra strip then goes over the opposite side: tiles, camo and
other sharp shapes are cut where it shows least, everything else is blended. Both sides then hold the very same points of the material."""

import math

import bpy
import numpy as np

from . import bake, generators as gen, material

EXTRA = .25         # of the picture: the strip where both sides meet


def period(mat):
    """(x, y) after which the regular pattern of the base comes back, in scene units, or None."""
    node = material.nodes_of(mat)[0]
    kind = node.node_tree.get(gen.TAG)
    v = {s.name: s.default_value for s in node.inputs if s.type == 'VALUE'}
    scale = max(v.get("Scale", 1.0), .01)
    if kind == 'TILES':
        check = 2 if v["Checker"] > 0 else 1
        rows = 2 if check == 2 or v["Row Offset"] > 0 else 1
        return v["Width"] * check / scale, v["Height"] * rows / scale
    if kind == 'CAMO' and v["Digital"] > .5:
        return (v["Pixel Size"] / scale,) * 2
    if kind == 'FABRIC':
        threads = 4 / v["Threads"]
        if v["Pattern"] > 0:        # whole repeats of the tartan, as near as they come to whole threads
            n = min(range(1, 9), key=lambda n: (round(abs(n * v["Pattern Size"] / threads - round(n * v["Pattern Size"] / threads)), 2), n))
            return (n * v["Pattern Size"] / scale,) * 2
        return (threads / scale,) * 2
    return None


def piece(mat, wish):
    """The size of the picture in scene units: near the wish, and a whole number of repeats."""
    step = period(mat)
    if step is None:
        return wish, wish
    best = None
    for a in {max(1, math.floor(wish / step[0]) + n) for n in range(-2, 4)}:
        for b in {max(1, math.floor(wish / step[1]) + n) for n in range(-8, 9)}:
            x, y = a * step[0], b * step[1]
            cost = 4 * abs(math.log(x / y)) + abs(math.log(x / wish))       # square matters more than the size
            if best is None or cost < best[0]:
                best = cost, x, y
    return best[1:]


# ------------------------------------------------------------------ joining both sides

def _smooth(t):
    t = np.clip(t, 0, 1)
    return t * t * (3 - 2 * t)


def _blur(a, r, wrap):
    """Average over 2r + 1 points in both directions, twice. wrap: the picture repeats from left to right."""
    r = max(1, int(r))
    for axis, mode in ((0, 'edge'), (1, 'wrap' if wrap else 'edge')) * 2:
        pad = [(0, 0)] * 3
        pad[axis] = (r + 1, r)
        c = np.cumsum(np.pad(a, pad, mode=mode), axis=axis, dtype=np.float64)
        n = a.shape[axis]
        a = ((np.take(c, range(2 * r + 1, 2 * r + 1 + n), axis) - np.take(c, range(0, n), axis)) / (2 * r + 1)).astype(np.float32)
    return a


def _path(cost, closed):
    """The row in every column where a cut from left to right shows least. closed: it ends in the row where it began."""
    rows, cols = cost.shape
    row = np.arange(rows)

    def reach(total, down):
        """The cheapest way to every row when the cut may also run straight down (or up) a column first."""
        gain = total - down
        low = np.minimum.accumulate(gain)
        return low + down, np.maximum.accumulate(np.where(gain == low, row, 0))

    def run(first=None):
        total = cost[:, 0].copy()
        if first is not None:
            total[:] = np.inf
            total[first] = cost[first, 0]
        came = np.empty((rows, cols), np.int32)
        for c in range(1, cols):
            col = cost[:, c]
            a, from_a = reach(total, np.cumsum(col))
            b, from_b = reach(total[::-1], np.cumsum(col[::-1]))
            b, from_b = b[::-1], rows - 1 - from_b[::-1]
            came[:, c] = np.where(a <= b, from_a, from_b)
            total = np.minimum(a, b) + col
        way = np.empty(cols, np.int32)
        way[-1] = np.argmin(total) if first is None else first
        for c in range(cols - 1, 0, -1):
            way[c - 1] = came[way[c], c]
        return way
    way = run()
    return run(int(way[cols // 2])) if closed and rows > 1 else way


def _join(maps, size, extra, wrap, sharp):
    """Rows size..size+extra go over rows 0..extra. maps: {key: (size + extra, width, channels)}."""
    a = {k: m[:extra] for k, m in maps.items()}
    b = {k: m[size:size + extra] for k, m in maps.items()}
    cost = sum(np.mean((a[k] - b[k]) ** 2, axis=2) / (np.var(maps[k]) + 1e-6) for k in maps if k in ('COLOR', 'ROUGH', 'HEIGHT', 'NORMAL', 'METAL'))
    feather = max(1, size // 700) if sharp else max(4, extra // 6)
    if sharp:           # rather along a border that is there anyway
        def border(m):
            g = m.mean(axis=2)
            return np.abs(np.diff(g, axis=0, append=g[-1:])) + np.abs(np.diff(g, axis=1, append=g[:, -1:]))
        shape = maps.get('COLOR', next(iter(maps.values())))
        cost = cost + .3 * np.exp(-3 * (border(shape[:extra]) + border(shape[size:size + extra])) / (np.std(shape) + 1e-4))
    edge = feather + 1
    cost = cost.astype(np.float64) + 1e-3
    cut = _path(cost[edge:extra - edge], wrap) + edge
    rows = np.arange(extra)[:, None]
    fine = _smooth((rows - cut[None, :] + feather) / (2 * feather))[..., None].astype(np.float32)
    wide = np.broadcast_to(_smooth(rows / (extra - 1))[..., None].astype(np.float32), fine.shape)
    out = {}
    for k, m in maps.items():
        if sharp:
            top = fine * a[k] + (1 - fine) * b[k]
        else:       # large, soft differences over the whole strip, small detail near the cut: no blurred band
            soft = _blur(m, extra // 8, wrap)
            sa, sb = soft[:extra], soft[size:size + extra]
            top = wide * sa + (1 - wide) * sb + fine * (a[k] - sa) + (1 - fine) * (b[k] - sb)
            top = np.clip(top, np.minimum(a[k], b[k]), np.maximum(a[k], b[k]))      # nothing brighter or darker than both
        out[k] = np.concatenate([top, m[extra:size]])
    return out


def join(maps, size, sharp):
    """{map: (size, size, channels)} that repeats in both directions."""
    extra = next(iter(maps.values())).shape[0] - size
    maps = _join(maps, size, extra, False, sharp)                 # bottom and top
    maps = {k: m.transpose(1, 0, 2) for k, m in maps.items()}
    maps = _join(maps, size, extra, True, sharp)                  # left and right; the first two sides stay equal
    out = {}
    for k, m in maps.items():
        m = np.maximum(m.transpose(1, 0, 2), 0.0)
        if k == 'NORMAL':
            n = m * 2 - 1
            m = n / np.maximum(np.linalg.norm(n, axis=2, keepdims=True), 1e-6) * .5 + .5
        elif k != 'GLOW':
            m = np.minimum(m, 1.0)
        out[k] = m
    return out


# ------------------------------------------------------------------ baking

def hard_edged(mat, color):
    """Shapes with sharp borders, such as tiles, camo or granite, would get a smudge when blended."""
    kinds = set(material.signature(mat))
    if kinds & {'TILES', 'CAMO'}:
        return True
    if kinds & {'MOTION', 'WATER', 'FABRIC', 'ICE'}:
        return False
    n = max(1, color.shape[0] // 320)
    steps = np.sort(np.abs(np.diff(color[::n, ::n].mean(axis=2), axis=0)).ravel())
    return bool(steps[-len(steps) // 20:].sum() > .38 * steps.sum() + 1e-3 * len(steps) / 20)     # few points hold most of the change


def problem(mat):
    if material.is_volume(mat):
        return "fog has no surface"
    if not material.is_current(mat):
        return "update it first"
    if not bake.bakeable(mat):
        return "its shader was changed"
    return None


def make(mat, maps, size, samples, wish, directx=False, device='CPU', step=lambda: None):
    """({map: pixels}, info) of a picture that repeats. info also has "size", what it covers in scene units."""
    x, y = piece(mat, wish)
    extra = max(16, round(size * EXTRA))
    whole = size + extra
    look = {'COLOR', 'ROUGH', 'HEIGHT'}
    with bake.Studio() as st:
        copy = mat.copy()
        material.solo(copy, None)
        for node in material.generators_in(copy):       # the piece has no UV map of the user's
            for s in [node.inputs["Use UV"]]:
                for l in list(s.links):
                    copy.node_tree.links.remove(l)
                s.default_value = 0.0
        w, h = x * whole / size, y * whole / size
        me = bpy.data.meshes.new("MG Seamless")
        me.from_pydata([(0, 0, 0), (w, 0, 0), (w, h, 0), (0, h, 0)], [], [(0, 1, 2, 3)])
        me.uv_layers.new(name="UVMap").data.foreach_set("uv", (0, 0, 1, 0, 1, 1, 0, 1))
        me.materials.append(copy)
        ob = bpy.data.objects.new("MG Seamless", me)
        st.show(ob)
        baked, info = bake.bake_object(ob, maps | look, whole, samples, 'ACTIVE', directx, device, step)
    baked = join(baked, size, hard_edged(mat, baked['COLOR']))
    info["size"] = (x, y)
    return {k: v for k, v in baked.items() if k in maps}, info
