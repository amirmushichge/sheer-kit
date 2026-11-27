"""Sheer: a letter (or your SVG logo) inside a sheer chrome-knit pouch, as a 12 s seamless 9:16 loop.

One file. Blender does everything (cloth simulation, Cycles render, post, video), so the only requirement is
Blender 4.2+ (tested on 5.2). ffmpeg is used for the video when it is installed; otherwise Blender encodes it.

    python sheer.py --check                                   # what this machine has, how long it will take
    python sheer.py --char a --bag "#561020" --bg "#EAF2F8"   # draft: ~30 min, half resolution, 30 fps
    python sheer.py --char a --bag "#561020" --bg "#EAF2F8" --mode final    # 1080x1920, 60 fps, ~1-3 h
    python sheer.py --svg logo.svg --bag gold --mode draft

Or run it with Blender directly:  blender -b --factory-startup -P sheer.py -- <same options>

Options
    --char X        one character (letter, digit, symbol); default a
    --svg FILE      a filled SVG shape instead of a character (compact shapes, aspect within 1:2 .. 2:1)
    --font NAME     a Google Fonts family or a .ttf/.otf path; default Manrope   --weight 600
    --bag COLOR     the pouch colour: the hue of its chrome and shadows (hex or a CSS name); default wine #561020
    --bg COLOR      the background colour (hex or a CSS name); default icy #EAF0F6
    --glyph COLOR   the solid shape inside; default near-black
    --mode draft|final      default draft
    --name NAME     output file name (default from the inputs)
    --work DIR      heavy files (cloth cache, frames): ~1 GB draft, ~3 GB final; default ./sheer-work
    --out DIR       finished videos; default ./sheer-out
    --cpu           render on the CPU even if a GPU is found

Output: OUT/NAME_draft.mp4 or OUT/NAME.mp4, a poster PNG and a JSON report with every setting and timing.
A run can be resumed: run the same command again and finished steps (bake, frames) are reused.

License: GPL-3.0-or-later (it drives Blender's Python API).
"""
import sys, os, math, time, json, re, shutil, subprocess, colorsys, glob

VERSION = '1.0.0'
SELF = os.path.abspath(__file__)

try:
    import bpy, bmesh
    from mathutils import Vector
    IN_BLENDER = True
except ImportError:
    IN_BLENDER = False

if IN_BLENDER:
    argv = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else []
else:
    argv = sys.argv[1:]


def arg(name, default=None):
    return argv[argv.index(name) + 1] if name in argv else default


def flag(name):
    return name in argv


MODES = {
    # cloth grid (m), render scale %, samples, frame step, motion blur, frames per render process
    'draft': dict(res=0.04, scale=50, samples=24, step=2, blur=False, chunk=360),
    'final': dict(res=0.025, scale=100, samples=64, step=1, blur=True, chunk=90),
}

# ================================================================ colours
CSS = {'black': '#000000', 'white': '#FFFFFF', 'red': '#C8102E', 'wine': '#561020', 'pink': '#E8789A',
       'orange': '#E8641E', 'gold': '#C9A24A', 'yellow': '#F2C230', 'green': '#1E7A46', 'mint': '#8FD9B6',
       'teal': '#127C7C', 'blue': '#1F4FBF', 'navy': '#14204A', 'sky': '#8EC9F0', 'purple': '#5B2A86',
       'lavender': '#C9BEEA', 'grey': '#808080', 'gray': '#808080', 'silver': '#C0C4CC', 'beige': '#E6DACB',
       'cream': '#F4EEDF', 'brown': '#6B3E26'}


def hexcol(c):
    c = (c or '').strip()
    if c.lower() in CSS:
        c = CSS[c.lower()]
    if not re.fullmatch(r'#?[0-9a-fA-F]{6}', c):
        raise SystemExit(f'colour "{c}": use a hex like #561020 or one of: {", ".join(sorted(CSS))}')
    return '#' + c.lstrip('#').upper()


def _rgb(h):
    h = h.lstrip('#')
    return [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]


def _hex(rgb):
    return '#' + ''.join(f'{round(min(1, max(0, x)) * 255):02X}' for x in rgb)


def hls(h, l, s):
    return _hex(colorsys.hls_to_rgb(h % 1.0, min(1, max(0, l)), min(1, max(0, s))))


# The v5 look, exactly: a white translucent knit under liquid chrome that mirrors a dark wine studio.
V5 = dict(knit='#F7F2F5', refr='#F6EEF0', tint='#E6E2EA', env0='#080204', env1='#22050D', horizon='#561020',
          env3='#1E0B13', sky='#2E2A36', winec='#3A0812', bg_lo='#E6E3EE', bg_hi='#EEFAFE')
BAG0, BG0 = '#561020', '#EAF0F6'


def palette(bag, bg):
    """Everything the look needs from two colours. The bag colour is the hue the chrome mirrors (its shadows and
    the coloured studio panel); the knit stays a pale translucent version of it, or smoky for dark bags. The
    defaults give the v5 look unchanged."""
    p = dict(V5)
    if bag != BAG0:
        h, l, s = colorsys.rgb_to_hls(*_rgb(bag))
        s = 0.0 if s < 0.12 or l > 0.93 or l < 0.04 else s
        k = min(s, 0.75)
        p.update(env0=hls(h, 0.02, k * 0.6), env1=hls(h, 0.08, k * 0.85), horizon=hls(h, 0.20, k),
                 env3=hls(h, 0.08, k * 0.45), sky=hls(h, 0.19, 0.12 * k + 0.02), winec=hls(h, 0.125, k))
        if l < 0.3:     # a dark bag: smoky knit, chrome stays bright
            p.update(knit=hls(h, 0.30, s * 0.35), refr=hls(h, 0.6, s * 0.2), tint=hls(h, 0.82, s * 0.2))
        else:
            p.update(knit=hls(h, 0.955, min(0.5, s * 0.35)), refr=hls(h, 0.94, s * 0.25), tint=hls(h, 0.88, s * 0.3))
    if bg != BG0:
        h, l, s = colorsys.rgb_to_hls(*_rgb(bg))
        p.update(bg_lo=hls(h, l - 0.03, s), bg_hi=hls(h, l + 0.02, s))
    return p


# ================================================================ launcher (plain Python, no Blender yet)
def find_blender():
    for env in ('SHEER_BLENDER', 'BLENDER'):
        if os.environ.get(env) and os.path.exists(os.environ[env]):
            return os.environ[env]
    cands = []
    w = shutil.which('blender')
    if w:
        cands.append(w)
    pats = ['C:/Program Files/Blender Foundation/Blender */blender.exe',
            os.path.expanduser('~/AppData/Local/Programs/Blender Foundation/Blender */blender.exe'),
            'C:/Program Files (x86)/Steam/steamapps/common/Blender/blender.exe',
            '/Applications/Blender*.app/Contents/MacOS/Blender',
            os.path.expanduser('~/Applications/Blender*.app/Contents/MacOS/Blender'),
            '/usr/bin/blender', '/usr/local/bin/blender', '/snap/bin/blender', '/opt/blender*/blender',
            os.path.expanduser('~/blender*/blender')]
    for p in pats:
        cands += sorted(glob.glob(p), key=lambda s: [int(x) for x in re.findall(r'\d+', s)] or [0], reverse=True)
    return cands[0] if cands else None


def launch():
    bl = find_blender()
    if not bl:
        raise SystemExit('Blender not found. Install Blender 4.2 or newer from https://www.blender.org/download/ '
                         '(free), or set SHEER_BLENDER to its executable, then run this again.')
    cmd = [bl, '-b', '--factory-startup', '-P', SELF, '--'] + argv
    print('blender:', bl, flush=True)
    raise SystemExit(subprocess.call(cmd))


# ================================================================ choreography (seconds, one 12 s loop)
# Nothing ever stops dead: the turn never halts, every move starts softly and ends on a long tail.
# Shrinks: the glyph slides out from under the fabric (slow in, long tail). Grows: an impulse, a damped spring that
# overshoots a little and settles for over a second, with a hop that rises fast and sinks back slowly.
FPS = 60
LOOP_S = 12.0
# simulated before loop frame 0: one whole loop plus a margin, so the cloth at frame 0 carries the same motion
# history as at the loop's end
PRE_S = float(arg('--pre', LOOP_S + 2.4))
TAIL = 12
CAP = 1.36                      # height of the big glyph
DEPTH_K = float(arg('--depth', 0.42))   # glyph depth as a share of its width
SMALL = 0.30                    # glyph scale when it lets the pouch go
SHRINK_S = float(arg('--shrink', 0.8))
# Two turns per loop. The glyph is big only while its face turns toward us: it grows while edge-on (so the face
# arrives already tight), holds as it faces the camera, and shrinks while still facing us. Its back is only ever
# seen small, so an asymmetric glyph never reads mirrored.
SHRINKS = [float(x) for x in arg('--shrinks', '1.6,7.6').split(',')]
GROWS = [(float(a), float(b)) for a, b in (x.split(':') for x in arg('--grows', '3.7:0.22,9.7:0.30').split(','))]
SPRING_Z, SPRING_W = float(arg('--zeta', 0.6)), 2 * math.pi / float(arg('--period', 1.2))
# where the glyph shrinks to: 0 = its centre, 1 = its top (it shrinks up into the seal, so the pouch keeps hanging)
PIVOT = float(arg('--pivot', 0.6))
TILT = float(arg('--tilt', 2.0))
HOP_T = 0.55
TURN = 720.0
_HALF = [(0.0, 0), (1.3, 35), (2.0, 105), (2.7, 150), (3.5, 210), (4.1, 265), (4.7, 325), (6.0, 360)]
YAW_KEYS = _HALF + [(t + 6.0, v + 360) for t, v in _HALF[1:]]
RELEASE = [(t, t + 0.85 * SHRINK_S) for t in SHRINKS]


def bezier(x1, y1, x2, y2, x):
    """CSS-style cubic-bezier easing."""
    lo, hi = 0.0, 1.0
    for _ in range(40):
        u = (lo + hi) / 2
        bx = 3 * (1 - u) ** 2 * u * x1 + 3 * (1 - u) * u * u * x2 + u ** 3
        lo, hi = (u, hi) if bx < x else (lo, u)
    u = (lo + hi) / 2
    return 3 * (1 - u) ** 2 * u * y1 + 3 * (1 - u) * u * u * y2 + u ** 3


def _spring_step(tau):
    if tau <= 0:
        return 0.0
    z, w = SPRING_Z, SPRING_W
    wd = w * math.sqrt(1 - z * z)
    return 1 - math.exp(-z * w * tau) * (math.cos(wd * tau) + z / math.sqrt(1 - z * z) * math.sin(wd * tau))


def spring(tau, ramp=0.4, n=24):
    """Response of the spring to a soft push (a smoothstep over `ramp` seconds), not to a hard kick."""
    if tau <= 0:
        return 0.0
    acc = 0.0
    for i in range(n):
        u0, u1 = i / n, (i + 1) / n
        wgt = (u1 * u1 * (3 - 2 * u1)) - (u0 * u0 * (3 - 2 * u0))
        acc += wgt * _spring_step(tau - ramp * (u0 + u1) / 2)
    return acc


EVENTS = sorted([(t + LOOP_S * k, 's', 0) for k in range(-2, 2) for t in SHRINKS] +
                [(t + LOOP_S * k, 'g', h) for k in range(-2, 2) for t, h in GROWS])


def glyph_scale(t):
    last = max(e for e in EVENTS if e[0] <= t)
    tau = t - last[0]
    if last[1] == 's':
        return 1 + (SMALL - 1) * bezier(0.55, 0.0, 0.12, 1.0, min(1.0, tau / SHRINK_S))
    return SMALL + (1 - SMALL) * spring(tau)


def glyph_lift(t):
    z = PIVOT * (1 - glyph_scale(t)) * CAP / 2
    for t0, kind, h in EVENTS:
        if kind == 'g' and t >= t0:
            x = (t - t0) / HOP_T
            z += h * x * x * math.exp(2 * (1 - x))
    return z


def _monotone(keys):
    """Fritsch-Carlson tangents, periodic: the turn never stops and never runs backwards."""
    ks = [(t - LOOP_S, v - TURN) for t, v in keys[-3:-1]] + keys + [(t + LOOP_S, v + TURN) for t, v in keys[1:3]]
    d = [(ks[i + 1][1] - ks[i][1]) / (ks[i + 1][0] - ks[i][0]) for i in range(len(ks) - 1)]
    m = [d[0]] + [0 if d[i - 1] * d[i] <= 0 else 2 / (1 / d[i - 1] + 1 / d[i]) for i in range(1, len(d))] + [d[-1]]
    return ks, m


_YK, _YM = _monotone(YAW_KEYS)


def _yaw_raw(t):
    turns, tl = divmod(t, LOOP_S)
    for i in range(len(_YK) - 1):
        (t0, v0), (t1, v1) = _YK[i], _YK[i + 1]
        if t0 <= tl <= t1:
            h = t1 - t0
            s = (tl - t0) / h
            h00, h10, h01, h11 = 2 * s ** 3 - 3 * s ** 2 + 1, s ** 3 - 2 * s ** 2 + s, -2 * s ** 3 + 3 * s ** 2, s ** 3 - s ** 2
            return TURN * turns + h00 * v0 + h10 * h * _YM[i] + h01 * v1 + h11 * h * _YM[i + 1]
    return TURN * turns


def _smooth_yaw(sigma=0.45, step=1 / 120):
    """The turn's speed, blurred around the loop: no corner anywhere, it only breathes faster and slower."""
    n = int(round(LOOP_S / step))
    res = [_yaw_raw(i * step) - TURN * i * step / LOOP_S for i in range(n)]
    r = int(3 * sigma / step)
    wts = [math.exp(-0.5 * (k * step / sigma) ** 2) for k in range(-r, r + 1)]
    sw = sum(wts)
    return [sum(wv * res[(i + k) % n] for wv, k in zip(wts, range(-r, r + 1))) / sw for i in range(n)], step


_YS, _YSTEP = _smooth_yaw()


def glyph_yaw(t):
    turns, tl = divmod(t, LOOP_S)
    x = tl / _YSTEP
    i = int(x)
    f = x - i
    n = len(_YS)
    r = _YS[i % n] * (1 - f) + _YS[(i + 1) % n] * f
    return TURN * turns + TURN * tl / LOOP_S + r - _YS[0]


def glyph_tilt(t):
    a = 2 * math.pi * t / LOOP_S
    return (TILT * (2.5 * math.sin(a + 2.0) + 1.0 * math.sin(2 * a + 0.4)),
            TILT * (4.0 * math.sin(a + 0.5) + 1.8 * math.sin(2 * a + 1.3)))


# ================================================================ fonts
def font_path(family, weight, cache):
    """A .ttf/.otf path, or a Google Fonts family downloaded once into the cache (open-licensed fonts)."""
    import urllib.request, urllib.parse
    if family.lower().endswith(('.ttf', '.otf')):
        p = os.path.abspath(family)
        if not os.path.exists(p):
            raise SystemExit(f'font file not found: {p}')
        return p
    os.makedirs(cache, exist_ok=True)
    dst = os.path.join(cache, f"{re.sub(r'[^A-Za-z0-9]+', '', family)}-{weight}.ttf")
    if os.path.exists(dst):
        return dst
    url = None
    for w in (weight, None):
        q = urllib.parse.quote_plus(family) + (f':wght@{w}' if w else '')
        try:
            css = urllib.request.urlopen(urllib.request.Request(
                f'https://fonts.googleapis.com/css2?family={q}', headers={'User-Agent': 'sheer'}), timeout=20).read().decode()
        except Exception:
            continue
        m = re.search(r"url\((https://[^)]+\.ttf)\)", css)
        if m:
            url = m.group(1)
            if w is None:
                print(f'note: "{family}" has no weight {weight}; using its regular weight', flush=True)
            break
    if not url:
        raise SystemExit(f'"{family}" is not a Google Fonts family (check fonts.google.com), or pass a .ttf/.otf path')
    urllib.request.urlretrieve(url, dst)
    return dst


# ================================================================ build (inside Blender)
def _fcurves(ad):
    act = ad.action
    if hasattr(act, 'fcurves'):
        try:
            return list(act.fcurves)
        except Exception:
            pass
    out = []
    for layer in getattr(act, 'layers', []):
        for strip in layer.strips:
            for cb in strip.channelbags:
                out += list(cb.fcurves)
    return out


def hull_mesh(me):
    bm = bmesh.new()
    bm.from_mesh(me)
    res = bmesh.ops.convex_hull(bm, input=bm.verts)
    bmesh.ops.delete(bm, geom=res['geom_interior'] + res['geom_unused'], context='VERTS')
    out = bpy.data.meshes.new('hull')
    bm.to_mesh(out)
    bm.free()
    return out


def shape_curve(res_u):
    """The outline as a Blender curve object: a font character or an imported SVG (all its paths joined)."""
    svg = arg('--svg')
    if svg:
        before = set(bpy.data.objects)
        try:
            import addon_utils
            addon_utils.enable('io_curve_svg', default_set=False)
        except Exception:
            pass
        bpy.ops.import_curve.svg(filepath=os.path.abspath(svg))
        new = [o for o in bpy.data.objects if o not in before and o.type == 'CURVE']
        if not new:
            raise SystemExit(f'no filled paths found in {svg}: convert strokes and text to paths/outlines first')
        ob = new[0]
        if len(new) > 1:
            with bpy.context.temp_override(active_object=ob, selected_editable_objects=new, selected_objects=new):
                bpy.ops.object.join()
        for o in [o for o in bpy.data.objects if o not in before and o != ob]:
            bpy.data.objects.remove(o)
        cu = ob.data
        cu.dimensions = '2D'
        cu.fill_mode = 'BOTH'
        cu.resolution_u = max(res_u, 12)
        for sp in cu.splines:
            sp.use_cyclic_u = True
        return ob, cu
    font = bpy.data.fonts.load(font_path(arg('--font', 'Manrope'), int(arg('--weight', 600)), arg('--fonts')))
    cu = bpy.data.curves.new('g', 'FONT')
    cu.body, cu.font, cu.size = arg('--char', 'a'), font, 1.0
    cu.resolution_u = res_u
    ob = bpy.data.objects.new('gtmp', cu)
    bpy.context.collection.objects.link(ob)
    return ob, cu


def glyph_mesh(res_u=8):
    """The glyph exactly as drawn: the silhouette is the true outline (true weight, open counters), the edge gets
    only a hairline chamfer cut inward (bevel = -offset), and depth is extruded so x, y and z scale alike."""
    ob, cu = shape_curve(res_u)

    def mesh():
        dg = bpy.context.evaluated_depsgraph_get()
        return bpy.data.meshes.new_from_object(ob.evaluated_get(dg))
    flat = mesh()
    xs, ys = [v.co.x for v in flat.vertices], [v.co.y for v in flat.vertices]
    bpy.data.meshes.remove(flat)
    if not xs:
        raise SystemExit('the shape came out empty (an SVG needs closed, filled paths)')
    fw, fh = max(xs) - min(xs), max(ys) - min(ys)
    d0 = DEPTH_K * max(fw, 0.55 * fh)               # depth in outline units (thin glyphs keep some body)
    # chamfer: 0.004 font units on a font (cap height ~0.72); the same share of the height on an SVG
    b = float(arg('--chamfer', 0.004)) * (fh / 0.72 if arg('--svg') else 1.0)
    cu.bevel_depth, cu.offset, cu.bevel_resolution = b, -b, 0
    cu.extrude = max(d0 / 2 - b, 0.001)
    me = mesh()
    bpy.data.objects.remove(ob)
    if not arg('--svg'):
        bpy.data.curves.remove(cu)
    xs = [v.co.x for v in me.vertices]
    ys = [v.co.y for v in me.vertices]
    zs = [v.co.z for v in me.vertices]
    k = CAP / (max(ys) - min(ys))
    k = min(k, 1.6 * CAP / (max(xs) - min(xs)))     # very wide shapes: cap the width instead of the height
    w, h = (max(xs) - min(xs)) * k, (max(ys) - min(ys)) * k
    d = DEPTH_K * max(w, 0.55 * h)
    kz = d / (max(zs) - min(zs))
    cx, cy, cz = (max(xs) + min(xs)) / 2, (max(ys) + min(ys)) / 2, (max(zs) + min(zs)) / 2
    for v in me.vertices:
        x, y, z = (v.co.x - cx) * k, (v.co.y - cy) * k, (v.co.z - cz) * kz
        v.co = (x, -z, y)
    if hasattr(me, 'shade_flat'):
        me.shade_flat()
    return me, w, h, d


SEAL_TOP, SEAL_BOT = 0.10, 0.06     # heat-sealed bands, as a share of the height: one flat layer, stiff


def pouch_mesh(W, H, res, bulge):
    """Two sheets joined at the sides and fused into wide flat seals at the top and bottom, lying flat with a slight
    pillow bulge between the seals. Returns the seal vertex indices too."""
    nx, nz = max(12, round(W / res)), max(12, round(H / res))
    jt, jb = nz - max(2, round(SEAL_TOP * nz)), max(2, round(SEAL_BOT * nz))
    bm = bmesh.new()
    front, back = {}, {}
    for j in range(nz + 1):
        for i in range(nx + 1):
            x, z = -W / 2 + W * i / nx, -H / 2 + H * j / nz
            fused = i in (0, nx) or j <= jb or j >= jt
            v = (j - jb) / (jt - jb)
            b = 0 if fused else bulge * math.sin(math.pi * i / nx) ** 0.6 * math.sin(math.pi * v) ** 0.6
            front[i, j] = bm.verts.new((x, -b, z))
            back[i, j] = front[i, j] if fused else bm.verts.new((x, b, z))
    uv = bm.loops.layers.uv.new('UVMap')
    for j in range(nz):
        for i in range(nx):
            q = [(i, j), (i + 1, j), (i + 1, j + 1), (i, j + 1)]
            sheets = ((front, q),) if (j < jb or j >= jt) else ((front, q), (back, q[::-1]))
            for sheet, order in sheets:
                f = bm.faces.new([sheet[k] for k in order])
                for loop, (a, c) in zip(f.loops, order):
                    loop[uv].uv = (a / nx, c / nz)
    bm.verts.index_update()
    seal = [front[i, j].index for j in range(nz + 1) for i in range(nx + 1) if j <= jb or j >= jt]
    bm.normal_update()
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    me = bpy.data.meshes.new('pouch')
    bm.to_mesh(me)
    bm.free()
    for p in me.polygons:
        p.use_smooth = True
    return me, nx, nz, seal


def build(res):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    sc = bpy.context.scene
    sc.render.fps = FPS
    n, pre = int(LOOP_S * FPS), int(PRE_S * FPS)
    sc.frame_start, sc.frame_end = 1, int(arg('--end', 1900))
    gme, w, h, d = glyph_mesh()
    glyph = bpy.data.objects.new('glyph', gme)
    sc.collection.objects.link(glyph)
    # Contact: Blender drags cloth along with a collider that retreats from it, and a collider switched back on
    # remembers where it was. So every stretch of contact gets its own invisible proxy of the glyph, switched on once
    # and off for good when the glyph starts to shrink: the fabric just loses its support.
    t_lo, t_hi = -PRE_S, (sc.frame_end - pre - 1) / FPS
    gaps = sorted((t0 + LOOP_S * k - 0.01, t1 + LOOP_S * k + 0.04) for k in range(-2, 2) for t0, t1 in RELEASE)
    phases, cur = [], t_lo
    for g0, g1 in gaps:
        if g1 <= cur or g0 >= t_hi:
            continue
        if g0 > cur:
            phases.append((cur, g0))
        cur = max(cur, g1)
    if cur < t_hi:
        phases.append((cur, t_hi + 1))
    # colliders = the glyph's convex hull: the fabric tents across notches and counters instead of being sucked in
    cme = hull_mesh(glyph_mesh(3)[0])
    # while the glyph shrinks: a fresh static collider every frame (no history, so no velocity): it keeps the glyph
    # from passing through the fabric but never drags it inward
    nstat = 0
    for g0, g1 in gaps:
        for f in range(pre + 1 + round(g0 * FPS), pre + 1 + round(g1 * FPS) + 1):
            if not (1 < f <= sc.frame_end):
                continue
            pr = bpy.data.objects.new(f'still_{f}', cme)
            sc.collection.objects.link(pr)
            pr.parent = glyph
            pr.hide_render = True
            pr.display_type = 'WIRE'
            m = pr.modifiers.new('col', 'COLLISION')
            pr.collision.thickness_outer = 0.05
            pr.collision.cloth_friction = 0.0
            m.show_viewport = False
            m.keyframe_insert('show_viewport', frame=1)
            m.show_viewport = True
            m.keyframe_insert('show_viewport', frame=f)
            pr.location = (0, 0, 0)
            pr.keyframe_insert('location', frame=1)
            pr.location = (0, 0, 9000.0 + f)
            pr.keyframe_insert('location', frame=f + 1)
            for fc in _fcurves(pr.animation_data):
                for kp in fc.keyframe_points:
                    kp.interpolation = 'CONSTANT'
            nstat += 1
    for i, (p0, p1) in enumerate(phases):
        pr = bpy.data.objects.new(f'contact_{i}', cme)
        sc.collection.objects.link(pr)
        pr.parent = glyph
        pr.hide_render = True
        pr.display_type = 'WIRE'
        pr.modifiers.new('col', 'COLLISION')
        pr.collision.thickness_outer = 0.05
        pr.collision.cloth_friction = float(arg('--fric', 0.6))
        pr.collision.damping = 0.0
        f0, f1 = pre + 1 + round(p0 * FPS), pre + 1 + round(p1 * FPS)
        # a proxy waits as a speck at the glyph's centre, grows to the glyph in 4 frames when its contact starts,
        # and is flown far away (instantly) when the glyph starts to shrink
        if f0 > 1:
            for f, k in ((1, 0.002), (max(1, f0 - 4), 0.002), (f0, 1.0)):
                pr.scale = (k, k, k)
                pr.keyframe_insert('scale', frame=f)
        pr.location = (0, 0, 0)
        pr.keyframe_insert('location', frame=1)
        pr.location = (0, 0, 5000.0 + 300 * i)
        pr.keyframe_insert('location', frame=f1)
        for fc in _fcurves(pr.animation_data):
            for kp in fc.keyframe_points:
                kp.interpolation = 'CONSTANT' if fc.data_path == 'location' else 'LINEAR'
    # the pouch: ~15% larger than the glyph each way, plus what wrapping its depth takes
    room = float(arg('--room', 1.15))
    W = max(room * w + 0.9 * d, 0.75 * CAP)
    H = (room * h + 0.9 * d) / (1 - SEAL_TOP - SEAL_BOT)
    pme, nx, nz, seal = pouch_mesh(W, H, res, 0.22)
    pouch = bpy.data.objects.new('pouch', pme)
    sc.collection.objects.link(pouch)
    vg = pouch.vertex_groups.new(name='seal')
    vg.add(seal, 1.0, 'REPLACE')
    top0 = glyph_lift(t_lo) + glyph_scale(t_lo) * h / 2
    pouch.location = (0, 0, top0 + 0.08 + SEAL_TOP * H - H / 2)
    # a soft hanger: the middle of the top seal is held by weak springs at a point that follows the glyph's top and
    # rotation, so the pouch keeps turning with a small glyph instead of hanging edge-on
    PIN = float(arg('--pin', 1.0))
    hanger = None
    if PIN > 0:
        hanger = bpy.data.objects.new('hanger', None)
        sc.collection.objects.link(hanger)
        pouch.parent = hanger
        hv = pouch.vertex_groups.new(name='hang')
        zt = H / 2 - SEAL_TOP * H
        for vtx in pme.vertices:
            if vtx.co.z >= zt - 1e-4:
                u = abs(vtx.co.x) / (0.3 * W)
                if u < 1:
                    hv.add([vtx.index], 0.6 * (1 - u * u), 'REPLACE')
    cl = pouch.modifiers.new('cloth', 'CLOTH')
    s = cl.settings
    s.quality = 12
    s.mass = 0.25
    s.air_damping = float(arg('--airdamp', 1.4))
    s.compression_stiffness = float(arg('--comp', 6))
    s.shear_stiffness = 8
    s.bending_stiffness = float(arg('--bend', 1.5))
    s.vertex_group_bending = 'seal'                  # the fused seals are stiff flat bands
    if PIN > 0:
        s.vertex_group_mass = 'hang'
        s.pin_stiffness = PIN
    s.vertex_group_structural_stiffness = 'seal'     # ...that also keep their width (no pinching into a cone)
    s.tension_stiffness_max = s.compression_stiffness_max = 220
    s.bending_stiffness_max = 40
    s.tension_damping = s.compression_damping = s.shear_damping = 8
    s.bending_damping = 0.4
    s.effector_weights.gravity = float(arg('--grav', 0.8))
    # the solver's clock runs at 25 fps: 25/FPS is real time; below that the fabric moves in gentle slow motion
    s.time_scale = 25 / FPS * float(arg('--slow', 0.45))
    # sealed air: keeps the small phase wide and crumpled (0.45+ turns it into a smooth snack bag)
    air = float(arg('--air', 0.2))
    s.use_pressure = air > 0
    s.use_pressure_volume = True
    s.target_volume = air * W * H * d
    s.pressure_factor = 1.0
    s.tension_stiffness = 40
    c = cl.collision_settings
    c.collision_quality = 6
    c.distance_min = 0.02
    c.use_self_collision = True
    c.self_distance_min = 0.01
    c.self_friction = 5
    cl.point_cache.frame_start = 1
    cl.point_cache.frame_end = sc.frame_end
    sub = pouch.modifiers.new('subd', 'SUBSURF')
    sub.levels, sub.render_levels = 1, 1
    for f in range(1, sc.frame_end + 1):
        t = (f - pre - 1) / FPS
        k = glyph_scale(t)
        pitch, roll = glyph_tilt(t)
        glyph.scale = (k, k, k)
        glyph.location = (0, 0, glyph_lift(t))
        glyph.rotation_euler = (math.radians(pitch), math.radians(roll), math.radians(glyph_yaw(t)))
        for prop in ('scale', 'location', 'rotation_euler'):
            glyph.keyframe_insert(prop, frame=f)
        if hanger:
            hanger.location = (0, 0, glyph_lift(t) + k * h / 2 - top0)
            hanger.rotation_euler = glyph.rotation_euler
            hanger.keyframe_insert('location', frame=f)
            hanger.keyframe_insert('rotation_euler', frame=f)
    for ob in [o for o in (glyph, hanger) if o]:
        for fc in _fcurves(ob.animation_data):
            for kp in fc.keyframe_points:
                kp.interpolation = 'LINEAR'
    w_ = bpy.data.worlds.new('w')
    sc.world = w_
    cam = bpy.data.objects.new('cam', bpy.data.cameras.new('cam'))
    sc.collection.objects.link(cam)
    sc.camera = cam
    sc.render.resolution_x, sc.render.resolution_y = 1080, 1920
    sc['loop_frames'], sc['pre'], sc['tail'] = n, pre, TAIL
    print(f'shape w {w:.2f} h {h:.2f} d {d:.2f}  pouch {W:.2f} x {H:.2f}  grid {nx}x{nz}  verts {len(pme.vertices)}'
          f'  colliders {nstat}+{len(phases)}', flush=True)
    return sc, pouch


def role_bake():
    t0 = time.time()
    sc, pouch = build(float(arg('--res')))
    d = os.path.abspath(arg('--dir'))
    os.makedirs(d, exist_ok=True)
    for f in os.listdir(d):
        if f.startswith('blendcache'):
            shutil.rmtree(os.path.join(d, f), ignore_errors=True)
    path = os.path.join(d, 'pouch_tmp.blend')
    bpy.ops.wm.save_as_mainfile(filepath=path)
    pc = pouch.modifiers['cloth'].point_cache
    pc.use_disk_cache = True
    t1 = time.time()
    for f in range(sc.frame_start, sc.frame_end + 1):
        sc.frame_set(f)
        if f % 50 == 0 or f == sc.frame_end:
            el = time.time() - t1
            print(f'SIM {f}/{sc.frame_end}  {el:.0f}s  left ~{el / f * (sc.frame_end - f) / 60:.1f} min', flush=True)
    with bpy.context.temp_override(scene=sc, active_object=pouch, object=pouch, point_cache=pc):
        try:
            bpy.ops.ptcache.bake_from_cache()
        except Exception as e:
            print('note: bake_from_cache:', e)
    bpy.ops.wm.save_mainfile()
    print(f'BAKED {time.time() - t1:.0f}s (total {time.time() - t0:.0f}s) -> {path}', flush=True)


# ================================================================ the look (Cycles): translucent chrome knit
def srgb(h):
    c = _rgb(h)
    return tuple(x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in c) + (1.0,)


class Nodes:
    def __init__(self, tree):
        self.t = tree
        tree.nodes.clear()

    def n(self, kind, **kw):
        node = self.t.nodes.new(kind)
        for k, v in kw.items():
            if k.startswith('_'):
                setattr(node, k[1:], v)
            else:
                self.set(node.inputs[k], v)
        return node

    def set(self, sock, v):
        if isinstance(v, bpy.types.NodeSocket):
            self.t.links.new(v, sock)
        else:
            sock.default_value = v

    def math(self, op, a, b=0.0):
        m = self.n('ShaderNodeMath', _operation=op)
        self.set(m.inputs[0], a)
        self.set(m.inputs[1], b)
        return m.outputs[0]

    def band(self, x, a, b, soft=0.004):
        lo = self.n('ShaderNodeMapRange', _interpolation_type='SMOOTHSTEP', Value=x, **{'From Min': a - soft, 'From Max': a + soft})
        hi = self.n('ShaderNodeMapRange', _interpolation_type='SMOOTHSTEP', Value=x, **{'From Min': b - soft, 'From Max': b + soft})
        return self.math('SUBTRACT', lo.outputs[0], hi.outputs[0])

    def mix(self, fac, a, b):
        m = self.n('ShaderNodeMixShader')
        self.set(m.inputs[0], fac)
        self.set(m.inputs[1], a)
        self.set(m.inputs[2], b)
        return m.outputs[0]


def fabric_look(W, H, P):
    """A translucent knit under liquid chrome. The knit glows with whatever is behind it, a clear share of the mesh
    shows things behind it sharply, and on top a metal mirrors the dark studio. The chrome is switched on by a steep
    smoothstep on facing (a blend gives grey mush); a thin film only on the seals."""
    m = bpy.data.materials.new('chrome_knit')
    t = Nodes(m.node_tree)
    uvn = t.n('ShaderNodeUVMap', _uv_map='UVMap')
    sep = t.n('ShaderNodeSeparateXYZ', Vector=uvn.outputs[0])
    u, v = sep.outputs['X'], sep.outputs['Y']
    DOTS = 90.0
    gx = t.math('SUBTRACT', t.math('FRACT', t.math('MULTIPLY', u, DOTS)), 0.5)
    gy = t.math('SUBTRACT', t.math('FRACT', t.math('MULTIPLY', v, DOTS * H / W)), 0.5)
    dd = t.math('MAXIMUM', t.math('ABSOLUTE', gx), t.math('ABSOLUTE', gy))
    dot = t.n('ShaderNodeMapRange', _interpolation_type='SMOOTHSTEP', Value=dd, **{'From Min': 0.3, 'From Max': 0.2}).outputs[0]
    seal = t.math('MAXIMUM', t.band(v, 0.9, 1.01), t.band(v, -0.01, 0.06))
    stripe = t.math('MAXIMUM', t.band(v, 0.905, 0.925), t.band(v, 0.035, 0.052))
    ridges = t.math('MULTIPLY', t.math('SINE', t.math('MULTIPLY', v, 2 * math.pi * 90 * H / W)), seal)
    bump = t.n('ShaderNodeBump', Strength=0.25, Distance=0.002, Height=t.math('ADD', t.math('MULTIPLY', dot, 0.5), ridges))
    nrm = bump.outputs[0]
    face = t.n('ShaderNodeLayerWeight', Blend=0.5, Normal=nrm).outputs['Facing']
    trans = t.n('ShaderNodeBsdfTranslucent', Color=srgb(P['knit']), Normal=nrm)
    refr = t.n('ShaderNodeBsdfRefraction', Color=srgb(P['refr']), Roughness=0.1, IOR=1.05, Normal=nrm)
    see = t.mix(0.6, trans.outputs[0], refr.outputs[0])
    film = t.math('MULTIPLY', seal, 360.0)
    chrome = t.n('ShaderNodeBsdfPrincipled', **{'Base Color': srgb(P['tint']), 'Metallic': 1.0, 'Roughness': 0.09,
                                                'Normal': nrm, 'Thin Film Thickness': film, 'Thin Film IOR': 1.45})
    base = 0.04
    slope = t.n('ShaderNodeMapRange', _interpolation_type='SMOOTHSTEP', Value=face, **{'From Min': 0.15, 'From Max': 0.5}).outputs[0]
    refl = t.math('MAXIMUM', t.math('ADD', base, t.math('MULTIPLY', slope, 1 - base)), seal)
    body = t.mix(refl, see, chrome.outputs[0])
    dark = t.n('ShaderNodeBsdfPrincipled', **{'Base Color': (0.01, 0.008, 0.01, 1), 'Roughness': 0.35, 'Normal': nrm})
    dotted = t.mix(t.math('MULTIPLY', dot, 0.55), body, dark.outputs[0])
    ink = t.n('ShaderNodeBsdfPrincipled', **{'Base Color': (0.008, 0.008, 0.01, 1), 'Roughness': 0.25})
    out = t.mix(stripe, dotted, ink.outputs[0])
    o = t.n('ShaderNodeOutputMaterial')
    t.set(o.inputs['Surface'], out)
    return m


def glyph_look():
    m = bpy.data.materials.new('glyph_solid')
    t = Nodes(m.node_tree)
    col = srgb(hexcol(arg('--glyph'))) if arg('--glyph') else (0.003, 0.003, 0.004, 1)
    p = t.n('ShaderNodeBsdfPrincipled', **{'Base Color': col, 'Roughness': 0.55, 'Specular IOR Level': 0.05})
    o = t.n('ShaderNodeOutputMaterial')
    t.set(o.inputs['Surface'], p.outputs[0])
    return m


def world_look(sc, P):
    t = Nodes(sc.world.node_tree)
    lp = t.n('ShaderNodeLightPath')
    # the backdrop (camera and transmission rays): a soft vertical gradient, a lift behind the subject and a faint
    # falloff to the corners
    win = t.n('ShaderNodeSeparateXYZ', Vector=t.n('ShaderNodeTexCoord').outputs['Window'])
    ramp = t.n('ShaderNodeValToRGB', Fac=win.outputs['Y'])
    el = ramp.color_ramp.elements
    el[0].position, el[0].color = 0.0, srgb(P['bg_lo'])
    el[1].position, el[1].color = 1.0, srgb(P['bg_hi'])
    dx = t.math('SUBTRACT', win.outputs['X'], 0.5)
    dy = t.math('MULTIPLY', t.math('SUBTRACT', win.outputs['Y'], 0.6), 1.25)
    r = t.math('SQRT', t.math('ADD', t.math('MULTIPLY', dx, dx), t.math('MULTIPLY', dy, dy)))
    pool = t.n('ShaderNodeMapRange', _interpolation_type='SMOOTHSTEP', Value=r, **{'From Min': 0.75, 'From Max': 0.0}).outputs[0]
    vig = 0.07
    lift = t.math('ADD', 1.0 - vig, t.math('MULTIPLY', pool, vig + 0.03))
    comb = t.n('ShaderNodeCombineColor')
    for k in ('Red', 'Green', 'Blue'):
        t.set(comb.inputs[k], lift)
    bgc = t.n('ShaderNodeMix', _data_type='RGBA', _blend_type='MULTIPLY')
    bgc.inputs['Factor'].default_value = 1.0
    t.set(bgc.inputs[6], ramp.outputs['Color'])
    t.set(bgc.inputs[7], comb.outputs[0])
    bg_cam = t.n('ShaderNodeBackground', Color=bgc.outputs[2], Strength=1.0)
    # what the chrome mirrors: a dark studio in the bag's hue (near-black below, a deep band at the horizon, dark
    # above) and a steel-blue wall on the right. The white streaks come from the strip lights.
    inc = t.n('ShaderNodeSeparateXYZ', Vector=t.n('ShaderNodeNewGeometry').outputs['Incoming'])
    up = t.math('MULTIPLY', inc.outputs['Z'], -1.0)
    side = t.math('MULTIPLY', inc.outputs['X'], -1.0)
    env = t.n('ShaderNodeValToRGB', Fac=t.math('ADD', t.math('MULTIPLY', up, 0.5), 0.5))
    e = env.color_ramp.elements
    e[0].position, e[0].color = 0.0, srgb(P['env0'])
    e.new(0.32).color = srgb(P['env1'])
    e.new(0.5).color = srgb(P['horizon'])
    e.new(0.7).color = srgb(P['env3'])
    e[1].position, e[1].color = 1.0, srgb(P['sky'])
    steel = t.n('ShaderNodeMapRange', _interpolation_type='SMOOTHSTEP', Value=side, **{'From Min': 0.35, 'From Max': 0.95}).outputs[0]
    envc = t.n('ShaderNodeMix', _data_type='RGBA')
    t.set(envc.inputs['Factor'], t.math('MULTIPLY', steel, 0.35))
    t.set(envc.inputs[6], env.outputs['Color'])
    envc.inputs[7].default_value = srgb('#4D6E9E')
    bg_env = t.n('ShaderNodeBackground', Color=envc.outputs[2], Strength=1.0)
    seen = t.math('MAXIMUM', lp.outputs['Is Camera Ray'], lp.outputs['Is Transmission Ray'])
    # translucent rays count as diffuse in Cycles: let them see the backdrop too, so the knit glows with it
    seen = t.math('MAXIMUM', seen, lp.outputs['Is Diffuse Ray'])
    out = t.mix(seen, bg_env.outputs[0], bg_cam.outputs[0])
    o = t.n('ShaderNodeOutputWorld')
    t.set(o.inputs['Surface'], out)


def camera_look(sc, W, H, d):
    """45 mm, focus on the glyph's face with a shallow falloff, a slow periodic orbit, bob and push so the parallax
    shows the volume (all of it closes on the loop)."""
    cam = sc.camera
    cd = cam.data
    lens, fill = 45.0, 0.72
    cd.lens, cd.sensor_fit, cd.sensor_height = lens, 'VERTICAL', 36
    vis_w = max(W / fill, H / 0.6 * 9 / 16)          # tall narrow shapes are framed by their height
    vis_h = vis_w * 16 / 9
    dist = (vis_h / 2) / (18 / lens)
    aim_z = 0.3 * H - 0.04 * vis_h - 0.25 * H
    orb, bob, push = 5.0, 0.06, 0.04
    pre = int(sc['pre'])
    cam.animation_data_clear()
    for f in range(1, sc.frame_end + 1):
        a = 2 * math.pi * (f - pre - 1) / FPS / LOOP_S
        yaw = math.radians(orb * math.sin(a + 0.9))
        el = math.radians(4.0 + 1.5 * math.sin(2 * a + 0.3))
        r = dist * (1 - push * (0.5 + 0.5 * math.sin(a - 1.2)))
        tgt = Vector((0, 0, aim_z + bob * math.sin(a + 2.1)))
        cam.location = tgt + Vector((r * math.cos(el) * math.sin(yaw), -r * math.cos(el) * math.cos(yaw), r * math.sin(el)))
        cam.rotation_euler = (tgt - cam.location).to_track_quat('-Z', 'Y').to_euler()
        cam.keyframe_insert('location', frame=f)
        cam.keyframe_insert('rotation_euler', frame=f)
    for fc in _fcurves(cam.animation_data):
        for kp in fc.keyframe_points:
            kp.interpolation = 'LINEAR'
    foc = bpy.data.objects.new('focus', None)
    sc.collection.objects.link(foc)
    foc.parent = bpy.data.objects['glyph']
    foc.location = (0, -0.5 * d, 0)              # the glyph's face (local -y faces the camera)
    cd.dof.use_dof = True
    cd.dof.focus_object = foc
    cd.dof.aperture_fstop = 0.5
    cd.dof.aperture_blades = 7


def flip_visible_glyph(sc, glyph):
    """Keep an asymmetric glyph readable from behind: the rendered glyph is a copy that mirrors itself (x scale
    1 -> -1) exactly at the edge-on moments, when the change cannot be seen. The simulation is untouched."""
    vis = bpy.data.objects.new('glyph_vis', glyph.data)
    sc.collection.objects.link(vis)
    vis.parent = glyph
    glyph.hide_render = True
    pre = int(sc['pre'])
    fs = list(range(1, sc.frame_end + 1))
    tgt = [-1.0 if 90 < glyph_yaw((f - pre - 1) / FPS) % 360 < 270 else 1.0 for f in fs]
    for j, f in enumerate(fs):
        win = tgt[max(0, j - 4): j + 5]
        x = sum(win) / len(win)
        vis.scale = (x if abs(x) > 1e-3 else 1e-3, 1, 1)
        vis.keyframe_insert('scale', frame=f)
    for fc in _fcurves(vis.animation_data):
        for kp in fc.keyframe_points:
            kp.interpolation = 'LINEAR'


def pick_device(sc):
    cy = sc.cycles
    if flag('--cpu'):
        cy.device = 'CPU'
        return 'CPU'
    try:
        prefs = bpy.context.preferences.addons['cycles'].preferences
    except Exception:
        cy.device = 'CPU'
        return 'CPU'
    for k in ('OPTIX', 'CUDA', 'METAL', 'HIP', 'ONEAPI'):
        try:
            prefs.compute_device_type = k
            prefs.get_devices()
        except Exception:
            continue
        gpus = [d for d in prefs.devices if d.type == k]
        if gpus:
            for d in prefs.devices:
                d.use = d.type == k
            cy.device = 'GPU'
            return f'{k}: ' + ', '.join(sorted({d.name for d in gpus}))
    cy.device = 'CPU'
    return 'CPU'


def look():
    sc = bpy.context.scene
    P = palette(hexcol(arg('--bag', BAG0)), hexcol(arg('--bg', BG0)))
    pouch, glyph = bpy.data.objects['pouch'], bpy.data.objects['glyph']
    me = pouch.data
    W = max(v.co.x for v in me.vertices) - min(v.co.x for v in me.vertices)
    H = max(v.co.z for v in me.vertices) - min(v.co.z for v in me.vertices)
    me.materials.clear()
    me.materials.append(fabric_look(W, H, P))
    for p in me.polygons:
        p.material_index = 0
    glyph.data.materials.clear()
    glyph.data.materials.append(glyph_look())
    gd = max(v.co.y for v in glyph.data.vertices) - min(v.co.y for v in glyph.data.vertices)
    flip_visible_glyph(sc, glyph)
    # keep the simulated creases crisp: only a light smoothing under the subdivision
    pouch.modifiers.remove(pouch.modifiers['subd'])
    sm = pouch.modifiers.new('smooth', 'SMOOTH')
    sm.factor, sm.iterations = 0.3, 2
    sub = pouch.modifiers.new('subd', 'SUBSURF')
    sub.levels, sub.render_levels = 1, 2
    for ob in [o for o in bpy.data.objects if o.type == 'LIGHT']:
        bpy.data.objects.remove(ob)
    world_look(sc, P)
    camera_look(sc, W, H, gd)
    s = 0.3
    # strips the chrome mirrors as long white streaks, a soft top, a deep side panel in the bag's hue, a steel-blue
    # side, and rims behind that make the knit glow at its edges. Nothing big behind the camera.
    rig = (('top', (-1.5, -3.5, 6.5), (2.5, 1.2), '#FFFFFF', 260),
           ('strip_l', (-3.4, -7.0, 1.2), (0.4, 7), '#FFFFFF', 650),
           ('strip_c', (1.6, -8.2, 0.4), (0.25, 7), '#FFF3F5', 380),
           ('strip_r', (5.2, -4.2, 1.0), (0.3, 6), '#FFFFFF', 420),
           ('panel', (-6.2, 1.5, -0.5), (6, 9), P['winec'], 1400),
           ('steel', (6.2, 1.2, 1.6), (2.5, 6), '#5F86C8', 700),
           ('rim_r', (2.6, 5.6, 3.2), (0.5, 6), '#FFFFFF', 1000),
           ('rim_l', (-3.0, 5.2, 1.8), (0.5, 6), '#FFF0F3', 800))
    for name, loc, size, col, e in rig:
        ld = bpy.data.lights.new(name, 'AREA')
        ld.shape = 'RECTANGLE'
        ld.size, ld.size_y = size
        ld.color = srgb(col)[:3]
        ld.energy = e * s
        ob = bpy.data.objects.new(name, ld)
        sc.collection.objects.link(ob)
        ob.location = loc
        ob.rotation_euler = (Vector((0, 0, 0)) - Vector(loc)).to_track_quat('-Z', 'Y').to_euler()
        ob.visible_camera = False
    r = sc.render
    r.engine = 'CYCLES'
    cy = sc.cycles
    dev = pick_device(sc)
    cy.samples = int(arg('--samples', 64))
    cy.use_denoising = True
    cy.denoiser = 'OPENIMAGEDENOISE'
    # OIDN on the GPU can run out of video memory on heavy translucent frames and then silently saves them noisy;
    # on the CPU it is the same network with no such limit
    cy.denoising_use_gpu = False
    cy.max_bounces = cy.transmission_bounces = cy.transparent_max_bounces = 16
    cy.glossy_bounces = 4
    cy.diffuse_bounces = 4
    cy.caustics_reflective = cy.caustics_refractive = False
    cy.blur_glossy = 0.2
    sc.view_settings.view_transform = 'Standard'
    sc.view_settings.look = 'None'
    r.image_settings.file_format = 'PNG'
    r.film_transparent = False
    return dev


def cloth_coords(f):
    """World positions of the simulated cloth at frame f (before smoothing and subdivision)."""
    import numpy as np
    sc = bpy.context.scene
    pouch = bpy.data.objects['pouch']
    keep = [(m, m.show_viewport) for m in pouch.modifiers if m.type != 'CLOTH']
    for m, _ in keep:
        m.show_viewport = False
    sc.frame_set(f)
    ev = pouch.evaluated_get(bpy.context.evaluated_depsgraph_get())
    mw = ev.matrix_world
    co = np.array([(mw @ v.co)[:] for v in ev.data.vertices])
    for m, v in keep:
        m.show_viewport = v
    return co


def setup_morph():
    """A plain copy of the pouch (same topology, materials, smoothing, subdivision) driven by shape keys."""
    pouch = bpy.data.objects['pouch']
    ob = bpy.data.objects.new('pouch_morph', pouch.data.copy())
    bpy.context.scene.collection.objects.link(ob)
    for m in pouch.modifiers:
        if m.type == 'SMOOTH':
            sm = ob.modifiers.new('smooth', 'SMOOTH')
            sm.factor, sm.iterations = m.factor, m.iterations
        elif m.type == 'SUBSURF':
            sd = ob.modifiers.new('subd', 'SUBSURF')
            sd.levels, sd.render_levels = m.levels, m.render_levels
    ob.hide_render = True
    return ob


def morph_keys(ob, f0, n, nm, pre):
    """Close the loop: over the last nm frames the cloth blends toward its own state one loop earlier, as keyframed
    shape keys (one per frame, cross-fading linearly), so Cycles motion blur works through the morph."""
    pouch = bpy.data.objects['pouch']
    fr = lambda i: f0 + i + pre + 1
    first = n - nm
    ob.shape_key_add(name='Basis', from_mix=False)
    keys = {}
    for i in range(first - 1, n + 2):
        k = i - first
        w = min(1.0, max(0.0, (k + 1) / nm))
        w = w * w * (3 - 2 * w)
        co = (1 - w) * cloth_coords(fr(i)) + w * cloth_coords(fr(i) - n)
        kb = ob.shape_key_add(name=f'm{i}', from_mix=False)
        kb.data.foreach_set('co', co.ravel())
        keys[i] = kb
    for i, kb in keys.items():
        for f, v in ((fr(i) - 1, 0.0), (fr(i), 1.0), (fr(i) + 1, 0.0)):
            kb.value = v
            kb.keyframe_insert('value', frame=f)
    for fc in _fcurves(ob.data.shape_keys.animation_data):
        for kp in fc.keyframe_points:
            kp.interpolation = 'LINEAR'
    for o, hid_before in ((ob, True), (pouch, False)):
        o.hide_render = hid_before
        o.keyframe_insert('hide_render', frame=1)
        o.hide_render = not hid_before
        o.keyframe_insert('hide_render', frame=fr(first))
        for fc in _fcurves(o.animation_data):
            for kp in fc.keyframe_points:
                kp.interpolation = 'CONSTANT'
    ob.matrix_world.identity()


def role_render():
    """Render frames of the loop: --only i,j,k (loop frame indices) or --times for stills."""
    dev = look()
    sc = bpy.context.scene
    pre, n = int(sc['pre']), int(sc['loop_frames'])
    out = os.path.abspath(arg('--out'))
    os.makedirs(out, exist_ok=True)
    sc.render.resolution_percentage = int(arg('--scale', 100))
    print('DEVICE', dev, flush=True)
    f0 = round(float(arg('--start', 0.0)) * FPS)
    if arg('--times'):
        for ts in arg('--times').split(','):
            sc.frame_set(round(float(ts) * FPS) + f0 + pre + 1)
            sc.render.filepath = os.path.join(out, f'still_{float(ts):05.2f}.png')
            bpy.ops.render.render(write_still=True)
            print(f'STILL t={ts}', flush=True)
        return
    sc.render.use_motion_blur = flag('--blur')
    sc.render.motion_blur_shutter = 0.5
    morph_keys(setup_morph(), f0, n, 60, pre)
    t0 = time.time()
    idx = [int(x) for x in arg('--only').split(',')]
    for j, i in enumerate(idx):
        dst = os.path.join(out, f'f_{i:04d}.png')
        if os.path.exists(dst):
            continue
        sc.frame_set(f0 + i + pre + 1)
        sc.render.filepath = dst
        bpy.ops.render.render(write_still=True)
        el = time.time() - t0
        print(f'FRAME {i}  {el / (j + 1):.1f}s/frame', flush=True)


def role_seam():
    """For each candidate first frame c, the mean distance (m) between the pouch's vertices at c and one loop
    later, in the glyph's frame. The loop starts at the best one (no cut is truly periodic: the cloth is chaotic)."""
    import numpy as np
    sc = bpy.context.scene
    n, pre = int(sc['loop_frames']), int(sc['pre'])
    pouch, glyph = bpy.data.objects['pouch'], bpy.data.objects['glyph']

    def state(f):
        sc.frame_set(f)
        ev = pouch.evaluated_get(bpy.context.evaluated_depsgraph_get())
        inv = glyph.matrix_world.inverted()
        mw = ev.matrix_world
        return np.array([(inv @ (mw @ v.co))[:] for v in ev.data.vertices])
    rows = []
    for c in np.arange(-0.6, 1.21, 0.1):
        f = round(c * FPS) + pre + 1
        if f < 1 or f + n > sc.frame_end:
            continue
        rows.append((round(float(c), 2), float(np.linalg.norm(state(f) - state(f + n), axis=1).mean())))
    best = min(rows, key=lambda r: r[1])
    print('SEAMS ' + json.dumps(rows), flush=True)
    print(f'BEST {best[0]:.2f} {best[1]:.4f}', flush=True)


# ================================================================ post: grade, fringe, video
def _load_png(path):
    import numpy as np
    img = bpy.data.images.load(path, check_existing=False)
    w, h = img.size
    a = np.empty(w * h * 4, np.float32)
    img.pixels.foreach_get(a)
    bpy.data.images.remove(img)
    return a.reshape(h, w, 4)[::-1, :, :3]


def _scale_about_centre(ch, s):
    import numpy as np
    h, w = ch.shape
    ys = (np.arange(h) - (h - 1) / 2) / s + (h - 1) / 2
    xs = (np.arange(w) - (w - 1) / 2) / s + (w - 1) / 2
    ys, xs = np.clip(ys, 0, h - 1), np.clip(xs, 0, w - 1)
    y0, x0 = np.floor(ys).astype(int), np.floor(xs).astype(int)
    y1, x1 = np.minimum(y0 + 1, h - 1), np.minimum(x0 + 1, w - 1)
    fy, fx = (ys - y0)[:, None], (xs - x0)[None, :]
    top = ch[y0][:, x0] * (1 - fx) + ch[y0][:, x1] * fx
    bot = ch[y1][:, x0] * (1 - fx) + ch[y1][:, x1] * fx
    return top * (1 - fy) + bot * fy


def _blur(f, sigma):
    import numpy as np
    r = max(1, int(3 * sigma + 0.5))
    k = np.exp(-0.5 * (np.arange(-r, r + 1) / sigma) ** 2)
    k /= k.sum()
    p = np.pad(f, ((r, r), (r, r), (0, 0)), mode='edge')
    tmp = sum(k[i] * p[i:i + f.shape[0], :, :] for i in range(2 * r + 1))
    return sum(k[i] * tmp[:, i:i + f.shape[1], :] for i in range(2 * r + 1))


def grade(f, con=0.2, k=0.006, scale=1.0):
    """A gentle S-curve (deeper blacks in the chrome), a light chromatic fringe (red scaled up, blue down about the
    centre) and a slight blur."""
    import numpy as np
    f = np.clip(f + con * f * (1 - f) * (2 * f - 1), 0, 1)
    k *= scale
    f = np.stack([_scale_about_centre(f[..., 0], 1 + k), f[..., 1], _scale_about_centre(f[..., 2], 1 - k)], -1)
    return np.clip(_blur(f, 0.6 * scale), 0, 1)


def encode(frames, dst, fps, size):
    """frames: an iterator of uint8 HxWx3 arrays. ffmpeg if installed, else Blender's own encoder."""
    import numpy as np
    ff = shutil.which('ffmpeg')
    if ff:
        p = subprocess.Popen([ff, '-v', 'error', '-y', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-s', f'{size[0]}x{size[1]}',
                              '-r', str(fps), '-i', '-', '-vf', 'scale=1080:1920:flags=lanczos', '-c:v', 'libx264',
                              '-preset', 'slow', '-crf', '15', '-pix_fmt', 'yuv420p', '-color_primaries', 'bt709',
                              '-color_trc', 'bt709', '-colorspace', 'bt709', '-movflags', '+faststart', dst],
                             stdin=subprocess.PIPE)
        for im in frames:
            p.stdin.write(np.ascontiguousarray(im).tobytes())
        p.stdin.close()
        if p.wait():
            raise SystemExit('ffmpeg failed')
        return 'ffmpeg'
    tmp = dst + '_png'
    os.makedirs(tmp, exist_ok=True)
    names = []
    for i, im in enumerate(frames):
        h, w = im.shape[:2]
        img = bpy.data.images.new('p', w, h)
        rgba = np.concatenate([im[::-1].astype(np.float32) / 255, np.ones((h, w, 1), np.float32)], -1)
        img.pixels.foreach_set(rgba.ravel())
        img.filepath_raw = os.path.join(tmp, f'p_{i:04d}.png')
        img.file_format = 'PNG'
        img.save()
        bpy.data.images.remove(img)
        names.append(f'p_{i:04d}.png')
    sc = bpy.data.scenes.new('encode')
    sc.render.fps = fps
    sc.render.resolution_x, sc.render.resolution_y = 1080, 1920
    sc.render.resolution_percentage = 100
    se = sc.sequence_editor_create()
    coll = se.strips if hasattr(se, 'strips') else se.sequences
    st = coll.new_image('frames', os.path.join(tmp, names[0]), 1, 1)
    for nm in names[1:]:
        st.elements.append(nm)
    sc.frame_start, sc.frame_end = 1, len(names)
    sc.render.image_settings.file_format = 'FFMPEG'
    sc.render.ffmpeg.format = 'MPEG4'
    sc.render.ffmpeg.codec = 'H264'
    sc.render.ffmpeg.constant_rate_factor = 'PERC_LOSSLESS'
    sc.render.filepath = dst
    with bpy.context.temp_override(scene=sc):
        bpy.ops.render.render(animation=True, scene=sc.name)
    shutil.rmtree(tmp, ignore_errors=True)
    return 'blender'


def post(frames_dir, dst, step, scale):
    import numpy as np
    files = sorted(glob.glob(os.path.join(frames_dir, 'f_*.png')))
    fps = FPS // step
    first = _load_png(files[0])
    size = (first.shape[1], first.shape[0])

    def gen():
        for p in files:
            yield (grade(_load_png(p), scale=scale) * 255 + 0.5).astype(np.uint8)
    return encode(gen(), dst, fps, size), fps, len(files)


# ================================================================ the run (orchestrates fresh Blender processes)
def child(cmd, log, show=('SIM', 'BAKED', 'BEST', 'FRAME', 'STILL', 'DEVICE', 'shape', 'Traceback', 'Error', 'error', 'OIDN')):
    """Run a fresh Blender process, keep its full log, echo the progress lines. Returns the log text."""
    t0 = time.time()
    with open(log, 'a', encoding='utf-8') as lf:
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding='utf-8',
                             errors='replace')
        out = []
        last = 0
        for line in p.stdout:
            lf.write(line)
            out.append(line)
            if any(line.startswith(s) or (s in ('Error', 'error', 'OIDN') and s in line) for s in show):
                if line.startswith(('SIM', 'FRAME')) and time.time() - last < 20:
                    continue
                last = time.time()
                print('   ', line.rstrip(), flush=True)
        if p.wait():
            raise SystemExit(f'Blender step failed (exit {p.returncode}); see {log}')
    return ''.join(out), time.time() - t0


def free_gb(path):
    while not os.path.exists(path):
        path = os.path.dirname(path)
    return shutil.disk_usage(path).free / 1e9


def check():
    rep = {'sheer': VERSION, 'blender': bpy.app.version_string, 'binary': bpy.app.binary_path,
           'ffmpeg': shutil.which('ffmpeg') or 'not found (Blender will encode the video itself)',
           'cpu_threads': os.cpu_count()}
    ok = bpy.app.version >= (4, 2, 0)
    sc = bpy.context.scene
    sc.render.engine = 'CYCLES'
    rep['render_device'] = pick_device(sc)
    work = os.path.abspath(arg('--work', 'sheer-work'))
    rep['work_dir'] = work
    rep['work_free_gb'] = round(free_gb(work), 1)
    gpu = rep['render_device'] != 'CPU'
    rep['estimate'] = {'draft': '25-40 min' if gpu else '1.5-3 h',
                       'final': '1.5-3 h on a recent NVIDIA/Apple GPU' if gpu else '8-20 h on CPU (not recommended)',
                       'disk': 'draft ~1 GB, final ~3 GB in the work dir'}
    try:
        import numpy  # noqa
        rep['numpy'] = 'ok'
    except ImportError:
        rep['numpy'] = 'missing'
        ok = False
    rep['ready'] = ok and rep['work_free_gb'] > 4
    if bpy.app.version < (4, 2, 0):
        rep['problem'] = 'Blender is older than 4.2: install a current version from blender.org'
    elif rep['work_free_gb'] <= 4:
        rep['problem'] = 'less than 4 GB free in the work dir: pass --work on a disk with more space'
    print('CHECK ' + json.dumps(rep, indent=2), flush=True)


def slug(s):
    return re.sub(r'[^A-Za-z0-9]+', '-', s).strip('-').lower() or 'x'


def run():
    mode = arg('--mode', 'draft')
    if mode not in MODES:
        raise SystemExit('--mode is draft or final')
    M = MODES[mode]
    if not arg('--svg') and len(arg('--char', 'a')) != 1:
        raise SystemExit('--char takes exactly one character (or use --svg)')
    if arg('--svg') and not os.path.exists(arg('--svg')):
        raise SystemExit(f'SVG not found: {arg("--svg")}')
    bag, bg = hexcol(arg('--bag', BAG0)), hexcol(arg('--bg', BG0))
    ch = arg('--char', 'a')
    if arg('--svg'):
        shape = 'svg-' + slug(os.path.splitext(os.path.basename(arg('--svg')))[0])
    else:
        shape = ('U' + ch) if ch.isupper() else ch if (ch.isalnum() and ch.isascii()) else f'u{ord(ch):04x}'
    name = arg('--name') or f'sheer_{shape}_{bag[1:].lower()}_{bg[1:].lower()}'
    work = os.path.abspath(os.path.join(arg('--work', 'sheer-work'), name))
    outd = os.path.abspath(arg('--out', 'sheer-out'))
    os.makedirs(work, exist_ok=True)
    os.makedirs(outd, exist_ok=True)
    if free_gb(work) < (1.5 if mode == 'draft' else 4):
        raise SystemExit(f'not enough free space in {work}: pass --work on a disk with more room')
    bl = bpy.app.binary_path
    user = [a for a in argv]
    fonts = os.path.join(os.path.abspath(arg('--work', 'sheer-work')), '_fonts')
    if not arg('--svg'):
        print('font:', font_path(arg('--font', 'Manrope'), int(arg('--weight', 600)), fonts), flush=True)
    rep = {'sheer': VERSION, 'mode': mode, 'name': name, 'shape': arg('--svg') or arg('--char', 'a'),
           'font': None if arg('--svg') else f"{arg('--font', 'Manrope')} {arg('--weight', 600)}",
           'bag': bag, 'background': bg, 'palette': palette(bag, bg), 'blender': bpy.app.version_string,
           'work': work, 'steps': {}}
    log = os.path.join(work, 'run.log')
    T0 = time.time()

    # 1. cloth simulation (reused when it already exists for these settings)
    bdir = os.path.join(work, f'bake_{M["res"]}')
    blend = os.path.join(bdir, 'pouch.blend')
    if not os.path.exists(blend):
        print(f'1/4 simulating the cloth (grid {M["res"]} m)...', flush=True)
        _, dt = child([bl, '-b', '--factory-startup', '-P', SELF, '--', '--role', 'bake', '--res', str(M['res']),
                       '--dir', bdir, '--fonts', fonts] + user, log)
        # Blender finds a disk cache by the .blend name, so the cache folder moves with the file
        cache = os.path.join(bdir, 'blendcache_pouch')
        shutil.rmtree(cache, ignore_errors=True)
        os.replace(os.path.join(bdir, 'blendcache_pouch_tmp'), cache)
        os.replace(os.path.join(bdir, 'pouch_tmp.blend'), blend)
        rep['steps']['bake_s'] = round(dt)
    else:
        print('1/4 cloth simulation: reusing', blend, flush=True)
    # 2. where the loop starts: the moment the cloth one loop later is closest to its state now
    print('2/4 finding the seamless loop point...', flush=True)
    txt, _ = child([bl, '-b', blend, '-P', SELF, '--', '--role', 'seam'] + user, log)
    m = re.search(r'BEST (-?[\d.]+) ([\d.]+)', txt)
    start, err = float(m.group(1)), float(m.group(2))
    if err < 1e-5:  # a real cloth never repeats exactly: the simulation cache was not loaded
        sys.exit(f'error: the cloth simulation in {bdir} is empty or unreadable. Delete that folder and run again.')
    rep['loop_start_s'], rep['loop_error_cm'] = start, round(err * 100, 2)
    # 3. render: fresh processes per chunk (a long single process can run out of memory), resumable
    fdir = os.path.join(work, f'frames_{mode}')
    idx = list(range(0, 720, M['step']))
    print(f'3/4 rendering {len(idx)} frames ({mode}: {M["scale"]}% of 1080x1920, {M["samples"]} samples)...', flush=True)
    t3 = time.time()
    for a in range(0, len(idx), M['chunk']):
        part = [i for i in idx[a:a + M['chunk']] if not os.path.exists(os.path.join(fdir, f'f_{i:04d}.png'))]
        if not part:
            continue
        for attempt in range(2):
            txt, _ = child([bl, '-b', blend, '-P', SELF, '--', '--role', 'render', '--out', fdir, '--start', str(start),
                            '--scale', str(M['scale']), '--samples', str(M['samples']),
                            '--only', ','.join(map(str, part))] + (['--blur'] if M['blur'] else []) + user, log)
            if 'OIDN error' not in txt:
                break
            print('    denoiser error in this chunk: re-rendering it', flush=True)
            for i in part:
                p = os.path.join(fdir, f'f_{i:04d}.png')
                if os.path.exists(p):
                    os.remove(p)
        print(f'    {len(glob.glob(os.path.join(fdir, "f_*.png")))}/{len(idx)} frames  '
              f'{(time.time() - t3) / 60:.0f} min', flush=True)
    rep['steps']['render_s'] = round(time.time() - t3)
    missing = [i for i in idx if not os.path.exists(os.path.join(fdir, f'f_{i:04d}.png'))]
    if missing:
        raise SystemExit(f'{len(missing)} frames missing in {fdir}; run the same command again to resume')
    # 4. post and video
    print('4/4 grading and encoding...', flush=True)
    t4 = time.time()
    dst = os.path.join(outd, name + ('_draft' if mode == 'draft' else '') + '.mp4')
    enc, fps, nf = post(fdir, dst, M['step'], M['scale'] / 100)
    poster = os.path.join(outd, name + ('_draft' if mode == 'draft' else '') + '_poster.png')
    shutil.copyfile(os.path.join(fdir, 'f_0000.png'), poster)
    rep['steps']['post_s'] = round(time.time() - t4)
    rep.update(video=dst, poster=poster, fps=fps, frames=nf, size='1080x1920', seconds=LOOP_S, encoder=enc,
               total_min=round((time.time() - T0) / 60, 1))
    with open(os.path.join(outd, os.path.basename(dst).replace('.mp4', '.json')), 'w', encoding='utf-8') as fh:
        json.dump(rep, fh, indent=2)
    print('DONE ' + json.dumps({'video': dst, 'minutes': rep['total_min'], 'loop_error_cm': rep['loop_error_cm']}),
          flush=True)


if __name__ == '__main__':
    if not IN_BLENDER:
        launch()
    role = arg('--role')
    if role == 'bake':
        role_bake()
    elif role == 'render':
        role_render()
    elif role == 'seam':
        role_seam()
    elif flag('--check'):
        check()
    else:
        run()
