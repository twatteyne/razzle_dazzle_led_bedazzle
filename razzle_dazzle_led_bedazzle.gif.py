"""Render the animated GIF shown in the README.

Usage: python razzle_dazzle_led_bedazzle.gif.py [output.gif]
Default output: razzle_dazzle_led_bedazzle.gif next to this script.
Needs: pip install pillow numpy
"""
import math, random, sys
from pathlib import Path
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

W, H = 600, 440
FPS = 20
DUR = 10.0
N = int(FPS * DUR)
random.seed(3)

BG = (12, 16, 28)
AMBER = np.array([255, 130, 25.0])
GOLD = np.array([255, 205, 70.0])
WHITE = np.array([255, 245, 220.0])
PERSON = (150, 175, 210)
WAVE = (110, 215, 255)

OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).with_name("razzle_dazzle_led_bedazzle.gif")


def load_font(size):
    # first monospace font found: Windows, Linux, macOS; else Pillow's built-in font
    for name in ("consola.ttf", "DejaVuSansMono.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf", "Menlo.ttc"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            pass
    return ImageFont.load_default(size=size)


FONT = load_font(13)

CX, BASE_Y, TOP_Y = 300, 360, 70
R = 120
NPS = 50  # LEDs per string
TURNS = 3


def led_positions(offset):
    pts = []
    for i in range(NPS):
        t = (i + 0.5) / NPS
        th = 2 * math.pi * TURNS * t + offset
        y = BASE_Y - 18 - t * (BASE_Y - 18 - TOP_Y - 25)
        r = R * (1 - t) * 0.92 + 6
        pts.append((CX + r * math.sin(th), y, math.cos(th)))
    return pts


STRINGS = [led_positions(0.0), led_positions(math.pi)]  # A (left-leaning), B


def smoothstep(a, b, x):
    x = min(max((x - a) / (b - a), 0), 1)
    return x * x * (3 - 2 * x)


# ---- person timeline -------------------------------------------------------
def person_state(t):
    """x position, walking phase, waving amount, speed (0..1)."""
    # walk in 2.0-4.4s, wave 4.4-6.4, walk out 6.4-8.2
    if t < 2.0:
        return None
    if t < 4.4:
        u = smoothstep(2.0, 4.4, t)
        return dict(x=-40 + u * (75 + 40), walk=t * 9, wave=0, speed=1.0)
    if t < 6.4:
        return dict(x=75, walk=0, wave=(t - 4.4) * 11, speed=0.9)
    if t < 8.2:
        u = smoothstep(6.4, 8.2, t)
        return dict(x=75 - u * (75 + 60), walk=t * 9, wave=0, speed=1.0, flip=True)
    return None


# precompute smoothed motion per side (fast attack, slow release)
motion = np.zeros((N, 2))
m = [0.0, 0.0]
for f in range(N):
    t = f / FPS
    p = person_state(t)
    raw = [0.0, 0.0]
    if p and -20 < p["x"] < 640:
        near = 1 - min(abs(p["x"] - CX) / 320, 1)
        raw = [p["speed"] * (0.55 + 0.45 * near), p["speed"] * (0.25 + 0.4 * near)]
    for s in range(2):
        if raw[s] > m[s]:
            m[s] += (raw[s] - m[s]) * 0.35
        else:
            m[s] += (raw[s] - m[s]) * 0.045
    motion[f] = m


# ---- sparkles --------------------------------------------------------------
class Spark:
    def __init__(self, s):
        self.s = s
        self.pos = 0.0
        self.white = random.random() < 0.35


sparks = []


def draw_glow(layer, x, y, col, rad):
    d = ImageDraw.Draw(layer)
    d.ellipse([x - rad, y - rad, x + rad, y + rad], fill=tuple(int(c) for c in col))


def draw_tree(d):
    tiers = [(BASE_Y - 10, 135, 150), (BASE_Y - 95, 105, 135), (BASE_Y - 170, 75, 120)]
    for yb, half, h in tiers:
        d.polygon([(CX - half, yb), (CX + half, yb), (CX, yb - h)], fill=(18, 52, 36), outline=(36, 90, 60))
    d.rectangle([CX - 14, BASE_Y - 10, CX + 14, BASE_Y + 12], fill=(60, 40, 28))
    d.line([(20, BASE_Y + 12), (W - 20, BASE_Y + 12)], fill=(40, 46, 62), width=2)


def draw_person(d, p):
    x = p["x"]
    fy = BASE_Y + 12
    hip = (x, fy - 46)
    neck = (x, fy - 86)
    a = math.sin(p["walk"]) * 0.45
    for sgn in (1, -1):
        d.line([hip, (x + 30 * math.sin(sgn * a), fy - 46 + 46 * math.cos(a))], fill=PERSON, width=6)
    d.line([hip, neck], fill=PERSON, width=7)
    d.ellipse([x - 11, fy - 112, x + 11, fy - 90], fill=PERSON)
    if p["wave"]:
        w = math.sin(p["wave"]) * 0.5
        sh = (x, fy - 82)
        el = (x + 18, fy - 100)
        d.line([sh, el], fill=PERSON, width=5)
        d.line([el, (el[0] + 22 * math.sin(0.4 + w), el[1] - 22 * math.cos(0.4 + w))], fill=PERSON, width=5)
        d.line([sh, (x - 14, fy - 52)], fill=PERSON, width=5)
    else:
        for sgn in (1, -1):
            d.line([(x, fy - 82), (x + 22 * math.sin(-sgn * a), fy - 82 + 34 * math.cos(a))], fill=PERSON, width=5)


BOARDS = [(CX - 160, BASE_Y - 4), (CX + 160, BASE_Y - 4)]


def draw_board(d, bx, by, label):
    d.rounded_rectangle([bx - 22, by - 12, bx + 22, by + 12], 3, fill=(20, 80, 70), outline=(70, 170, 150))
    d.rectangle([bx - 8, by - 6, bx + 8, by + 6], fill=(30, 30, 36))
    d.line([(bx + 14, by - 12), (bx + 14, by - 24)], fill=(170, 180, 190), width=2)
    d.text((bx, by + 22), label, font=FONT, fill=(120, 140, 160), anchor="mm")


def draw_waves(d, t):
    period = 0.6
    ph = (t % period) / period
    src = 0 if (t // period) % 2 == 0 else 1
    bx, by = BOARDS[src]
    ax, ay = bx + 14, by - 24
    direction = 1 if src == 0 else -1
    for k in range(3):
        rr = 8 + 14 * k + 24 * ph
        alpha = max(0.0, 1 - ph) * (1 - 0.25 * k)
        col = tuple(int(BG[i] + (WAVE[i] - BG[i]) * alpha) for i in range(3))
        start = -40 if direction == 1 else 180 - 40
        d.arc([ax - rr, ay - rr, ax + rr, ay + rr], start - 0, start + 80, fill=col, width=3)
        # arcs open toward the other board
    d.text((CX, BASE_Y + 34), "UWB ping-pong · CIR motion sensing", font=FONT, fill=(90, 110, 135), anchor="mm")


frames = []
for f in range(N):
    t = f / FPS
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    draw_tree(d)

    # spawn and move sparkles
    for s in range(2):
        mo = motion[f][s]
        if random.random() < mo * 0.9:
            sparks.append(Spark(s))
    for sp in sparks:
        sp.pos += (0.6 + 2.6 * motion[f][sp.s]) * 1.0
    sparks[:] = [sp for sp in sparks if sp.pos < NPS + 4]

    breath = 0.5 + 0.5 * math.sin(2 * math.pi * t / 5.0 - math.pi / 2)
    glow = Image.new("RGB", (W, H), (0, 0, 0))
    core = Image.new("RGB", (W, H), (0, 0, 0))
    for s, pts in enumerate(STRINGS):
        mo = motion[f][s]
        base = AMBER + (GOLD - AMBER) * min(mo * 1.3, 1)
        lvl = 0.30 + 0.45 * breath * (1 - mo) + 0.55 * mo
        cols = np.tile(base * lvl, (NPS, 1))
        for sp in sparks:
            if sp.s != s:
                continue
            for k in range(5):
                i = int(sp.pos) - k
                if 0 <= i < NPS:
                    c = (WHITE if sp.white else GOLD) * (1 - k / 5)
                    cols[i] = np.maximum(cols[i], c)
        order = sorted(range(NPS), key=lambda i: pts[i][2])
        for i in order:
            x, y, z = pts[i]
            depth = 0.45 + 0.55 * (z + 1) / 2
            c = np.clip(cols[i] * depth, 0, 255)
            draw_glow(glow, x, y, c, 7)
            draw_glow(core, x, y, np.clip(c * 1.5 + 25 * depth, 0, 255), 2.8)
    # star
    draw_glow(glow, CX, TOP_Y + 4, (200, 160, 80), 8)
    glow = glow.filter(ImageFilter.GaussianBlur(6))
    arr = np.asarray(img, dtype=np.float32) + np.asarray(glow, dtype=np.float32) * 1.6
    arr = np.maximum(arr, np.asarray(core, dtype=np.float32))
    img = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))
    d = ImageDraw.Draw(img)
    sx, sy = CX, TOP_Y + 4
    d.polygon([(sx + 9 * math.cos(a), sy + 9 * math.sin(a)) if k % 2 == 0 else (sx + 4 * math.cos(a), sy + 4 * math.sin(a))
               for k, a in enumerate([-math.pi / 2 + j * math.pi / 5 for j in range(10)])], fill=(255, 225, 140))

    draw_board(d, *BOARDS[0], "node A")
    draw_board(d, *BOARDS[1], "node B")
    draw_waves(d, t)
    p = person_state(t)
    if p:
        draw_person(d, p)
    frames.append(img.quantize(colors=128, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE))

frames[0].save(OUT, save_all=True, append_images=frames[1:],
               duration=int(1000 / FPS), loop=0, optimize=True, disposal=1)
print(f"wrote {OUT}")
