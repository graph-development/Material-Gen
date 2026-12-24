"""Pattern engine: builds a grid of colour labels (one per camo "pixel").

Pure numpy, no bpy, so it can be tested on its own. Everything is driven by
a seed, so the same settings always give the same pattern, and the preview
matches the final texture cell for cell.
"""

from dataclasses import dataclass, field
import numpy as np


@dataclass
class Hole:
    enabled: bool = True
    width: float = 0.4      # fraction of the image width
    height: float = 0.4     # fraction of the image height
    feather: float = 0.3    # 0..1, dithered falloff band
    jagged: float = 0.0     # 0..1, noise on the edge
    offset_x: float = 0.0   # -1..1, fraction of half the image
    offset_y: float = 0.0
    invert: bool = False    # True: keep the middle, cut the edges (vignette)


@dataclass
class Settings:
    cells_x: int = 56
    cells_y: int = 28
    seed: int = 787214
    spot_size: int = 4          # base blob size, in cells
    solidity: int = 12          # islands smaller than this many cells are absorbed
    merge: float = 0.72         # chance a cell adopts its neighbours' colour per pass
    edge_passes: int = 4        # smoothing passes
    noise: float = 0.38         # pixel speckle mixed into the fields
    weights: list = field(default_factory=lambda: [30, 25, 20, 15, 10])
    symmetry: str = 'NONE'      # NONE, X, Y, QUAD
    flip_h: bool = False
    flip_v: bool = False
    tileable: bool = True
    holes: list = field(default_factory=list)


# ---------------------------------------------------------------- helpers

def _rng(seed, *tags):
    return np.random.default_rng([int(seed) & 0xFFFFFFFF, *tags])


def _shift(a, dy, dx, wrap, fill):
    """a shifted so that out[y, x] = a[y + dy, x + dx]."""
    if wrap:
        return np.roll(a, (-dy, -dx), axis=(0, 1))
    h, w = a.shape
    out = np.full_like(a, fill)
    ys = slice(max(0, -dy), h - max(0, dy))
    xs = slice(max(0, -dx), w - max(0, dx))
    ys2 = slice(max(0, dy), h - max(0, -dy) if dy < 0 else h)
    xs2 = slice(max(0, dx), w - max(0, -dx) if dx < 0 else w)
    out[ys, xs] = a[ys2, xs2]
    return out


_N8 = ((-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1))
_N4 = ((-1, 0), (1, 0), (0, -1), (0, 1))


def value_noise(h, w, period, rng, wrap, octaves=4, gain=0.55):
    """Fractal value noise in 0..1. period = size of the base lattice cell, in cells."""
    total = np.zeros((h, w))
    amp, norm = 1.0, 0.0
    for o in range(octaves):
        p = max(1.0, period / (2 ** o))
        nx = max(1, int(round(w / p)))
        ny = max(1, int(round(h / p)))
        if wrap:
            lat = rng.random((ny, nx))
        else:
            lat = rng.random((ny + 1, nx + 1))
        fx = (np.arange(w) + 0.5) / w * nx
        fy = (np.arange(h) + 0.5) / h * ny
        x0 = np.floor(fx).astype(int)
        y0 = np.floor(fy).astype(int)
        tx = fx - x0
        ty = fy - y0
        tx = tx * tx * (3 - 2 * tx)
        ty = ty * ty * (3 - 2 * ty)
        if wrap:
            x1 = (x0 + 1) % nx
            y1 = (y0 + 1) % ny
            x0 %= nx
            y0 %= ny
        else:
            x0 = np.clip(x0, 0, nx)
            y0 = np.clip(y0, 0, ny)
            x1 = np.clip(x0 + 1, 0, nx)
            y1 = np.clip(y0 + 1, 0, ny)
        a = lat[np.ix_(y0, x0)]
        b = lat[np.ix_(y0, x1)]
        c = lat[np.ix_(y1, x0)]
        d = lat[np.ix_(y1, x1)]
        txg = tx[None, :]
        tyg = ty[:, None]
        top = a + (b - a) * txg
        bot = c + (d - c) * txg
        total += amp * (top + (bot - top) * tyg)
        norm += amp
        amp *= gain
    return total / norm


def _counts(lab, k, wrap, mask=None):
    """Per-colour count of the 8 neighbours of every cell -> (k, h, w)."""
    h, w = lab.shape
    out = np.zeros((k, h, w), dtype=np.int16)
    src = lab if mask is None else np.where(mask, lab, -1)
    for dy, dx in _N8:
        nb = _shift(src, dy, dx, wrap, -1)
        for i in range(k):
            out[i] += nb == i
    return out


def components(lab, wrap):
    """Connected components (4-neighbour). Returns an id per cell: the smallest flat index in its island."""
    h, w = lab.shape
    big = h * w
    ids = np.arange(big).reshape(h, w)
    while True:
        new = ids.copy()
        for dy, dx in _N4:
            nb = _shift(ids, dy, dx, wrap, big)
            same = _shift(lab, dy, dx, wrap, -1) == lab
            new = np.where(same, np.minimum(new, nb), new)
        flat = new.ravel()
        flat = flat[flat]
        flat = flat[flat]
        new = flat.reshape(h, w)
        if np.array_equal(new, ids):
            return ids
        ids = new


def absorb_small(lab, k, min_size, wrap):
    """Islands smaller than min_size take the most common colour around them."""
    if min_size <= 1 or k < 2:
        return lab
    lab = lab.copy()
    for _ in range(3):
        ids = components(lab, wrap)
        sizes = np.bincount(ids.ravel(), minlength=ids.size)
        small = sizes[ids] < min_size
        if not small.any():
            break
        for _ in range(64):
            if not small.any():
                break
            cnt = _counts(lab, k, wrap, mask=~small)
            has = cnt.sum(axis=0) > 0
            fix = small & has
            if not fix.any():
                break
            lab[fix] = np.argmax(cnt, axis=0)[fix]
            small = small & ~fix
    return lab


def smooth(lab, k, passes, merge, wrap, rng):
    """Majority filter: a cell whose neighbours mostly share another colour may switch to it."""
    for _ in range(passes):
        cnt = _counts(lab, k, wrap)
        maj = np.argmax(cnt, axis=0)
        top = np.max(cnt, axis=0)
        own = np.take_along_axis(cnt, lab[None].astype(np.intp), axis=0)[0]
        want = (maj != lab) & (top >= 5) & (top > own)
        roll = rng.random(lab.shape) < merge
        lab = np.where(want & roll, maj, lab)
    return lab


def edge_dither(lab, k, amount, wrap, rng):
    """Digital-camo speckle: cells on a colour border may take a neighbour's colour."""
    if amount <= 0 or k < 2:
        return lab
    for step in range(2):
        cnt = _counts(lab, k, wrap)
        own = np.take_along_axis(cnt, lab[None].astype(np.intp), axis=0)[0]
        border = own < 8
        # pick a random neighbouring colour, weighted by how many neighbours have it
        others = cnt.astype(np.float64)
        np.put_along_axis(others, lab[None].astype(np.intp), 0, axis=0)
        tot = others.sum(axis=0)
        r = rng.random(lab.shape) * np.maximum(tot, 1)
        pick = np.argmax(np.cumsum(others, axis=0) > r[None], axis=0)
        p = amount * (0.55 if step == 0 else 0.25) * (8 - own) / 8 * 2
        flip = border & (tot > 0) & (rng.random(lab.shape) < p)
        lab = np.where(flip, pick, lab)
    return lab


def symmetrize(lab, mode):
    h, w = lab.shape
    lab = lab.copy()
    if mode in ('X', 'QUAD'):
        half = (w + 1) // 2
        lab[:, w - half:] = lab[:, :half][:, ::-1]
    if mode in ('Y', 'QUAD'):
        half = (h + 1) // 2
        lab[h - half:, :] = lab[:half, :][::-1, :]
    return lab


def balance(fields, weights, iters=80):
    """Pick a colour per cell (argmax of biased fields) so coverage matches the weights."""
    k = len(weights)
    w = np.asarray(weights, dtype=float)
    w = w / w.sum()
    bias = np.zeros(k)
    spread = float(np.std(fields[fields > -1e8])) if fields.size else 0.1
    step = 0.6 * max(spread, 1e-3)
    best, best_err = None, 9.0
    for _ in range(iters):
        lab = np.argmax(fields + bias[:, None, None], axis=0)
        cov = np.bincount(lab.ravel(), minlength=k) / lab.size
        err = w - cov
        e = np.abs(err).max()
        if e < best_err:
            best, best_err = lab, e
        if e < 0.004:
            break
        bias += err * step / max(w.max(), 1e-6)
        step *= 0.95
    lab = best
    return lab


# ---------------------------------------------------------------- public

def generate_labels(s: Settings):
    """Colour index per cell, shape (cells_y, cells_x). Row 0 is the top."""
    h, w = max(1, int(s.cells_y)), max(1, int(s.cells_x))
    weights = [max(0.0, float(x)) for x in s.weights]
    k = len(weights)
    if k == 0:
        return np.zeros((h, w), dtype=np.int32)
    if sum(weights) <= 0:
        weights = [1.0] * k
    if k == 1:
        return np.zeros((h, w), dtype=np.int32)

    wrap = bool(s.tileable)
    period = max(1.0, s.spot_size * 2.5)
    fields = np.empty((k, h, w))
    for i in range(k):
        rng = _rng(s.seed, 1, i)
        f = value_noise(h, w, period, rng, wrap)
        if s.noise > 0:
            f = f + (rng.random((h, w)) - 0.5) * s.noise * 0.25
        fields[i] = f
    # colours with zero weight never appear
    for i, wt in enumerate(weights):
        if wt <= 0:
            fields[i] = -1e9
    lab = balance(fields, [x if x > 0 else 1e-9 for x in weights])

    rng = _rng(s.seed, 2)
    lab = absorb_small(lab, k, s.solidity, wrap)
    lab = smooth(lab, k, int(s.edge_passes), float(s.merge), wrap, rng)
    lab = edge_dither(lab, k, float(s.noise), wrap, rng)

    if s.symmetry != 'NONE':
        lab = symmetrize(lab, s.symmetry)
    if s.flip_h:
        lab = lab[:, ::-1]
    if s.flip_v:
        lab = lab[::-1, :]
    return np.ascontiguousarray(lab.astype(np.int32))


def hole_mask(s: Settings):
    """True where the pattern is kept, per cell. Holes are cut on the cell grid so they stay pixelated."""
    h, w = max(1, int(s.cells_y)), max(1, int(s.cells_x))
    keep = np.ones((h, w), dtype=bool)
    yy = (np.arange(h)[:, None] + 0.5) / h
    xx = (np.arange(w)[None, :] + 0.5) / w
    for n, hole in enumerate(s.holes):
        if not hole.enabled:
            continue
        rng = _rng(s.seed, 3, n)
        cx = 0.5 + hole.offset_x * 0.5
        cy = 0.5 - hole.offset_y * 0.5          # +Y moves up
        rx = max(1e-4, hole.width * 0.5)
        ry = max(1e-4, hole.height * 0.5)
        d = np.sqrt(((xx - cx) / rx) ** 2 + ((yy - cy) / ry) ** 2)
        if hole.jagged > 0:
            jag = value_noise(h, w, max(2.0, min(h, w) / 6), rng, False, octaves=2)
            d = d + (jag - 0.5) * hole.jagged * 1.2
        f = min(max(hole.feather, 0.0), 1.0)
        inner = 1.0 - f
        if f > 0:
            t = np.clip((d - inner) / max(f, 1e-6), 0.0, 1.0)   # 0 at the inner edge, 1 outside
            cut = rng.random((h, w)) >= t
        else:
            cut = d < 1.0
        if hole.invert:
            cut = ~cut
        keep &= ~cut
    return keep


def render_rgba(labels, colors, keep, out_w, out_h, transparent=None):
    """Scale the cell grid up to out_w x out_h (nearest) -> float32 RGBA, row 0 at the top."""
    colors = np.asarray(colors, dtype=np.float32).reshape(-1, 3)
    k = len(colors)
    pal = np.ones((max(k, 1), 4), dtype=np.float32)
    if k:
        pal[:, :3] = colors
    if transparent is not None:
        for i, t in enumerate(transparent):
            if t and i < len(pal):
                pal[i, 3] = 0.0
    h, w = labels.shape
    yi = (np.arange(out_h) * h) // out_h
    xi = (np.arange(out_w) * w) // out_w
    lab = labels[np.ix_(yi, xi)]
    rgba = pal[np.clip(lab, 0, len(pal) - 1)]
    if keep is not None:
        rgba[..., 3] *= keep[np.ix_(yi, xi)]
    return rgba


def cell_grid(out_w, out_h, pixel_size):
    p = max(1, int(pixel_size))
    return max(1, int(round(out_w / p))), max(1, int(round(out_h / p)))


def hex_to_rgb(text):
    t = text.strip().lstrip('#')
    if len(t) == 3:
        t = ''.join(c * 2 for c in t)
    if len(t) != 6:
        raise ValueError(f"not a hex colour: {text!r}")
    return tuple(int(t[i:i + 2], 16) / 255.0 for i in (0, 2, 4))


def rgb_to_hex(rgb):
    return ''.join('%02X' % int(round(min(max(c, 0.0), 1.0) * 255)) for c in rgb[:3])
