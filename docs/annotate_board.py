"""Annotate the DWM3001CDK photo with the J10 wiring.

Usage: python docs/annotate_board.py docs/dwm3001cdk-front.jpg docs/dwm3001cdk-wiring.jpg
Pin coordinates are in pixels of the 2196 x 3072 photo.
"""
import sys
from PIL import Image, ImageDraw, ImageFont

src, out = sys.argv[1], sys.argv[2]
photo = Image.open(src).convert("RGBA")
W, H = photo.size
ML, MR = 900, 1250  # margins for labels
canvas = Image.new("RGB", (W + ML + MR, H), "white")
canvas.paste(photo, (ML, 0), photo)
d = ImageDraw.Draw(canvas)
font = ImageFont.truetype("arialbd.ttf", 58)
small = ImageFont.truetype("arial.ttf", 46)

X_ODD, X_EVEN, Y1, DY = 1895, 2015, 1030, 113.75


def pin_xy(n):
    row = (n - 1) // 2
    return ML + (X_ODD if n % 2 else X_EVEN), Y1 + row * DY


def ring(x, y, color, r=52):
    d.ellipse([x - r, y - r, x + r, y + r], outline=color, width=14)


def label_right(x, y, ly, color, title, sub):
    lx = ML + W + 60
    d.line([(x + 55, y), (lx - 20, ly)], fill=color, width=10)
    d.text((lx, ly - 40), title, font=font, fill=color)
    d.text((lx, ly + 28), sub, font=small, fill="#444444")


RED, GREEN, BLUE, ORANGE = "#d62828", "#1f8f3a", "#1d6fd1", "#e07b00"
for n, color, ly, title, sub in (
    (4, RED, 700, "J10 pin 4: 5 V in", "from the LED supply (+)"),
    (6, GREEN, 1250, "J10 pin 6: GND", "from the LED supply (−)"),
):
    x, y = pin_xy(n)
    ring(x, y, color)
    label_right(x, y, ly, color, title, sub)

# data pin 5 is on the inner column: route its leader under the header block
x5, y5 = pin_xy(5)
ring(x5, y5, BLUE)
lx = ML + W + 60
d.line([(x5, y5 + 55), (x5, 1800), (lx - 20, 1800)], fill=BLUE, width=10)
d.text((lx, 1800 - 40), "J10 pin 5: LED data (P0.23)", font=font, fill=BLUE)
d.text((lx, 1800 + 28), "to 74AHCT125 pin 2", font=small, fill="#444444")

# outline of the 2 x 2 header (pins 3 to 6)
xa, ya = pin_xy(3)
xb, yb = pin_xy(6)
d.rounded_rectangle([xa - 75, ya - 75, xb + 75, yb + 75], 18, outline="#222222", width=8)
# USB ports (left margin)
for (ux, uy), color, title, sub in (
    ((160, 2280), ORANGE, "J9: J-Link USB", "flashing and debug"),
    ((165, 1780), "#777777", "J20: nRF52833 USB", "not used"),
):
    x, y = ML + ux, uy
    d.rounded_rectangle([x - 140, y - 150, x + 150, y + 150], 20, outline=color, width=12)
    tx = 40
    end = tx + max(d.textlength(title, font=font), d.textlength(sub, font=small)) + 30
    d.line([(x - 145, y), (end, y)], fill=color, width=10)
    d.text((tx, y - 80), title, font=font, fill=color)
    d.text((tx, y + 15), sub, font=small, fill="#444444")

scale = 1400 / canvas.width
canvas = canvas.resize((1400, round(canvas.height * scale)), Image.LANCZOS)
canvas.save(out, quality=88, optimize=True)
print("wrote", out, canvas.size)
