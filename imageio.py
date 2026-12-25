"""Writes baked pixels to disk exactly as computed: no view transform, real 16-bit PNG."""

import os
import struct
import zlib

import bpy
import numpy as np


def make_relative(image):
    """Remember an image file by its place next to the .blend, so that both can move together."""
    if bpy.data.is_saved and bpy.context.preferences.filepaths.use_relative_paths and not image.filepath.startswith("//"):
        try:
            image.filepath = bpy.path.relpath(image.filepath)
        except ValueError:          # on another drive in Windows
            pass


def to_srgb(x):
    x = np.clip(x, 0, 1)
    return np.where(x <= 0.0031308, x * 12.92, 1.055 * np.power(x, 1 / 2.4) - 0.055)


def write_png(path, pixels, bits):
    """pixels: (h, w, 1 or 3) in 0..1, first row at the bottom like Blender's images."""
    h, w, ch = pixels.shape
    top = 2 ** bits - 1
    data = np.rint(np.clip(pixels[::-1], 0, 1) * top).astype('>u2' if bits == 16 else 'u1')
    rows = np.frombuffer(data.tobytes(), np.uint8).reshape(h, -1)
    packed = np.empty((h, rows.shape[1] + 1), np.uint8)
    packed[:, 0] = 2                        # "up" filter: smaller files
    packed[0, 1:] = rows[0]
    packed[1:, 1:] = rows[1:] - rows[:-1]   # wraps, as PNG expects

    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
    with open(path + ".tmp", "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n")
        f.write(chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, bits, 2 if ch == 3 else 0, 0, 0, 0)))
        f.write(chunk(b"IDAT", zlib.compress(packed.tobytes(), 5)))
        f.write(chunk(b"IEND", b""))
    os.replace(path + ".tmp", path)


def write_exr(path, pixels):
    h, w, ch = pixels.shape
    img = bpy.data.images.new("MG Export", w, h, alpha=False, float_buffer=True, is_data=True)
    try:
        rgba = np.ones((h, w, 4), np.float32)
        rgba[..., :3] = pixels
        img.pixels.foreach_set(rgba.ravel())
        img.file_format = 'OPEN_EXR'
        img.filepath_raw = path
        img.save()
    finally:
        bpy.data.images.remove(img)
