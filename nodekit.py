"""Small helper for writing shader node groups as readable expressions.

Every method adds one node and returns its output socket. Arguments can be
sockets (linked) or plain values (typed into the socket).
"""

import time

import bpy


def set_group(node, tree):
    """node.node_tree = tree, and be sure the sockets are there. While Blender draws a small material picture in
    the background it can skip an update of nodes made at the same moment; asking again is enough."""
    node.node_tree = tree
    for _ in range(100):
        if len(node.inputs) or len(node.outputs):
            return
        time.sleep(.02)
        node.node_tree = None
        node.node_tree = tree


class Kit:
    def __init__(self, tree):
        self.tree = tree

    # ---------------------------------------------------------- plumbing

    def node(self, kind, label="", **attrs):
        n = self.tree.nodes.new("ShaderNode" + kind)
        for k, v in attrs.items():
            setattr(n, k, v)
        if label:
            n.label = label
        return n

    def put(self, socket, value):
        if value is None:
            return
        if isinstance(value, bpy.types.NodeSocket):
            self.tree.links.new(value, socket)
        elif isinstance(value, (tuple, list)) or not hasattr(socket.default_value, "__len__"):
            socket.default_value = value
        else:
            socket.default_value = [value] * len(socket.default_value)

    @staticmethod
    def by_id(sockets, identifier):
        return next(s for s in sockets if s.identifier == identifier)

    # ---------------------------------------------------------- maths

    def math(self, op, a, b=None, c=None, clamp=False, label=""):
        n = self.node("Math", label, operation=op, use_clamp=clamp)
        for i, v in enumerate((a, b, c)):
            self.put(n.inputs[i], v)
        return n.outputs[0]

    def add(self, a, b, **k):
        return self.math('ADD', a, b, **k)

    def sub(self, a, b, **k):
        return self.math('SUBTRACT', a, b, **k)

    def mul(self, a, b, **k):
        return self.math('MULTIPLY', a, b, **k)

    def max(self, a, b, **k):
        return self.math('MAXIMUM', a, b, **k)

    def invert(self, a, **k):
        return self.math('SUBTRACT', 1.0, a, **k)

    def vmath(self, op, a, b=None, label=""):
        n = self.node("VectorMath", label, operation=op)
        self.put(n.inputs[0], a)
        if op == 'SCALE':
            self.put(n.inputs['Scale'], b)
        elif b is not None:
            self.put(n.inputs[1], b)
        return n.outputs['Value'] if op in {'LENGTH', 'DOT_PRODUCT', 'DISTANCE'} else n.outputs['Vector']

    def stretch(self, vec, xyz, label=""):
        return self.vmath('MULTIPLY', vec, xyz, label)

    def combine(self, x=0.0, y=0.0, z=0.0):
        n = self.node("CombineXYZ")
        for s, v in zip(n.inputs, (x, y, z)):
            self.put(s, v)
        return n.outputs[0]

    def separate(self, vec):
        n = self.node("SeparateXYZ")
        self.put(n.inputs[0], vec)
        return n.outputs[0], n.outputs[1], n.outputs[2]

    def remap(self, v, lo, hi, to_lo=0.0, to_hi=1.0, smooth=True, label=""):
        n = self.node("MapRange", label, interpolation_type='SMOOTHSTEP' if smooth else 'LINEAR')
        for s, x in zip(n.inputs, (v, lo, hi, to_lo, to_hi)):
            self.put(s, x)
        return n.outputs[0]

    def _mix(self, kind, dtype, fac, a, b, label, **attrs):
        n = self.node("Mix", label, data_type=dtype, **attrs)
        self.put(self.by_id(n.inputs, "Factor_Float"), fac)
        self.put(self.by_id(n.inputs, "A_" + kind), a)
        self.put(self.by_id(n.inputs, "B_" + kind), b)
        return self.by_id(n.outputs, "Result_" + kind)

    def mix(self, fac, a, b, label=""):
        return self._mix("Float", 'FLOAT', fac, a, b, label)

    def mix_vec(self, fac, a, b, label=""):
        return self._mix("Vector", 'VECTOR', fac, a, b, label)

    def mix_col(self, fac, a, b, blend='MIX', label=""):
        return self._mix("Color", 'RGBA', fac, a, b, label, blend_type=blend)

    def ramp(self, fac, stops, label=""):
        """stops: [(position, grey value)]"""
        n = self.node("ValToRGB", label)
        el = n.color_ramp.elements
        while len(el) < len(stops):
            el.new(0.5)
        for e, (p, v) in zip(el, stops):
            e.position = p
            e.color = (v, v, v, 1)
        self.put(n.inputs[0], fac)
        return n.outputs[0]

    # ---------------------------------------------------------- textures

    def noise(self, vec, scale=5.0, detail=2.0, rough=0.5, distort=0.0, color=False, label="", w=None):
        """w is a fourth dimension: change it to make the pattern boil or flow."""
        n = self.node("TexNoise", label, noise_dimensions='3D' if w is None else '4D')
        if w is not None:
            self.put(n.inputs["W"], w)
        for k, v in (("Vector", vec), ("Scale", scale), ("Detail", detail),
                     ("Roughness", rough), ("Distortion", distort)):
            self.put(n.inputs[k], v)
        return n.outputs[1 if color else 0]

    def voronoi(self, vec, scale=5.0, feature='F1', randomness=1.0, label=""):
        """Returns the node: use .outputs['Distance'] / ['Color']."""
        n = self.node("TexVoronoi", label, feature=feature)
        self.put(n.inputs["Vector"], vec)
        self.put(n.inputs["Scale"], scale)
        self.put(n.inputs["Randomness"], randomness)
        return n

    def wave(self, vec, scale=5.0, kind='BANDS', axis='X', profile='SIN', distort=0.0,
             detail=2.0, detail_scale=1.0, label=""):
        n = self.node("TexWave", label, wave_type=kind, wave_profile=profile)
        setattr(n, 'rings_direction' if kind == 'RINGS' else 'bands_direction', axis)
        for k, v in (("Vector", vec), ("Scale", scale), ("Distortion", distort),
                     ("Detail", detail), ("Detail Scale", detail_scale)):
            self.put(n.inputs[k], v)
        return n.outputs[1]

    def bump(self, height, strength, distance, normal=None):
        n = self.node("Bump")
        self.put(n.inputs["Strength"], strength)
        self.put(n.inputs["Distance"], distance)
        self.put(n.inputs["Height"], height)
        self.put(n.inputs["Normal"], normal)
        return n.outputs[0]

    def group(self, tree, **inputs):
        n = self.node("Group", tree.name)
        set_group(n, tree)
        for k, v in inputs.items():
            self.put(n.inputs[k.replace("_", " ")], v)
        return n

    # ---------------------------------------------------------- layout

    def arrange(self):
        """Left-to-right columns by distance from the output, so the group is readable."""
        depth = {n: 0 for n in self.tree.nodes}
        links = [(l.from_node, l.to_node) for l in self.tree.links]
        for _ in range(len(depth)):
            moved = False
            for a, b in links:
                if depth[a] < depth[b] + 1:
                    depth[a] = depth[b] + 1
                    moved = True
            if not moved:
                break
        columns = {}
        for n, d in depth.items():
            columns.setdefault(d, []).append(n)
        for d, nodes in columns.items():
            y = len(nodes) * 130
            for n in nodes:
                n.location = (-d * 230, y)
                y -= 130 + 24 * sum(1 for s in n.inputs if s.enabled)
