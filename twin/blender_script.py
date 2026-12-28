"""Runs INSIDE Blender. Builds the scene described by $TWIN_SPEC and renders it.

Launched by blender.py, never imported by the app. Everything is made
here from numbers: every surface is a procedural node graph and every
leaf, tile and blade of grass is generated geometry, so nothing is read
from disk or network except the spec itself.
"""
import json
import math
import os

import bpy
import numpy as np

spec = json.load(open(os.environ["TWIN_SPEC"]))
S, P, G = spec["scene"], spec["palette"], spec["setting"]
rng = np.random.default_rng(spec.get("seed", 7))

bpy.ops.wm.read_factory_settings(use_empty=True)
sc = bpy.context.scene
sc.render.engine = "CYCLES"
sc.cycles.device = "CPU"
sc.cycles.samples = spec["samples"]
sc.cycles.use_adaptive_sampling = True
sc.cycles.adaptive_threshold = 0.03
sc.cycles.use_denoising = True
sc.cycles.max_bounces = 6
sc.cycles.transparent_max_bounces = 12
sc.cycles.sample_clamp_indirect = 6.0
sc.render.resolution_x = spec["width"]
sc.render.resolution_y = spec["height"]
sc.render.image_settings.file_format = "PNG"
sc.render.filepath = spec["out"]
sc.view_settings.view_transform = "Filmic"
sc.view_settings.look = "Medium High Contrast"
sc.view_settings.exposure = spec["exposure"]


# ------------------------------------------------------------- meshes
def face_uvs(me):
    """Metre-scale UVs: u along each face, v up it. Blender's Brick
    texture ignores z, so without this every course is a vertical smear."""
    n = len(me.polygons)
    if not n:
        return
    uv = me.uv_layers.new(name="UVMap")
    for poly in me.polygons:
        nx, ny, nz = poly.normal
        L = math.hypot(nx, ny)
        if L > 0.05:
            t1 = (-ny / L, nx / L, 0.0)
            t2 = (ny * 0 - nz * t1[1], nz * t1[0] - nx * 0,
                  nx * t1[1] - ny * t1[0])
        else:
            t1, t2 = (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)
        for li in poly.loop_indices:
            p = me.vertices[me.loops[li].vertex_index].co
            uv.data[li].uv = (sum(p[k] * t1[k] for k in range(3)),
                              sum(p[k] * t2[k] for k in range(3)))


def add(name, me, mat, smooth=False):
    ob = bpy.data.objects.new(name, me)
    me.materials.append(mat)
    if smooth:
        me.polygons.foreach_set("use_smooth", [True] * len(me.polygons))
    sc.collection.objects.link(ob)
    return ob


def mesh(name, verts, faces, mat, uvs=False, smooth=False):
    me = bpy.data.meshes.new(name)
    me.from_pydata([tuple(v) for v in verts], [], [tuple(f) for f in faces])
    me.update()
    if uvs:
        face_uvs(me)
    return add(name, me, mat, smooth)


def big(name, verts, faces, mat, rnd=None, smooth=False, link=True):
    """Many small faces at once. faces is (M, 3) or (M, 4)."""
    verts = np.asarray(verts, np.float32)
    faces = np.asarray(faces, np.int32)
    me = bpy.data.meshes.new(name)
    k = faces.shape[1]
    me.vertices.add(len(verts))
    me.vertices.foreach_set("co", verts.ravel())
    me.loops.add(faces.size)
    me.loops.foreach_set("vertex_index", faces.ravel())
    me.polygons.add(len(faces))
    me.polygons.foreach_set("loop_start", np.arange(len(faces)) * k)
    if rnd is not None:
        at = me.attributes.new("rnd", "FLOAT", "POINT")
        at.data.foreach_set("value", np.asarray(rnd, np.float32))
    me.update(calc_edges=True)
    me.validate()
    if not link:
        me.materials.append(mat)
        return me
    return add(name, me, mat, smooth)


# ---------------------------------------------------------- materials
def new_mat(name):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    nt = m.node_tree
    return m, nt, nt.nodes["Principled BSDF"]


def node(nt, kind, **inputs):
    n = nt.nodes.new(kind)
    for k, v in inputs.items():
        n.inputs[k.replace("_", " ")].default_value = v
    return n


def maths(nt, op, a, b=None):
    n = nt.nodes.new("ShaderNodeMath")
    n.operation = op
    for i, x in enumerate((a, b)):
        if x is None:
            continue
        if isinstance(x, (int, float)):
            n.inputs[i].default_value = x
        else:
            nt.links.new(n.inputs[i], x)
    return n.outputs[0]


def ramp(nt, fac, stops):
    n = nt.nodes.new("ShaderNodeValToRGB")
    el = n.color_ramp.elements
    while len(el) < len(stops):
        el.new(0.5)
    for e, (pos, col) in zip(el, stops):
        e.position = pos
        e.color = (*col, 1)
    nt.links.new(n.inputs["Fac"], fac)
    return n.outputs["Color"]


def mix(nt, fac, a, b, mode="MIX"):
    n = nt.nodes.new("ShaderNodeMix")
    n.data_type = "RGBA"
    n.blend_type = mode
    for sock, x in ((n.inputs["Factor"], fac), (n.inputs[6], a),
                    (n.inputs[7], b)):
        if isinstance(x, (int, float)):
            sock.default_value = x
        elif isinstance(x, tuple):
            sock.default_value = (*x, 1)
        else:
            nt.links.new(sock, x)
    return n.outputs[2]


def noise(nt, vec, scale, detail=4.0, rough=0.55):
    n = node(nt, "ShaderNodeTexNoise", Scale=scale, Detail=detail,
             Roughness=rough)
    nt.links.new(n.inputs["Vector"], vec)
    return n.outputs["Fac"]


def bump(nt, bsdf, height, dist, strength=1.0, under=None):
    n = node(nt, "ShaderNodeBump", Strength=strength, Distance=dist)
    nt.links.new(n.inputs["Height"], height)
    if under is not None:
        nt.links.new(n.inputs["Normal"], under)
    nt.links.new(bsdf.inputs["Normal"], n.outputs["Normal"])
    return n.outputs["Normal"]


def shade(rgb, k):
    return tuple(min(1.0, c * k) for c in rgb)


def brickwork(name, rgb, upright=False):
    """Stretcher bond: 215 x 65 bricks in 10 mm joints. Every brick gets
    its own tone, because a wall of identical bricks is what gives a
    computer picture away first."""
    m, nt, b = new_mat(name)
    uv = nt.nodes.new("ShaderNodeUVMap")
    uv.uv_map = "UVMap"
    sep = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(sep.inputs[0], uv.outputs[0])
    u, v = sep.outputs[0], sep.outputs[1]
    if upright:
        u, v = v, u
    comb = nt.nodes.new("ShaderNodeCombineXYZ")
    nt.links.new(comb.inputs[0], u)
    nt.links.new(comb.inputs[1], v)
    tex = nt.nodes.new("ShaderNodeTexBrick")
    tex.offset, tex.offset_frequency = 0.0 if upright else 0.5, 2
    for k, x in (("Scale", 1.0), ("Mortar Size", 0.0048),
                 ("Mortar Smooth", 0.25), ("Bias", 0.0),
                 ("Brick Width", 0.225), ("Row Height", 0.075)):
        tex.inputs[k].default_value = x
    nt.links.new(tex.inputs["Vector"], comb.outputs[0])
    joint = tex.outputs["Fac"]                     # 1 in the MORTAR
    # which brick is this? -> a random number per brick
    row = maths(nt, "FLOOR", maths(nt, "DIVIDE", v, 0.075))
    shift = 0.0 if upright else maths(
        # Blender's node slides the EVEN courses along
        nt, "MULTIPLY", maths(nt, "SUBTRACT", 1.0, maths(
            nt, "PINGPONG", row, 1.0)), 0.1125)
    col = maths(nt, "FLOOR", maths(
        nt, "DIVIDE", maths(nt, "ADD", u, shift), 0.225))
    cell = nt.nodes.new("ShaderNodeCombineXYZ")
    nt.links.new(cell.inputs[0], col)
    nt.links.new(cell.inputs[1], row)
    wn = nt.nodes.new("ShaderNodeTexWhiteNoise")
    wn.noise_dimensions = "2D"
    nt.links.new(wn.inputs["Vector"], cell.outputs[0])
    tone = ramp(nt, wn.outputs["Value"], [
        (0.0, shade(rgb, 0.42)), (0.10, shade(rgb, 0.72)),
        (0.45, rgb), (0.75, (min(1, rgb[0] * 1.22), rgb[1] * 1.35,
                             rgb[2] * 1.25)),
        (1.0, (min(1, rgb[0] * 1.45), rgb[1] * 1.9, rgb[2] * 1.7))])
    geo = nt.nodes.new("ShaderNodeNewGeometry")
    pos = geo.outputs["Position"]
    grit = noise(nt, pos, 95.0, 5.0, 0.7)
    face = mix(nt, 0.55, tone, ramp(nt, grit, [
        (0.25, (0.45, 0.45, 0.45)), (0.7, (1.25, 1.22, 1.2))]), "MULTIPLY")
    mortar = mix(nt, noise(nt, pos, 40.0), (0.23, 0.205, 0.17),
                 (0.36, 0.33, 0.285))
    base = mix(nt, joint, face, mortar)
    # weathering: soft streaks, and damp splashed up from the ground
    base = mix(nt, 0.55, base, ramp(nt, noise(nt, pos, 0.55, 6.0), [
        (0.3, (0.72, 0.70, 0.68)), (0.65, (1.08, 1.06, 1.04))]), "MULTIPLY")
    z = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(z.inputs[0], pos)
    low = nt.nodes.new("ShaderNodeMapRange")
    nt.links.new(low.inputs[0], maths(nt, "ADD", z.outputs[2], maths(
        nt, "MULTIPLY", noise(nt, pos, 3.0), -0.35)))
    for i, x in enumerate((-0.15, 0.35, 0.62, 1.0), 1):
        low.inputs[i].default_value = x
    base = mix(nt, 1.0, base, low.outputs[0], "MULTIPLY")
    nt.links.new(b.inputs["Base Color"], base)
    b.inputs["Roughness"].default_value = 0.9
    b.inputs["Specular IOR Level"].default_value = 0.22
    # joints are RAKED BACK: height is one minus the mortar mask
    h1 = bump(nt, b, maths(nt, "SUBTRACT", 1.0, joint), 0.006, 0.9)
    bump(nt, b, grit, 0.0022, 0.6, under=h1)
    return m


def plain(name, rgb, rough=0.6, grain=None, spec_level=0.35, depth=0.001,
          vary=0.0, metallic=0.0, glow=0.0):
    m, nt, b = new_mat(name)
    if glow:                      # thin cloth, lit from the room side too
        b.inputs["Emission Color"].default_value = (*rgb, 1)
        b.inputs["Emission Strength"].default_value = glow
    b.inputs["Base Color"].default_value = (*rgb, 1)
    b.inputs["Roughness"].default_value = rough
    b.inputs["Specular IOR Level"].default_value = spec_level
    b.inputs["Metallic"].default_value = metallic
    if grain:
        pos = nt.nodes.new("ShaderNodeNewGeometry").outputs["Position"]
        n = noise(nt, pos, grain, 6.0, 0.65)
        bump(nt, b, n, depth, 0.7)
        if vary:
            nt.links.new(b.inputs["Base Color"], mix(
                nt, noise(nt, pos, grain * 0.06, 5.0), shade(rgb, 1 - vary),
                shade(rgb, 1 + vary)))
    return m


def each(name, rgb):
    """Concrete where every separate piece has weathered its own amount,
    with lichen and tyre marks across the lot."""
    m, nt, b = new_mat(name)
    geo = nt.nodes.new("ShaderNodeNewGeometry")
    pos = geo.outputs["Position"]
    col = mix(nt, geo.outputs["Random Per Island"], shade(rgb, 0.82),
              shade(rgb, 1.18))
    col = mix(nt, 0.8, col, ramp(nt, noise(nt, pos, 1.3, 7.0, 0.65), [
        (0.32, (0.66, 0.65, 0.61)), (0.66, (1.16, 1.15, 1.13))]), "MULTIPLY")
    grit = noise(nt, pos, 60.0, 5.0, 0.7)
    col = mix(nt, 0.5, col, ramp(nt, grit, [
        (0.3, (0.7, 0.7, 0.7)), (0.7, (1.25, 1.25, 1.25))]), "MULTIPLY")
    nt.links.new(b.inputs["Base Color"], col)
    b.inputs["Roughness"].default_value = 0.94
    b.inputs["Specular IOR Level"].default_value = 0.25
    bump(nt, b, grit, 0.003, 0.6)
    return m


def by_rnd(name, stops, rough=0.8, translucent=0.0, grain=None, spec_level=0.3):
    """A material whose colour comes from each piece's own random number."""
    m, nt, b = new_mat(name)
    at = nt.nodes.new("ShaderNodeAttribute")
    at.attribute_name = "rnd"
    col = ramp(nt, at.outputs["Fac"], stops)
    if grain:
        pos = nt.nodes.new("ShaderNodeNewGeometry").outputs["Position"]
        n = noise(nt, pos, grain, 6.0, 0.7)
        col = mix(nt, 0.7, col, ramp(nt, noise(nt, pos, 0.9, 6.0), [
            (0.3, (0.6, 0.6, 0.6)), (0.7, (1.25, 1.22, 1.15))]), "MULTIPLY")
        bump(nt, b, n, 0.002, 0.7)
    nt.links.new(b.inputs["Base Color"], col)
    b.inputs["Roughness"].default_value = rough
    b.inputs["Specular IOR Level"].default_value = spec_level
    if translucent:
        tr = nt.nodes.new("ShaderNodeBsdfTranslucent")
        nt.links.new(tr.inputs["Color"], col)
        mx = nt.nodes.new("ShaderNodeMixShader")
        mx.inputs[0].default_value = translucent
        nt.links.new(mx.inputs[1], b.outputs[0])
        nt.links.new(mx.inputs[2], tr.outputs[0])
        nt.links.new(nt.nodes["Material Output"].inputs["Surface"],
                     mx.outputs[0])
    return m


def glass(name, frosted=False):
    """Reflects the sky by angle, and lets you see in where it doesn't."""
    m, nt, b = new_mat(name)
    fr = node(nt, "ShaderNodeFresnel", IOR=1.62)
    gl = nt.nodes.new("ShaderNodeBsdfGlossy")
    gl.inputs["Roughness"].default_value = 0.25 if frosted else 0.012
    gl.inputs["Color"].default_value = (0.93, 0.97, 0.96, 1)
    tr = nt.nodes.new("ShaderNodeBsdfTransparent")
    tr.inputs["Color"].default_value = (
        (0.35, 0.40, 0.38, 1) if frosted else (0.72, 0.80, 0.77, 1))
    fac = maths(nt, "ADD", maths(nt, "MULTIPLY", fr.outputs[0], 1.6), 0.06)
    mx = nt.nodes.new("ShaderNodeMixShader")
    nt.links.new(mx.inputs[0], fac)
    nt.links.new(mx.inputs[1], tr.outputs[0])
    nt.links.new(mx.inputs[2], gl.outputs[0])
    nt.links.new(nt.nodes["Material Output"].inputs["Surface"], mx.outputs[0])
    return m


def shingles(name, rgb):
    """Shader-only roof, for houses in the background."""
    m, nt, b = new_mat(name)
    uv = nt.nodes.new("ShaderNodeUVMap")
    tex = nt.nodes.new("ShaderNodeTexBrick")
    for k, x in (("Scale", 1.0), ("Mortar Size", 0.004), ("Bias", 0.0),
                 ("Brick Width", 0.165), ("Row Height", 0.10)):
        tex.inputs[k].default_value = x
    tex.inputs["Color1"].default_value = (*shade(rgb, 1.15), 1)
    tex.inputs["Color2"].default_value = (*shade(rgb, 0.75), 1)
    tex.inputs["Mortar"].default_value = (*shade(rgb, 0.25), 1)
    nt.links.new(tex.inputs["Vector"], uv.outputs[0])
    nt.links.new(b.inputs["Base Color"], tex.outputs["Color"])
    b.inputs["Roughness"].default_value = 0.85
    bump(nt, b, maths(nt, "SUBTRACT", 1.0, tex.outputs["Fac"]), 0.012)
    return m


wall_rgb, roof_rgb = tuple(P["wall_rgb"]), tuple(P["roof_rgb"])
WALL = brickwork("Wall", wall_rgb) if P["wall_is_masonry"] else \
    plain("Render", wall_rgb, 0.92, 60.0, 0.2, 0.004, 0.12)
MAT = {
    "wall": WALL,
    "upper": plain("Upper", tuple(P["upper_rgb"]), 0.92, 55.0, 0.2, 0.004,
                   0.10),
    "dressing": brickwork("Dressing", shade(tuple(P["brick_rgb"]), 1.1)),
    "felt": plain("RoofFelt", (0.060, 0.062, 0.058), 0.95, 18.0, 0.15, 0.004,
                  0.35),
    "soldier": brickwork("Soldier", shade(wall_rgb, 0.92), upright=True)
    if P["wall_is_masonry"] else WALL,
    "roof": shingles("RoofFar", roof_rgb),
    "frame": plain("Frame", tuple(P["frame_rgb"]), 0.28, spec_level=0.5),
    "fascia": plain("Fascia", tuple(P["frame_rgb"]), 0.38, spec_level=0.45),
    "gutter": plain("Gutter", (0.018, 0.018, 0.019), 0.35, spec_level=0.5),
    "glass": glass("Glass"),
    "obscure": glass("Obscure", frosted=True),
    "door": plain("Door", tuple(P["door_rgb"]), 0.32, spec_level=0.5),
    "metal": plain("Metal", (0.62, 0.61, 0.58), 0.25, metallic=1.0),
    "sill": plain("Sill", (0.36, 0.34, 0.30), 0.85, 30.0, 0.25, 0.002, 0.2),
    "room": plain("Room", (0.20, 0.18, 0.155), 0.95),
    "curtain": plain("Curtain", (0.66, 0.62, 0.54), 0.95),
    "mortar": plain("Mortar", (0.30, 0.28, 0.25), 0.95, 50.0),
    "lead": plain("Lead", (0.13, 0.14, 0.15), 0.55, 20.0),
    "pot": plain("Pot", (0.27, 0.10, 0.055), 0.8, 30.0, vary=0.2),
    "doorx": plain("OtherDoors", (0.62, 0.61, 0.58), 0.35, spec_level=0.5),
    "white": plain("Painted", (0.70, 0.69, 0.66), 0.7, 40.0, vary=0.08),
    "timber": plain("Timber", (0.055, 0.032, 0.022), 0.85, 30.0, vary=0.35),
    "slab": each("Slab", (0.205, 0.180, 0.145)),
    "planter": plain("Planter", (0.42, 0.42, 0.42), 0.6, 30.0, vary=0.1),
    "net": plain("Net", (0.78, 0.79, 0.77), 0.95, glow=0.16),
    "sooty": brickwork("Sooty", (0.085, 0.074, 0.066)),
    "joint": plain("Joint", (0.060, 0.062, 0.034), 0.98, 40.0, vary=0.4),
}


def tiles_of(name, rgb):
    return by_rnd(name, [(0.0, shade(rgb, 0.55)), (0.35, shade(rgb, 0.9)),
                         (0.8, shade(rgb, 1.25)),
                         (1.0, (rgb[0] * 1.5, rgb[1] * 1.55, rgb[2] * 1.4))],
                  0.82, grain=45.0)


TILE = tiles_of("Tile", roof_rgb)
LEAN_TILE = tiles_of("LeanTile", (0.082, 0.043, 0.030))
# On an old roof the ridge and hips have been bedded again in buff tiles.
CAP = tiles_of("Cap", (0.25, 0.165, 0.085)) if P.get("roof_aged") else TILE
LEAF = by_rnd("Leaf", [(0.0, (0.020, 0.045, 0.012)), (0.5, (0.050, 0.108, 0.022)),
                       (0.9, (0.095, 0.175, 0.038)), (1.0, (0.16, 0.22, 0.06))],
              0.5, translucent=0.32)
TREE = by_rnd("TreeLeaf", [(0.0, (0.022, 0.046, 0.014)),
                           (0.6, (0.055, 0.105, 0.026)),
                           (1.0, (0.115, 0.165, 0.048))], 0.55,
              translucent=0.35)
BLADE = by_rnd("Blade", [(0.0, (0.045, 0.090, 0.018)), (0.55, (0.100, 0.180, 0.036)),
                         (0.9, (0.155, 0.235, 0.056)), (1.0, (0.29, 0.27, 0.12))],
               0.55, translucent=0.35)
BARK = plain("Bark", (0.075, 0.055, 0.040), 0.95, 25.0, depth=0.01, vary=0.3)
SOIL = plain("Soil", (0.070, 0.098, 0.030), 0.98, 14.0, spec_level=0.05,
             depth=0.05, vary=0.5)
SLAB = MAT["slab"]
KERB = plain("Kerb", (0.34, 0.33, 0.31), 0.9, 30.0, depth=0.003, vary=0.2)
TARMAC = plain("Tarmac", (0.048, 0.048, 0.050), 0.88, 130.0, depth=0.004,
               vary=0.28)
FENCE = by_rnd("Fence", [(0.0, (0.10, 0.062, 0.035)), (1.0, (0.21, 0.135, 0.08))],
               0.9, grain=30.0)


# ------------------------------------------------------ roof coverings
def lay_tiles(polys):
    """Plain tiles laid course by course, half-bonded, each a hair out."""
    V, F, R = [], [], []
    k = 0
    for item in polys:
        poly = np.array(item["poly"], float)
        p, q = (np.array(c, float) for c in item["eave"])
        u = (q - p) / np.linalg.norm(q - p)
        nrm = np.cross(poly[1] - poly[0], poly[2] - poly[0])
        nrm /= np.linalg.norm(nrm)
        if nrm[2] < 0:
            nrm = -nrm
        v = np.cross(nrm, u)
        if v[2] < 0:
            v = -v
        pu, pv = (poly - p) @ u, (poly - p) @ v
        gauge, wide = 0.100, 0.165
        for r in range(int(pv.max() / gauge) + 1):
            vm = min(r * gauge + gauge * 0.5, pv.max() - 1e-4)
            xs = []
            for i in range(len(poly)):
                j = (i + 1) % len(poly)
                a, b = pv[i], pv[j]
                if (a <= vm < b) or (b <= vm < a):
                    xs.append(pu[i] + (vm - a) / (b - a) * (pu[j] - pu[i]))
            if len(xs) < 2:
                continue
            lo, hi = min(xs), max(xs)
            n0 = math.floor(lo / wide) - 1
            for c in range(n0, int(hi / wide) + 2):
                s0 = c * wide + (wide / 2 if r % 2 else 0.0)
                a, b = max(lo, s0 + 0.0015), min(hi, s0 + wide - 0.0015)
                if b - a < 0.012:
                    continue
                j1, j2, j3 = rng.normal(0, 1, 3)
                v0 = r * gauge - 0.030 + j1 * 0.0016
                v1 = v0 + gauge + 0.045
                h0, h1 = 0.034 + j2 * 0.0016, 0.012
                tilt = j3 * 0.0012
                t = 0.012
                quad = ((a, v0, h0 + tilt), (b, v0, h0 - tilt),
                        (b, v1, h1), (a, v1, h1))
                for s, w_, h in quad:
                    V.append(p + u * s + v * w_ + nrm * h)
                for s, w_, h in quad:
                    V.append(p + u * s + v * w_ + nrm * (h - t))
                F += [(k, k + 1, k + 2, k + 3), (k + 4, k + 5, k + 1, k),
                      (k + 4, k, k + 3, k + 7), (k + 1, k + 5, k + 6, k + 2)]
                R += [rng.random()] * 8
                k += 8
    if V:
        big("tiles", V, F, TILE, R)


def lay_rolled(polys, mat=None):
    """Big interlocking concrete tiles: a roll and a trough to each, laid
    in straight lines up the roof, every course standing on the last."""
    V, F, R = [], [], []
    k, m = 0, 9
    gauge = 0.345

    def roll(t):
        return 0.028 * max(0.0, math.sin(2 * math.pi * t)) ** 0.8
    for item in polys:
        poly = np.array(item["poly"], float)
        p, q = (np.array(c, float) for c in item["eave"])
        u = (q - p) / np.linalg.norm(q - p)
        # whole tiles to the eave, so two halves of a pair meet flat
        run = np.linalg.norm(q - p)
        wide = run / max(1, round(run / 0.300))
        nrm = np.cross(poly[1] - poly[0], poly[2] - poly[0])
        nrm /= np.linalg.norm(nrm)
        if nrm[2] < 0:
            nrm = -nrm
        v = np.cross(nrm, u)
        if v[2] < 0:
            v = -v
        pu, pv = (poly - p) @ u, (poly - p) @ v

        def span(h):
            h, xs = min(max(h, 1e-4), pv.max() - 1e-4), []
            for i in range(len(poly)):
                j = (i + 1) % len(poly)
                a, b = pv[i], pv[j]
                if (a <= h < b) or (b <= h < a):
                    xs.append(pu[i] + (h - a) / (b - a) * (pu[j] - pu[i]))
            return (min(xs), max(xs)) if len(xs) > 1 else (0.0, 0.0)
        for r in range(int(pv.max() / gauge) + 1):
            v0, v1 = r * gauge - 0.035, min((r + 1) * gauge + 0.03, pv.max())
            (a0, b0), (a1, b1) = span(v0), span(v1)
            lo, hi = min(a0, a1), max(b0, b1)
            for c in range(math.floor(lo / wide) - 1, int(hi / wide) + 2):
                s0 = c * wide
                if s0 + wide < lo + 1e-6 or s0 > hi - 1e-6:
                    continue
                lift = rng.normal(0, 0.0015)
                x = rng.random()
                for h, a, b, base in ((v0, a0, b0, 0.052), (v1, a1, b1, 0.014),
                                      (v0, a0, b0, 0.018)):
                    for i in range(m):
                        s = min(max(s0 + wide * i / (m - 1), a), b)
                        # the height where it is CUT, or a cut tile keeps
                        # its whole roll standing up as a fin
                        V.append(p + u * s + v * h + nrm * (
                            base + roll((s - s0) / wide) + lift))
                        R.append(x)
                F += [(k + i, k + i + 1, k + m + i + 1, k + m + i)
                      for i in range(m - 1)]
                F += [(k + 2 * m + i, k + 2 * m + i + 1, k + i + 1, k + i)
                      for i in range(m - 1)]
                k += 3 * m
    if V:
        big("tiles", V, F, mat or TILE, R)


def lay_ridge(lines):
    V, F, R = [], [], []
    k, m = 0, 9
    for a, b in lines:
        a, b = np.array(a, float), np.array(b, float)
        L = np.linalg.norm(b - a)
        d = (b - a) / L
        side = np.cross(d, (0, 0, 1.0))
        side /= np.linalg.norm(side)
        up = np.cross(side, d)
        n = max(1, round(L / 0.30))
        for i in range(n):
            c0 = a + d * (L * i / n + 0.004)
            c1 = a + d * (L * (i + 1) / n - 0.004)
            lift = rng.normal(0, 0.002)
            x = rng.random()
            for c, rad in ((c0, 0.118), (c1, 0.112)):
                for j in range(m):
                    t = math.pi * j / (m - 1)
                    V.append(c + side * math.cos(t) * rad
                             + up * (math.sin(t) * rad * 0.82 - 0.012 + lift))
                    R.append(x)
            F += [(k + j, k + j + 1, k + m + j + 1, k + m + j)
                  for j in range(m - 1)]
            k += 2 * m
    if V:
        big("ridge", V, F, CAP, R, smooth=True)


def house(blk, near):
    v, faces = blk["shell"]["verts"], blk["shell"]["faces"]
    mesh("walls", v, [f for k, f in faces if k == "wall"], MAT["wall"], uvs=True)
    up = [f for k, f in faces if k == "upper"]
    if up:
        mesh("upper", v, up, MAT["upper"])
    more = blk["planes"][blk["measured"]:]
    if more and not near:
        for p in more:
            mesh("roof", p["poly"], [tuple(range(len(p["poly"])))],
                 MAT["roof"], uvs=True)
    if blk["lean"]:
        lay_rolled(blk["lean"], LEAN_TILE)
        for p in blk["lean"]:
            mesh("felt", p["poly"], [tuple(range(len(p["poly"])))],
                 MAT["gutter"])
    roofs = [f for k, f in faces if k == "roof"]
    if near and blk["roof_kind"] != "flat":
        (lay_rolled if P.get("roof_rolled") else lay_tiles)(blk["planes"])
        lay_ridge(blk["ridges"])
        # felt under the tiles, so no daylight shows between them
        mesh("felt", v, roofs, MAT["gutter"])
        for p in more:
            mesh("felt", p["poly"], [tuple(range(len(p["poly"])))],
                 MAT["gutter"])
    elif blk["roof_kind"] == "flat":
        mesh("roof", v, roofs, MAT["felt"])
    else:
        mesh("roof", v, roofs, MAT["roof"], uvs=True)
        if blk["ridges"]:
            lay_ridge(blk["ridges"])
    for part in blk["parts"]:
        mesh(part["mat"], part["verts"], part["faces"], MAT[part["mat"]],
             uvs=part["mat"] in ("wall", "soldier", "sooty", "dressing"),
             smooth=part["mat"] in ("curtain", "pot"))


for b in S["blocks"]:
    house(b, True)
for b in S["context"]:
    house(b, b.get("near", False))


# --------------------------------------------------------- the setting
def leaves(centres, normals, size, mat, name, link=True, spread=0.9):
    """Two-triangle leaves, folded along the middle, facing roughly out."""
    n = len(centres)
    d = normals + rng.normal(0, spread, (n, 3))
    d /= np.linalg.norm(d, axis=1, keepdims=True) + 1e-9
    t = np.cross(d, rng.normal(0, 1, (n, 3)))
    t /= np.linalg.norm(t, axis=1, keepdims=True) + 1e-9
    b = np.cross(d, t)
    s = size * rng.uniform(0.6, 1.35, (n, 1))
    pts = np.stack([centres - t * s, centres + b * s * 0.42 + d * s * 0.16,
                    centres + t * s, centres - b * s * 0.42 + d * s * 0.16], 1)
    i = np.arange(n)[:, None] * 4
    f = np.concatenate([i + [0, 1, 2], i + [0, 2, 3]])
    r = np.repeat(np.clip(rng.normal(0.5, 0.22, n), 0, 1), 4)
    return big(name, pts.reshape(-1, 3), f, mat, r, link=link)


GROUND = G.get("ground")
if GROUND:
    GZ = np.array(GROUND["z"], float)


def gz(x, y):
    """Surveyed height of the ground; flat when there is no survey."""
    x, y = np.asarray(x, float), np.asarray(y, float)
    if not GROUND:
        return np.zeros(x.shape)
    u = np.clip((x - GROUND["x0"]) / GROUND["step"], 0,
                GZ.shape[1] - 1.000001)
    v = np.clip((y - GROUND["y0"]) / GROUND["step"], 0,
                GZ.shape[0] - 1.000001)
    i, j = u.astype(int), v.astype(int)
    f, g = u - i, v - j
    return (GZ[j, i] * (1 - f) * (1 - g) + GZ[j, i + 1] * f * (1 - g)
            + GZ[j + 1, i] * (1 - f) * g + GZ[j + 1, i + 1] * f * g)


def on_ground(verts):
    """Vertices whose z is a height above the ground, moved onto it."""
    v = np.array(verts, float)
    v[:, 2] += gz(v[:, 0], v[:, 1])
    return v


def hedge(p, q, height, thick, dense=2900):
    p, q = np.array(p, float), np.array(q, float)
    L = np.linalg.norm(q - p)
    if L < 0.3:
        return
    u = np.append((q - p) / L, 0)
    n = np.array([u[1], -u[0], 0.0])
    area = 2 * L * height + L * thick + 2 * thick * height
    N = int(area * dense)
    pick = rng.random(N) * area
    s, z = rng.random(N) * L, rng.random(N) * height
    o = (rng.random(N) - 0.5) * thick
    nor = np.zeros((N, 3))
    A = pick < 2 * L * height
    sg = np.where(rng.random(N) < 0.5, -1.0, 1.0)
    T = (~A) & (pick < 2 * L * height + L * thick)
    E = ~(A | T)
    o[A] = sg[A] * thick / 2
    nor[A] = n * sg[A][:, None]
    z[T] = height
    nor[T] = (0, 0, 1)
    s[E] = np.where(sg[E] > 0, L, 0)
    nor[E] = u * sg[E][:, None]
    lump = (np.sin(s * 5.1 + z * 3.3) + np.sin(s * 2.3 + 1.7)
            + np.sin(z * 7.0 + s)) * 0.022
    c = (np.append(p, 0) + s[:, None] * u + o[:, None] * n
         + z[:, None] * np.array([0, 0, 1.0]))
    c += nor * (lump + rng.normal(0, 0.028, N))[:, None]
    c[:, 2] = np.maximum(c[:, 2], 0.02) + gz(c[:, 0], c[:, 1])
    leaves(c, nor, 0.024, LEAF, "hedge")
    # a second, sparser layer deeper in, so gaps show leaf and not a box
    k = rng.random(N) < 0.45
    leaves(c[k] - nor[k] * rng.uniform(0.04, 0.11, (k.sum(), 1)), nor[k],
           0.026, LEAF, "hedgein", spread=1.4)
    m = max(0.03, thick / 2 - 0.13)
    k = max(1, int(L / 0.7))
    v = [np.append(p, z_) + u * a + n * b_
         for a in np.linspace(0.13, L - 0.13, k + 1)
         for b_, z_ in ((-m, 0), (m, 0), (m, height - 0.13),
                        (-m, height - 0.13))]
    f = [(4 * i + j, 4 * i + 4 + j, 4 * i + 4 + (j + 1) % 4,
          4 * i + (j + 1) % 4) for i in range(k) for j in (1, 2, 3)]
    mesh("hedgecore", on_ground(v), f + [(0, 1, 2, 3), (4 * k + 3, 4 * k + 2,
                                                       4 * k + 1, 4 * k)],
         SOIL)


def shrub(x, y, r, mat=None, n=5200):
    d = rng.normal(0, 1, (n, 3))
    d /= np.linalg.norm(d, axis=1, keepdims=True)
    d[:, 2] = np.abs(d[:, 2]) * 1.0
    lump = 1 + 0.13 * np.sin(d[:, 0] * 7 + x) * np.sin(d[:, 1] * 6 + y)
    c = d * r * (lump * rng.uniform(0.82, 1.03, n))[:, None] + (
        x, y, 0.05 + float(gz(x, y)))
    leaves(c, d, 0.030, mat or LEAF, "shrub")


def in_poly(pts, poly):
    x, y = pts[:, 0], pts[:, 1]
    ok = np.zeros(len(pts), bool)
    for (x0, y0), (x1, y1) in zip(poly, poly[1:] + poly[:1]):
        hit = (y0 > y) != (y1 > y)
        with np.errstate(divide="ignore", invalid="ignore"):
            ok ^= hit & (x < (x1 - x0) * (y - y0) / (y1 - y0) + x0)
    return ok


def lawn(poly, cam, near_density=5200):
    """Blades where the camera can see blades; it thins with distance."""
    xs, ys = [p[0] for p in poly], [p[1] for p in poly]
    area = (max(xs) - min(xs)) * (max(ys) - min(ys))
    N = min(int(area * near_density), 900000)
    pts = np.column_stack([rng.uniform(min(xs), max(xs), N),
                           rng.uniform(min(ys), max(ys), N)])
    dist = np.hypot(pts[:, 0] - cam[0], pts[:, 1] - cam[1])
    keep = rng.random(N) < np.clip((8.0 / np.maximum(dist, 1.0)) ** 1.3, 0.06, 1)
    pts, dist = pts[keep], dist[keep]
    ok = in_poly(pts, [tuple(p) for p in poly])
    pts, dist = pts[ok], dist[ok]
    n = len(pts)
    if not n:
        return
    a = rng.uniform(0, 2 * np.pi, n)
    dr = np.column_stack([np.cos(a), np.sin(a)])
    w = 0.0022 * np.clip(dist / 8.0, 1, 4)
    h = rng.uniform(0.022, 0.058, n)
    bend = dr[:, ::-1] * (1, -1) * (h * rng.uniform(0.1, 0.75, n))[:, None]
    z = gz(pts[:, 0], pts[:, 1])
    V = np.stack([
        np.column_stack([pts - dr * w[:, None], z]),
        np.column_stack([pts + dr * w[:, None], z]),
        np.column_stack([pts + bend, z + h])], 1).reshape(-1, 3)
    F = np.arange(3 * n).reshape(-1, 3)
    patch = 0.5 + 0.16 * np.sin(pts[:, 0] * 1.3) * np.sin(pts[:, 1] * 1.7 + 1)
    big("grass", V, F, BLADE,
        np.repeat(np.clip(patch + rng.normal(0, 0.2, n), 0, 1), 3))


def flat_poly(name, poly, z, mat, uvs=False):
    """A four-sided patch, laid over the ground as it really falls."""
    if not GROUND:
        mesh(name, [(x, y, z) for x, y in poly], [tuple(range(len(poly)))],
             mat, uvs=uvs)
        return
    a, b, c, d = (np.array(p, float) for p in poly)
    nu = max(1, math.ceil(max(np.linalg.norm(b - a),
                              np.linalg.norm(c - d)) / 0.5))
    nv = max(1, math.ceil(max(np.linalg.norm(d - a),
                              np.linalg.norm(c - b)) / 0.5))
    u, v = np.meshgrid(np.linspace(0, 1, nu + 1), np.linspace(0, 1, nv + 1))
    u, v = u.ravel()[:, None], v.ravel()[:, None]
    p = (a * (1 - u) + b * u) * (1 - v) + (d * (1 - u) + c * u) * v
    w = nu + 1
    mesh(name, on_ground(np.column_stack([p, np.full(len(p), z)])),
         [(j * w + i, j * w + i + 1, (j + 1) * w + i + 1, (j + 1) * w + i)
          for j in range(nv) for i in range(nu)], mat, uvs=uvs, smooth=True)


def tree_mesh(seed):
    r = np.random.default_rng(seed)
    blobs = []
    for _ in range(26):                  # widest a third of the way up
        z = r.uniform(2.3, 8.6)
        reach = 2.3 * math.sin(math.pi * min(1.0, (z - 0.6) / 9.4)) ** 0.7
        t, q = r.uniform(0, 2 * math.pi), reach * math.sqrt(r.random())
        blobs.append((q * math.cos(t), q * math.sin(t), z,
                      r.uniform(0.8, 1.75)))
    C, D = [], []
    for x, y, z, rad in blobs:
        n = int(2300 * rad)
        d = r.normal(0, 1, (n, 3))
        d /= np.linalg.norm(d, axis=1, keepdims=True)
        C.append(d * (rad * r.uniform(0.55, 1.03, n))[:, None] + (x, y, z))
        D.append(d)
    crown = leaves(np.concatenate(C), np.concatenate(D), 0.095, TREE,
                   f"crown{seed}", link=False)
    v, f = [], []
    for i, (z, rad) in enumerate(((0, .24), (1.6, .18), (3.6, .14), (6.4, .05))):
        for j in range(8):
            t = math.pi * j / 4
            v.append((rad * math.cos(t) + 0.05 * i, rad * math.sin(t), z))
    for i in range(3):
        f += [(i * 8 + j, i * 8 + (j + 1) % 8, i * 8 + 8 + (j + 1) % 8,
               i * 8 + 8 + j) for j in range(8)]
    trunk = big(f"trunk{seed}", v, f, BARK, link=False)
    return crown, trunk


ground = 400.0
if GROUND:
    far = [15.0, 60.0, 180.0, ground]
    gx = GROUND["x0"] + np.arange(GZ.shape[1]) * GROUND["step"]
    gy = GROUND["y0"] + np.arange(GZ.shape[0]) * GROUND["step"]
    gx, gy = (np.concatenate([g[0] - np.array(far[::-1]), g,
                              g[-1] + np.array(far)]) for g in (gx, gy))
    X, Y = np.meshgrid(gx, gy)
    w_ = len(gx)
    k_ = (np.arange(len(gy) - 1)[:, None] * w_
          + np.arange(w_ - 1)[None]).ravel()[:, None]
    big("earth", on_ground(np.column_stack(
        [X.ravel(), Y.ravel(), np.full(X.size, -0.035)])),
        k_ + [0, 1, w_ + 1, w_], SOIL, smooth=True)
else:
    flat_poly("earth", [(-ground, -ground), (ground, -ground),
                        (ground, ground), (-ground, ground)], -0.02, SOIL)
cam_xy = spec["camera"]["pos"]
for road in G["roads"]:
    flat_poly("road", road["carriageway"], -0.004, TARMAC)
    for pv in road["pavements"]:
        flat_poly("pavement", pv, 0.02, SLAB)
    for a, b in road["kerbs"]:
        a, b = np.array(a), np.array(b)
        L = np.linalg.norm(b - a)
        u = (b - a) / L
        nn = np.array([u[1], -u[0]]) * 0.0625
        V, F = [], []
        for i in range(int(L / 0.915)):
            s0, s1 = i * 0.915 + 0.004, (i + 1) * 0.915 - 0.004
            k = len(V)
            for z in (-0.05, 0.10 if road["raised"] else 0.05):
                V += [(*(a + u * s + nn * sg), z) for s, sg in
                      ((s0, -1), (s1, -1), (s1, 1), (s0, 1))]
            F += [(k + 4, k + 5, k + 6, k + 7), (k, k + 1, k + 5, k + 4),
                  (k + 2, k + 3, k + 7, k + 6), (k + 1, k + 2, k + 6, k + 5),
                  (k + 3, k, k + 4, k + 7)]
        if V:
            mesh("kerb", on_ground(V), F, KERB)
PAVER = brickwork("Paver", (0.165, 0.108, 0.080) if G["blocks"]
                  else (0.15, 0.082, 0.062))
for poly in G["drive"]:
    flat_poly("drive", poly, 0.03, PAVER, uvs=True)
for poly in G["paving"]:
    # flags laid with an open joint over soil
    xs, ys = [p[0] for p in poly], [p[1] for p in poly]
    V, F, step = [], [], 0.45
    for ix in range(math.floor(min(xs) / step), math.ceil(max(xs) / step)):
        for iy in range(math.floor(min(ys) / step), math.ceil(max(ys) / step)):
            cx, cy = (ix + 0.5) * step, (iy + 0.5) * step
            if not in_poly(np.array([[cx, cy]]), [tuple(p) for p in poly])[0]:
                continue
            k, g, z = len(V), step / 2 - 0.005, 0.035 + rng.normal(0, 0.0015)
            tl = rng.normal(0, 0.0015, 4)
            V += [(cx - g, cy - g, z + tl[0]), (cx + g, cy - g, z + tl[1]),
                  (cx + g, cy + g, z + tl[2]), (cx - g, cy + g, z + tl[3])]
            V += [(x, y, 0.0) for x, y, _ in V[k:k + 4]]
            F += [(k, k + 1, k + 2, k + 3), (k + 4, k + 5, k + 1, k),
                  (k + 5, k + 6, k + 2, k + 1), (k + 6, k + 7, k + 3, k + 2),
                  (k + 7, k + 4, k, k + 3)]
    if V:
        mesh("flags", on_ground(V), F, SLAB)
for gate in G["gates"]:                  # two flat white leaves and a pier
    (ax, ay), (bx, by) = gate["from"], gate["to"]
    wide = bx - ax
    pier = 0.34
    p0 = ax if gate["pier"] == "left" else bx - pier
    g0 = ax + (pier if gate["pier"] == "left" else 0.0)
    z0 = float(gz(np.array([(ax + bx) / 2]), np.array([ay]))[0])
    half = (wide - pier) / 2

    def block(name, x0, x1, y0, y1, lo, hi, mat, uvs=False):
        v = [(x, y, z0 + z) for z in (lo, hi) for x, y in
             ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]
        mesh(name, v, [(4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5),
                       (2, 3, 7, 6), (3, 0, 4, 7)], mat, uvs=uvs)
    for i in (0, 1):
        a = g0 + i * half + 0.012
        b = a + half - 0.024
        block("gate", a + 0.05, b - 0.05, ay - 0.015, ay + 0.015, 0.12, 1.90,
              MAT["frame"])
        for q in ((a, a + 0.05, 0.08, 1.95), (b - 0.05, b, 0.08, 1.95),
                  (a, b, 0.08, 0.13), (a, b, 1.90, 1.95)):
            block("gate", q[0], q[1], ay - 0.028, ay + 0.028, q[2], q[3],
                  MAT["frame"])
    block("latch", g0 + half - 0.03, g0 + half + 0.03, ay - 0.05, ay - 0.025,
          1.02, 1.14, MAT["gutter"])
    block("pier", p0, p0 + pier, ay - pier / 2, ay + pier / 2, -0.3, 1.88,
          MAT["dressing"], True)
    block("pier", p0 - 0.03, p0 + pier + 0.03, ay - pier / 2 - 0.03,
          ay + pier / 2 + 0.03, 1.88, 1.95, MAT["sill"])
for poly in G["lawns"]:
    lawn(poly, cam_xy)
for h in G["hedges"]:
    hedge(h["from"], h["to"], h["height"], h["thick"])
for s in G["shrubs"]:
    shrub(*s)
for a, b in G["fences"]:
    a, b = np.array(a, float), np.array(b, float)
    L = np.linalg.norm(b - a)
    u = (b - a) / L
    nn = np.array([u[1], -u[0]])
    V, F, R = [], [], []
    for i in range(int(L / 0.10)):
        s0, s1 = i * 0.10 + 0.003, i * 0.10 + 0.112
        off = 0.012 if i % 2 else 0.0
        zt = 1.75 + rng.normal(0, 0.004)
        k = len(V)
        for o in (off, off + 0.012):
            V += [(*(a + u * s + nn * o), z) for s, z in
                  ((s0, 0.06), (s1, 0.06), (s1, zt), (s0, zt))]
        F += [(k, k + 1, k + 2, k + 3), (k + 5, k + 4, k + 7, k + 6),
              (k + 3, k + 2, k + 6, k + 7)]
        R += [rng.random()] * 8
    # each board upright, following the ground: its own foot, not a slope
    V = np.array(V)
    V[:, 2] += np.repeat(gz(V[::8, 0], V[::8, 1]), 8)
    big("fence", V, F, FENCE, R)
kinds = [tree_mesh(s) for s in (3, 11, 29)]
for x, y, scale in G["trees"]:
    for me in kinds[rng.integers(3)]:
        ob = bpy.data.objects.new("tree", me)
        ob.location = (x, y, float(gz(x, y)))
        ob.scale = (scale * rng.uniform(0.9, 1.15), scale, scale)
        ob.rotation_euler = (0, 0, rng.uniform(0, 6.28))
        sc.collection.objects.link(ob)

# -------------------------------------------------------- sun and sky
alt = math.radians(max(spec["sun_alt"], 4.0))
az = math.radians(spec["sun_az"])
sun_data = bpy.data.lights.new("Sun", type="SUN")
sun_data.energy = spec["sun_energy"]
sun_data.color = (1.0, 0.945, 0.86)
sun_data.angle = math.radians(0.6)
sun = bpy.data.objects.new("Sun", sun_data)
sc.collection.objects.link(sun)
# The azimuth is where the sun IS. Rz(pi - az) makes the light arrive
# from there; -az would light every wall that should be in shade.
sun.rotation_euler = (math.radians(90.0) - alt, 0.0, math.pi - az)

w = bpy.data.worlds.new("W")
w.use_nodes = True
nt = w.node_tree
bg = nt.nodes["Background"]
sky = nt.nodes.new("ShaderNodeTexSky")
sky.sky_type = "NISHITA"
sky.sun_elevation, sky.sun_rotation = alt, az
sky.sun_disc = False
sky.air_density, sky.dust_density, sky.ozone_density = 1.0, 0.6, 1.6
co = nt.nodes.new("ShaderNodeTexCoord").outputs["Generated"]
sep = nt.nodes.new("ShaderNodeSeparateXYZ")
nt.links.new(sep.inputs[0], co)
# clouds lie on a flat sheet overhead, so they crowd towards the horizon
h = maths(nt, "ADD", maths(nt, "MAXIMUM", sep.outputs[2], 0.0), 0.16)
cv = nt.nodes.new("ShaderNodeCombineXYZ")
nt.links.new(cv.inputs[0], maths(nt, "DIVIDE", sep.outputs[0], h))
nt.links.new(cv.inputs[1], maths(nt, "DIVIDE", sep.outputs[1], h))
cv.inputs[2].default_value = spec["cloud_seed"]
big_n = noise(nt, cv.outputs[0], 0.85, 9.0, 0.56)
c0 = 0.62 - 0.22 * spec["cloud"]
cover = nt.nodes.new("ShaderNodeMapRange")
cover.interpolation_type = "SMOOTHSTEP"
nt.links.new(cover.inputs[0], big_n)
cover.inputs[1].default_value, cover.inputs[2].default_value = c0, c0 + 0.20
thick = ramp(nt, noise(nt, cv.outputs[0], 2.1, 8.0, 0.6), [
    (0.30, (4.6, 4.8, 5.2)), (0.62, (8.4, 8.4, 8.4))])
col = mix(nt, cover.outputs[0], sky.outputs[0], thick)
nt.links.new(bg.inputs["Color"], col)
bg.inputs["Strength"].default_value = spec["sky"]
sc.world = w

# ------------------------------------------------------------- camera
C = spec["camera"]
cd = bpy.data.cameras.new("Cam")
cam = bpy.data.objects.new("Cam", cd)
sc.collection.objects.link(cam)
sc.camera = cam
cam.location = C["pos"]
cd.sensor_fit = "VERTICAL"
cd.sensor_height = 24.0
cd.lens = 12.0 / math.tan(math.radians(C["vfov_deg"]) / 2.0)
cd.clip_end = 2000.0
dx, dy, dz = (C["look"][i] - C["pos"][i] for i in range(3))
flat_d = math.hypot(dx, dy)
yaw = math.atan2(-dx, dy)
if C.get("level"):
    # Held level and shifted, as an architectural photographer does, so
    # the walls stand up straight instead of leaning in.
    cam.rotation_euler = (math.pi / 2, 0.0, yaw)
    cd.shift_y = dz / flat_d / (2 * math.tan(math.radians(C["vfov_deg"]) / 2))
else:
    cam.rotation_euler = (math.pi / 2 + math.atan2(dz, flat_d), 0.0, yaw)

bpy.ops.render.render(write_still=True)
print("TWIN_RENDER_OK", spec["out"])
